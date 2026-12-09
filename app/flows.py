"""跨模組的流程：付款畫面、付款成功後的處理、會員開通與移出。"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from sqlalchemy import select

from .context import AppContext
from .db import Membership, Order, Payment, utcnow
from .services.money import price
from .services.shop import STATUS_LABEL, to_local
from .ui import MOCK_HEAD, btn, customer_code, e, kb, notify_owner_view, safe_send

log = logging.getLogger(__name__)


def payment_text(ctx: AppContext, p: Payment, title: str) -> str:
    until = to_local(p.expires_at, ctx.settings.zone).strftime("%H:%M")
    return (
        f"{MOCK_HEAD}\n💳 <b>{e(title)}</b>\n\n"
        f"金額：<b>{price(p.amount_units)}</b>\n"
        f"付款方式：線上付款（示範）\n"
        f"有效時間：到 {until}（{ctx.settings.payment_window_minutes} 分鐘）\n\n"
        "按「模擬付款完成」，看看客人付款後機器人會自動做哪些事。"
    )


def payment_kb(p: Payment):
    return kb(
        [btn("✅ 模擬付款完成", f"pay:sim:{p.id}")],
        [btn("❌ 取消付款", f"pay:cancel:{p.id}"), btn("⬅️ 回主選單", "menu")],
    )


async def send_payment_screen(bot: Bot, ctx: AppContext, chat_id: int, p: Payment, title: str) -> None:
    await safe_send(bot, chat_id, payment_text(ctx, p, title), payment_kb(p))


async def on_paid(bot: Bot, ctx: AppContext, payment_id: int) -> None:
    """付款完成後：更新訂單或開通會員，並通知客人與老闆。"""
    async with ctx.db.session() as s:
        p = await s.get(Payment, payment_id)
        if p is None:
            return
        mock_note = "（🧪 模擬付款）"
        ref_line = f"付款編號：<code>{e(p.txid or '')}</code>"

        if p.purpose == "order" and p.order_id:
            order = await s.get(Order, p.order_id)
            if order:
                order.status = "paid"
                order.updated_at = utcnow()
                await s.commit()
                await safe_send(
                    bot, p.user_id,
                    f"✅ <b>付款成功！</b>{mock_note}\n已收到 <b>{price(p.amount_units)}</b>\n"
                    f"訂單 <code>{order.order_no}</code> 狀態：{STATUS_LABEL['paid']}，準備出貨 📦\n{ref_line}",
                    kb([btn("📄 我的訂單", "m2:mine")], [btn("⬅️ 回主選單", "menu")]),
                )
                await notify_owner_view(
                    bot, p.user_id,
                    f"💰 收到款項 <b>{price(p.amount_units)}</b>{mock_note}\n"
                    f"訂單：<code>{order.order_no}</code>（{e(order.contact_name)}）→ 已自動改成「已付款」\n{ref_line}",
                )
                return
        if p.purpose == "member":
            await activate_membership(bot, ctx, p)
            return
        await safe_send(
            bot, p.user_id,
            f"✅ <b>付款成功！</b>{mock_note}\n已收到 <b>{price(p.amount_units)}</b>\n{ref_line}",
            kb([btn("⬅️ 回主選單", "menu")]),
        )
        await notify_owner_view(bot, p.user_id, f"💰 收到款項 <b>{price(p.amount_units)}</b>{mock_note}\n{ref_line}")


async def activate_membership(bot: Bot, ctx: AppContext, p: Payment) -> None:
    st = ctx.settings
    minutes = st.membership_minutes
    async with ctx.db.session() as s:
        m = (await s.execute(
            select(Membership).where(Membership.payment_id == p.id)
        )).scalar_one_or_none()
        active = (await s.execute(
            select(Membership).where(Membership.user_id == p.user_id, Membership.status == "active")
        )).scalar_one_or_none()
        now = utcnow()
        if active and m and active.id != m.id:
            # 續費：延長原本的會員
            active.expires_at = max(active.expires_at or now, now) + timedelta(minutes=minutes)
            active.reminded = False
            m.status = "merged"
            await s.commit()
            until = to_local(active.expires_at, st.zone).strftime("%H:%M")
            await safe_send(bot, p.user_id, f"✅ <b>續費成功！</b>會員延長到 {until}。")
            await notify_owner_view(bot, p.user_id, f"👑 會員續費：客人 {customer_code(p.user_id)} 延長到 {until}")
            return
        if m is None:
            m = Membership(user_id=p.user_id, payment_id=p.id)
            s.add(m)
            await s.flush()
        m.status = "active"
        m.starts_at = now
        m.expires_at = now + timedelta(minutes=minutes)
        m.reminded = False
        link_url = None
        if st.demo_channel_id:
            try:
                expire = datetime.now(timezone.utc) + timedelta(minutes=minutes)
                link = await bot.create_chat_invite_link(
                    st.demo_channel_id, name=f"m{m.id}", expire_date=expire, member_limit=1
                )
                link_url = link.invite_link
                m.invite_link = link_url
            except TelegramAPIError as ex:
                log.warning("建立邀請連結失敗：%s", ex)
        await s.commit()
        until = to_local(m.expires_at, st.zone).strftime("%H:%M")
        mock_note = "（🧪 模擬付款）"
        if link_url:
            await safe_send(
                bot, p.user_id,
                f"🎉 <b>付款成功，歡迎加入會員！</b>{mock_note}\n\n"
                f"這是你的<b>專屬邀請連結</b>：只能用 1 次、{minutes} 分鐘內有效。\n"
                f"會員到期：{until}（到期前 {st.membership_remind_before_minutes} 分鐘會提醒你續費）",
                kb([btn("👉 加入會員頻道", url=link_url)], [btn("📇 我的會員狀態", "m4:me")]),
            )
        else:
            await safe_send(
                bot, p.user_id,
                f"🎉 付款成功{mock_note}，但會員頻道尚未設定，暫時無法發出邀請連結。",
                kb([btn("⬅️ 回主選單", "menu")]),
            )
        await notify_owner_view(
            bot, p.user_id,
            f"👑 新會員加入{mock_note}\n方案：{e(ctx.seed['membership']['plan_name'])}\n"
            f"到期：{until}\n邀請連結：{'已自動發出（一次性）' if link_url else '未發出（頻道未設定）'}",
        )


KICK_TEXT = {
    "kicked": "已自動移出頻道",
    "admin": "這位是頻道管理員（例如你自己在測試），所以不會被移出；一般客人會被自動移出",
    "failed": "移出頻道失敗（請確認機器人是頻道管理員、有「封禁用戶」權限）",
    "skipped": "頻道尚未設定",
}


async def kick_member(bot: Bot, ctx: AppContext, m: Membership) -> str:
    """到期移出頻道，但之後可以再付款重新加入（ban 後立刻 unban）。回傳 KICK_TEXT 的 key。"""
    cid = ctx.settings.demo_channel_id
    if not cid:
        return "skipped"
    try:
        member = await bot.get_chat_member(cid, m.user_id)
        if member.status in ("creator", "administrator"):
            return "admin"
    except TelegramAPIError:
        pass  # 查不到就照常嘗試移出
    try:
        await bot.ban_chat_member(cid, m.user_id)
        await bot.unban_chat_member(cid, m.user_id, only_if_banned=True)
        return "kicked"
    except TelegramAPIError as ex:
        log.info("移出會員失敗 user=%s：%s", m.user_id, ex)
        return "failed"
