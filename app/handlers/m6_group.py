"""M6 群組管理：入群驗證、歡迎詞、防廣告連結與洗版、關鍵字自動回覆、排程公告。"""
from __future__ import annotations

import logging
import re
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import IS_MEMBER, IS_NOT_MEMBER, ChatMemberUpdatedFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, ChatMemberUpdated, ChatPermissions, Message
from sqlalchemy import delete, select

from ..context import AppContext
from ..db import Announcement, GroupWarning, PendingVerify, User, utcnow
from ..i18n import to_simplified
from ..registry import home
from ..services.money import price, to_units
from ..services.shop import to_local
from ..states import Announce
from ..ui import back_main, btn, e, kb, show, view_badge, view_toggle

log = logging.getLogger(__name__)
router = Router(name="m6")

VERIFY_SECONDS = 60
MAX_WARN = 3
MUTE_MINUTES = 10
FLOOD_COUNT, FLOOD_WINDOW = 5, 10.0
_LINK_RE = re.compile(r"(https?://|www\.|t\.me/|telegram\.me/|\b[a-z0-9-]+\.(com|net|org|io|xyz|top|cc|me|tw|cn)\b)", re.I)
_flood: dict[tuple[int, int], deque] = defaultdict(lambda: deque(maxlen=FLOOD_COUNT + 1))
_admin_cache: dict[int, tuple[float, set[int]]] = {}

FULL_PERMS = ChatPermissions(
    can_send_messages=True, can_send_audios=True, can_send_documents=True, can_send_photos=True,
    can_send_videos=True, can_send_video_notes=True, can_send_voice_notes=True, can_send_polls=True,
    can_send_other_messages=True, can_add_web_page_previews=True, can_invite_users=True,
)
NO_PERMS = ChatPermissions(can_send_messages=False)


async def is_demo_group(event, ctx: AppContext) -> bool:
    chat = getattr(event, "chat", None) or getattr(getattr(event, "message", None), "chat", None)
    return bool(ctx.settings.demo_group_id) and chat is not None and chat.id == ctx.settings.demo_group_id


# ---------------------------------------------------------------- 機器人裡的說明頁
@router.callback_query(F.data == "m6")
async def cb_home(cb: CallbackQuery, state: FSMContext, ctx: AppContext, user: User):
    await state.clear()
    await render_home(cb, ctx, user)
    await cb.answer()


@home("m6")
async def render_home(target, ctx: AppContext, user: User):
    st = ctx.settings
    ready = bool(st.demo_group_id)
    warn = "" if ready else "\n\n⚠️ <b>尚未設定</b>：老闆還沒建立示範群組，目前只能看說明。"
    if user.view == "owner":
        text = (f"🛡 <b>群組管理｜{view_badge(user.view)}</b>\n\n"
                "機器人 24 小時幫你顧群：擋廣告、擋洗版、新成員驗證、定時發公告。\n\n"
                f"目前規則：\n• 新成員 {VERIFY_SECONDS} 秒內要按按鈕驗證\n• 非管理員貼連結 → 刪除＋警告\n"
                f"• {FLOOD_WINDOW:.0f} 秒內超過 {FLOOD_COUNT} 則 → 刪除＋警告\n"
                f"• 警告滿 {MAX_WARN} 次 → 禁言 {MUTE_MINUTES} 分鐘\n• 關鍵字「價格」「營業時間」「怎麼買」自動回覆" + warn)
        rows = [[btn("📢 排程一則公告", "m6:ann")]] if ready else []
        markup = kb(*rows, view_toggle("m6", user.view), back_main())
    else:
        text = (f"🛡 <b>群組管理｜{view_badge(user.view)}</b>\n\n"
                "加入示範群，親手試試看：\n"
                f"1. 入群時要按「我不是機器人」，{VERIFY_SECONDS} 秒沒按會被移出\n"
                "2. 傳一個網址 → 馬上被刪除並警告\n"
                "3. 打「價格」或「營業時間」→ 自動回覆\n"
                "4. 連續洗版 → 被刪除並警告" + warn)
        rows = []
        if ready and st.demo_group_invite_url:
            rows.append([btn("👥 加入示範群試試看", url=st.demo_group_invite_url)])
        markup = kb(*rows, view_toggle("m6", user.view), back_main())
    await show(target, text, markup)


# ---------------------------------------------------------------- 老闆：排程公告
@router.callback_query(F.data == "m6:ann")
async def cb_ann(cb: CallbackQuery, state: FSMContext, ctx: AppContext, user: User):
    async with ctx.db.session() as s:
        pending = (await s.execute(
            select(Announcement).where(Announcement.created_by == user.id, Announcement.sent.is_(False))
        )).scalars().first()
    if pending:
        when = to_local(pending.run_at, ctx.settings.zone).strftime("%H:%M")
        await cb.answer(f"你已經有一則公告排在 {when}，發完才能再排", show_alert=True)
        return
    await state.set_state(Announce.text)
    await show(cb, "📢 <b>排程公告</b>\n\n輸入公告內容（200 字以內，不能有連結）：\n"
                   "<i>例如：本週末全館咖啡豆 9 折！</i>", kb([btn("取消", "m6")]))
    await cb.answer()


@router.message(Announce.text, F.text)
async def ann_text(message: Message, state: FSMContext):
    text = message.text.strip()
    if len(text) > 200:
        await message.answer("太長了，請在 200 字以內：")
        return
    if _LINK_RE.search(text):
        await message.answer("公告不能包含連結（示範群會擋廣告），請重新輸入：")
        return
    await state.update_data(text=text)
    await message.answer("什麼時候發？", reply_markup=kb(
        [btn("1 分鐘後", "m6:at:1"), btn("5 分鐘後", "m6:at:5"), btn("30 分鐘後", "m6:at:30")], [btn("取消", "m6")]))


@router.callback_query(Announce.text, F.data.startswith("m6:at:"))
async def ann_at(cb: CallbackQuery, state: FSMContext, ctx: AppContext, user: User):
    minutes = int(cb.data.split(":")[2])
    data = await state.get_data()
    await state.clear()
    run_at = utcnow() + timedelta(minutes=minutes)
    async with ctx.db.session() as s:
        s.add(Announcement(chat_id=ctx.settings.demo_group_id, created_by=user.id, text=data["text"], run_at=run_at))
        await s.commit()
    when = to_local(run_at, ctx.settings.zone).strftime("%H:%M")
    await cb.answer("✅ 已排程")
    await show(cb, f"✅ 已排程：{when} 會在示範群發出這則公告，發出時會通知你。",
               kb([btn("👥 打開示範群", url=ctx.settings.demo_group_invite_url)] if ctx.settings.demo_group_invite_url else [],
                  back_main()))


# ---------------------------------------------------------------- 群組裡：入群驗證
@router.chat_member(is_demo_group, ChatMemberUpdatedFilter(IS_NOT_MEMBER >> IS_MEMBER))
async def on_join(event: ChatMemberUpdated, bot: Bot, ctx: AppContext):
    u = event.new_chat_member.user
    if u.is_bot:
        return
    chat_id = event.chat.id
    try:
        await bot.restrict_chat_member(chat_id, u.id, permissions=NO_PERMS)
    except TelegramAPIError as ex:
        log.info("入群驗證：無法限制發言（機器人是不是還不是管理員？）%s", ex)
        return
    msg = await bot.send_message(
        chat_id,
        f"👋 歡迎 <a href=\"tg://user?id={u.id}\">{e(u.full_name)}</a>！\n"
        f"請在 <b>{VERIFY_SECONDS} 秒內</b>按下面按鈕，證明你不是機器人 🤖",
        reply_markup=kb([btn("✅ 我不是機器人", f"gv:{u.id}")]),
    )
    async with ctx.db.session() as s:
        await s.merge(PendingVerify(chat_id=chat_id, user_id=u.id, message_id=msg.message_id,
                                    deadline=utcnow() + timedelta(seconds=VERIFY_SECONDS)))
        await s.commit()


@router.callback_query(F.data.startswith("gv:"))
async def on_verify(cb: CallbackQuery, bot: Bot, ctx: AppContext):
    uid = int(cb.data.split(":")[1])
    if cb.from_user.id != uid:
        await cb.answer("這個按鈕是給新成員的 🙂", show_alert=True)
        return
    chat_id = cb.message.chat.id
    try:
        chat = await bot.get_chat(chat_id)
        await bot.restrict_chat_member(chat_id, uid, permissions=chat.permissions or FULL_PERMS)
    except TelegramAPIError as ex:
        log.info("解除限制失敗：%s", ex)
    async with ctx.db.session() as s:
        await s.execute(delete(PendingVerify).where(PendingVerify.chat_id == chat_id, PendingVerify.user_id == uid))
        await s.commit()
    await cb.answer("✅ 驗證成功，歡迎！")
    try:
        await cb.message.delete()
    except TelegramAPIError:
        pass
    await bot.send_message(
        chat_id,
        f"🎉 <a href=\"tg://user?id={uid}\">{e(cb.from_user.full_name)}</a> 驗證成功，歡迎加入{e(ctx.shop_name)}交流群！\n"
        "📌 群規：禁止廣告連結、禁止洗版。\n💡 打「價格」看價目表，打「營業時間」看營業時間。",
    )


async def kick_unverified(bot: Bot, ctx: AppContext) -> None:
    """由背景工作呼叫：逾時沒驗證的移出群組（之後還能再加入）。"""
    async with ctx.db.session() as s:
        rows = list((await s.execute(select(PendingVerify).where(PendingVerify.deadline <= utcnow()))).scalars())
        for pv in rows:
            try:
                await bot.ban_chat_member(pv.chat_id, pv.user_id, until_date=datetime.now(timezone.utc) + timedelta(seconds=60))
                await bot.unban_chat_member(pv.chat_id, pv.user_id, only_if_banned=True)
                await bot.delete_message(pv.chat_id, pv.message_id)
                await bot.send_message(pv.chat_id, "⏱ 有一位新成員沒有在時間內完成驗證，已自動移出。")
            except TelegramAPIError as ex:
                log.info("移出未驗證成員失敗：%s", ex)
            await s.delete(pv)
        if rows:
            await s.commit()


# ---------------------------------------------------------------- 群組裡：防廣告、防洗版、關鍵字
async def _is_admin(bot: Bot, chat_id: int, user_id: int) -> bool:
    now = time.time()
    cached = _admin_cache.get(chat_id)
    if not cached or now - cached[0] > 300:
        try:
            admins = await bot.get_chat_administrators(chat_id)
            cached = (now, {a.user.id for a in admins})
            _admin_cache[chat_id] = cached
        except TelegramAPIError:
            return False
    return user_id in cached[1]


def has_link(message: Message) -> bool:
    for ent in (message.entities or []) + (message.caption_entities or []):
        if ent.type in ("url", "text_link"):
            return True
    return bool(_LINK_RE.search(message.text or message.caption or ""))


def is_flooding(chat_id: int, user_id: int, now: float | None = None) -> bool:
    now = now or time.time()
    dq = _flood[(chat_id, user_id)]
    dq.append(now)
    recent = [t for t in dq if now - t <= FLOOD_WINDOW]
    return len(recent) > FLOOD_COUNT


async def _warn(message: Message, bot: Bot, ctx: AppContext, reason: str) -> None:
    chat_id, uid = message.chat.id, message.from_user.id
    try:
        await message.delete()
    except TelegramAPIError:
        pass
    async with ctx.db.session() as s:
        w = await s.get(GroupWarning, (chat_id, uid)) or GroupWarning(chat_id=chat_id, user_id=uid, count=0)
        w.count += 1
        count = w.count
        if count >= MAX_WARN:
            w.count = 0
        await s.merge(w)
        await s.commit()
    name = f"<a href=\"tg://user?id={uid}\">{e(message.from_user.full_name)}</a>"
    if count >= MAX_WARN:
        try:
            await bot.restrict_chat_member(chat_id, uid, permissions=NO_PERMS,
                                           until_date=datetime.now(timezone.utc) + timedelta(minutes=MUTE_MINUTES))
        except TelegramAPIError:
            pass
        await bot.send_message(chat_id, f"🔇 {name} {reason}，警告已滿 {MAX_WARN} 次，禁言 {MUTE_MINUTES} 分鐘。")
    else:
        await bot.send_message(chat_id, f"⚠️ {name}，{reason}，訊息已刪除（警告 {count}/{MAX_WARN}）")


def _group_keyword_reply(text: str, seed: dict) -> str | None:
    t = to_simplified(text.lower())
    shop = seed["shop"]
    if any(to_simplified(k) in t for k in ("多少錢", "價格", "價錢", "價目")):
        lines = [f"• {p['name']}：{price(to_units(p['price']))}" for p in seed["products"]]
        return "🤖 💲 <b>價目表</b>\n" + "\n".join(e(x) for x in lines) + "\n\n私訊機器人就能直接下單 👉"
    if any(to_simplified(k) in t for k in ("營業時間", "幾點開", "幾點關", "營業")):
        return f"🤖 🕘 營業時間：每天 {shop['open_time']}–{shop['close_time']}"
    if any(to_simplified(k) in t for k in ("怎麼買", "怎麼下單", "如何購買", "如何下單")):
        return "🤖 🧾 <b>怎麼下單</b>\n" + e(shop["how_to_order"])
    return None


@router.message(is_demo_group, F.from_user)
async def on_group_message(message: Message, bot: Bot, ctx: AppContext):
    if message.from_user.is_bot or message.new_chat_members or message.left_chat_member:
        return
    if message.sender_chat:  # 以頻道或匿名管理員身分發言
        return
    uid = message.from_user.id
    admin = await _is_admin(bot, message.chat.id, uid)
    if not admin:
        if has_link(message):
            await _warn(message, bot, ctx, "本群禁止貼廣告連結")
            return
        if is_flooding(message.chat.id, uid):
            await _warn(message, bot, ctx, "請不要洗版")
            return
    reply = _group_keyword_reply(message.text or "", ctx.seed)
    if reply:
        markup = kb([btn("🤖 私訊機器人看完整功能", url=f"https://t.me/{ctx.bot_username}")]) if ctx.bot_username else None
        await message.reply(reply, reply_markup=markup)
