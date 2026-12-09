"""背景工作：付款逾時、會員到期提醒與移出、入群驗證逾時、排程公告、報表推播、沙盒重置。

外部 API 失敗只記 log、下一輪再試，機器人不會整個掛掉。
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta

from aiogram import Bot
from sqlalchemy import select

from .context import AppContext
from .db import KV, Announcement, Membership, User, utcnow
from .flows import KICK_TEXT, kick_member
from .handlers.m6_group import kick_unverified
from .services import payments as pay
from .services.money import price
from .services.reports import owner_stats, render_owner_stats, render_sandbox_report, sandbox_report
from .services.shop import reset_sandbox, to_local
from .ui import btn, e, kb, notify_owner_view, safe_send

log = logging.getLogger(__name__)
TICK = 5


class Scheduler:
    def __init__(self, bot: Bot, ctx: AppContext):
        self.bot = bot
        self.ctx = ctx
        self._last: dict[str, float] = {}
        self._task: asyncio.Task | None = None

    def due(self, name: str, every: float) -> bool:
        now = time.monotonic()
        if now - self._last.get(name, 0) >= every:
            self._last[name] = now
            return True
        return False

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="scheduler")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _loop(self) -> None:
        while True:
            jobs = [("memberships", 5, self.memberships), ("verify", 5, self.verify),
                    ("announcements", 5, self.announcements), ("push_once", 10, self.push_once),
                    ("expire", 30, self.expire), ("daily", 30, self.daily),
                    ("sandbox", 600, self.sandbox_reset)]
            for name, every, fn in jobs:
                if self.due(name, every):
                    try:
                        await fn()
                    except Exception:  # noqa: BLE001 — 單一工作失敗不影響其他工作
                        log.exception("背景工作 %s 失敗", name)
            await asyncio.sleep(TICK)

    # ------------------------------------------------------------ 付款逾時
    async def expire(self) -> None:
        async with self.ctx.db.session() as s:
            rows = await pay.expire_payments(s)
        for p in rows:
            if p.purpose == "member":
                async with self.ctx.db.session() as s:
                    m = (await s.execute(select(Membership).where(Membership.payment_id == p.id))).scalar_one_or_none()
                    if m and m.status == "awaiting":
                        await s.delete(m)
                        await s.commit()
            await safe_send(self.bot, p.user_id,
                            f"⌛ 一筆 {price(p.amount_units)} 的付款已超過時限，已自動取消。\n需要的話可以重新下單付款。",
                            kb([btn("⬅️ 回主選單", "menu")]))

    # ------------------------------------------------------------ 會員
    async def memberships(self) -> None:
        st = self.ctx.settings
        now = utcnow()
        remind_at = now + timedelta(minutes=st.membership_remind_before_minutes)
        async with self.ctx.db.session() as s:
            to_remind = list((await s.execute(select(Membership).where(
                Membership.status == "active", Membership.reminded.is_(False), Membership.expires_at <= remind_at,
                Membership.expires_at > now))).scalars())
            for m in to_remind:
                m.reminded = True
            expired = list((await s.execute(select(Membership).where(
                Membership.status == "active", Membership.expires_at <= now))).scalars())
            for m in expired:
                m.status = "expired"
            await s.commit()
        for m in to_remind:
            until = to_local(m.expires_at, st.zone).strftime("%H:%M")
            await safe_send(self.bot, m.user_id,
                            f"⏰ <b>會員即將到期</b>\n你的會員 {until} 到期，到期後會自動移出頻道。要續費嗎？",
                            kb([btn("💳 續費（模擬付款）", "m4:join:mock")]))
            await notify_owner_view(self.bot, m.user_id, f"⏰ 已自動提醒會員續費（{until} 到期）")
        for m in expired:
            result = await kick_member(self.bot, self.ctx, m)
            await safe_send(self.bot, m.user_id,
                            "⌛ <b>會員已到期</b>，已自動移出會員頻道。\n想再加入隨時可以重新付款，邀請連結會重新發給你。",
                            kb([btn("💳 再次加入", "m4")]))
            await notify_owner_view(self.bot, m.user_id, f"🚪 會員到期：{KICK_TEXT[result]}")

    # ------------------------------------------------------------ 群組
    async def verify(self) -> None:
        if self.ctx.settings.demo_group_id:
            await kick_unverified(self.bot, self.ctx)

    async def announcements(self) -> None:
        async with self.ctx.db.session() as s:
            rows = list((await s.execute(select(Announcement).where(
                Announcement.sent.is_(False), Announcement.run_at <= utcnow()))).scalars())
            for a in rows:
                a.sent = True
            await s.commit()
        for a in rows:
            ok = await safe_send(self.bot, a.chat_id, f"📢 <b>公告</b>\n\n{e(a.text)}\n\n<i>（示範：由試玩的老闆排程發出）</i>")
            await safe_send(self.bot, a.created_by,
                            "✅ 你排程的公告已經發到示範群了。" if ok else "⚠️ 公告發送失敗（示範群可能尚未設定好）。")

    # ------------------------------------------------------------ 報表推播
    async def push_once(self) -> None:
        now = utcnow()
        async with self.ctx.db.session() as s:
            rows = list((await s.execute(select(KV).where(KV.key.like("push_once:%")))).scalars())
            due = [r for r in rows if datetime.fromisoformat(r.value) <= now]
            for r in due:
                await s.delete(r)
            await s.commit()
        for r in due:
            await self._push_report(int(r.key.split(":")[1]))

    async def _push_report(self, user_id: int) -> None:
        zone = self.ctx.settings.zone
        now_local = datetime.now(zone)
        async with self.ctx.db.session() as s:
            rep = await sandbox_report(s, user_id, zone, now_local)
        await safe_send(self.bot, user_id, "⏰ 自動推播\n\n" + render_sandbox_report(rep, now_local.strftime("%m/%d")),
                        kb([btn("📊 營運報表", "m8")]))

    async def daily(self) -> None:
        st = self.ctx.settings
        now_local = datetime.now(st.zone)
        hhmm = now_local.strftime("%H:%M")
        today = now_local.strftime("%Y-%m-%d")
        # 訪客開啟的每日推播
        async with self.ctx.db.session() as s:
            users = list((await s.execute(select(User).where(
                User.report_push.is_(True), User.report_push_time <= hhmm))).scalars())
            due = [u for u in users if u.report_last_pushed != today]
            for u in due:
                u.report_last_pushed = today
            await s.commit()
        for u in due:
            await self._push_report(u.id)
        # 擁有者每日統計（推前一天）
        if st.owner_chat_id and hhmm >= st.daily_report_time:
            async with self.ctx.db.session() as s:
                kv = await s.get(KV, "owner_daily_sent")
                if kv and kv.value == today:
                    return
                await s.merge(KV(key="owner_daily_sent", value=today))
                await s.commit()
                yesterday = now_local - timedelta(days=1)
                stt = await owner_stats(s, st.zone, yesterday)
            await safe_send(self.bot, st.owner_chat_id,
                            render_owner_stats(stt, f"昨日統計 {yesterday.strftime('%m/%d')}"),
                            kb([btn("🗂 打開後台", "own:home")]))

    # ------------------------------------------------------------ 沙盒重置
    async def sandbox_reset(self) -> None:
        cutoff = utcnow() - timedelta(hours=self.ctx.settings.sandbox_reset_hours)
        async with self.ctx.db.session() as s:
            users = list((await s.execute(select(User.id).where(User.sandbox_started_at < cutoff))).scalars())
        for uid in users:
            async with self.ctx.db.session() as s:
                active = await reset_sandbox(s, uid, self.ctx.seed)
            for m in active:
                await kick_member(self.bot, self.ctx, m)
