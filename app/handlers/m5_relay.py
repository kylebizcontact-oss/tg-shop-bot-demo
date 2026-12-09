"""M5 多客服分流轉接：客人只跟機器人對話，機器人在客人與客服之間轉傳，雙方看不到彼此帳號。

示範模式：訪客一人分飾兩角（客人／客服）。
正式模式：設定 SUPPORT_GROUP_ID（開啟「主題」的客服群組），每位客人一個討論主題，客服在主題裡回覆就會轉回客人。
"""
from __future__ import annotations

import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select

from ..context import AppContext
from ..db import RelayMessage, RelayTopic, User, utcnow
from ..registry import home
from ..services.shop import to_local
from ..states import Relay
from ..ui import agent_for, back_main, btn, customer_code, e, kb, show, view_badge, view_toggle

log = logging.getLogger(__name__)
router = Router(name="m5")

KIND_LABEL = {"text": "文字", "photo": "圖片", "voice": "語音", "location": "位置", "video": "影片",
              "document": "檔案", "sticker": "貼圖", "other": "訊息"}


def kind_of(m: Message) -> str:
    for k in ("photo", "voice", "location", "video", "document", "sticker"):
        if getattr(m, k, None):
            return k
    return "text" if m.text else "other"


@router.callback_query(F.data == "m5")
async def cb_home(cb: CallbackQuery, state: FSMContext, ctx: AppContext, user: User):
    await state.clear()
    await render_home(cb, ctx, user)
    await cb.answer()


@home("m5")
async def render_home(target, ctx: AppContext, user: User):
    if user.view == "owner":
        text = (f"🎧 <b>多客服轉接｜{view_badge(user.view)}</b>\n\n"
                "所有客人的訊息集中到客服工作台，自動分派給值班客服；每段對話都留紀錄，誰回了什麼一清二楚。\n"
                "客人和客服<b>互相看不到對方的帳號</b>，客服離職也帶不走客人。")
        markup = kb([btn("🗂 對話紀錄", "m5:log")], view_toggle("m5", user.view), back_main())
    else:
        text = (f"🎧 <b>多客服轉接｜{view_badge(user.view)}</b>\n\n"
                "客人只跟機器人對話，機器人把訊息轉給值班客服，客服回覆再轉回客人。\n"
                "文字、圖片、語音、位置都能轉。\n\n"
                "<b>示範方式：你一人分飾兩角</b>\n"
                "1. 先當客人，傳一則訊息給店家\n"
                "2. 按「切換成客服回覆」，用客服身分回他")
        markup = kb([btn("💬 開始（我是客人）", "m5:start")], view_toggle("m5", user.view), back_main())
    await show(target, text, markup)


def _chat_kb():
    return kb([btn("↩️ 切換成客服回覆", "m5:agent")], [btn("🛑 結束對話", "m5:end")])


@router.callback_query(F.data == "m5:start")
async def cb_start(cb: CallbackQuery, state: FSMContext, ctx: AppContext, user: User):
    await state.set_state(Relay.customer)
    await cb.answer()
    await show(cb, f"👤 你現在是<b>客人 {customer_code(user.id)}</b>\n\n"
                   "直接傳訊息給店家吧（文字、圖片、語音、位置都可以）👇",
               kb([btn("🛑 結束對話", "m5:end")]))


async def _log(ctx: AppContext, user_id: int, role: str, m: Message, agent: str = "") -> str:
    kind = kind_of(m)
    async with ctx.db.session() as s:
        s.add(RelayMessage(user_id=user_id, role=role, agent_name=agent, kind=kind,
                           text=(m.text or m.caption or "")[:500]))
        await s.commit()
    return kind


@router.message(Relay.customer)
async def on_customer_msg(message: Message, bot: Bot, ctx: AppContext, user: User):
    agent = agent_for(user.id)
    kind = await _log(ctx, user.id, "customer", message)
    code = customer_code(user.id)
    # 正式模式：轉到客服群組的討論主題
    if ctx.settings.support_group_id:
        await _forward_to_support_group(bot, ctx, user, message)
    await message.answer(
        f"🎧 <b>【客服工作台收到】</b>\n客人 {code} 傳來一則{KIND_LABEL[kind]} → 已分派給 <b>{agent}</b>\n"
        f"<i>客服這邊看到的是下面這則（看不到客人的帳號）：</i>"
    )
    try:
        await bot.copy_message(user.id, user.id, message.message_id, reply_markup=_chat_kb())
    except TelegramAPIError:
        await message.answer("（這種訊息無法轉傳）", reply_markup=_chat_kb())


@router.callback_query(F.data == "m5:agent")
async def cb_agent(cb: CallbackQuery, state: FSMContext, user: User):
    await state.set_state(Relay.agent)
    await cb.answer()
    await cb.message.answer(f"🧑‍💻 你現在是<b>{agent_for(user.id)}</b>\n輸入要回覆客人 {customer_code(user.id)} 的內容"
                            "（文字、圖片、語音、位置都可以）👇",
                            reply_markup=kb([btn("🛑 結束對話", "m5:end")]))


@router.message(Relay.agent)
async def on_agent_msg(message: Message, state: FSMContext, bot: Bot, ctx: AppContext, user: User):
    agent = agent_for(user.id)
    await _log(ctx, user.id, "agent", message, agent)
    await state.set_state(Relay.customer)
    await message.answer(f"📩 <b>【客人收到】</b>{agent}：\n<i>客人這邊看到的是下面這則（看不到客服的帳號）：</i>")
    try:
        await bot.copy_message(user.id, user.id, message.message_id,
                               reply_markup=kb([btn("↩️ 再切換成客服回覆", "m5:agent")], [btn("🛑 結束對話", "m5:end")]))
    except TelegramAPIError:
        await message.answer("（這種訊息無法轉傳）")
    await message.answer(f"👤 你又變回<b>客人 {customer_code(user.id)}</b>了，可以繼續傳訊息。")


@router.callback_query(F.data == "m5:end")
async def cb_end(cb: CallbackQuery, state: FSMContext, ctx: AppContext, user: User):
    await state.clear()
    await cb.answer("對話已結束")
    await cb.message.answer("🛑 對話已結束。切到老闆視角可以看完整對話紀錄 👇",
                            reply_markup=kb([btn("🧑‍💼 看對話紀錄（老闆視角）", "m5:log")], back_main()))


@router.callback_query(F.data == "m5:log")
async def cb_log(cb: CallbackQuery, ctx: AppContext, user: User):
    async with ctx.db.session() as s:
        rows = list((await s.execute(
            select(RelayMessage).where(RelayMessage.user_id == user.id).order_by(RelayMessage.id.desc()).limit(20)
        )).scalars())
    if not rows:
        await show(cb, "🗂 還沒有對話紀錄。先切到客人視角聊幾句。", kb([btn("💬 開始（我是客人）", "m5:start")], back_main()))
        await cb.answer()
        return
    code = customer_code(user.id)
    lines = []
    for r in reversed(rows):
        t = to_local(r.created_at, ctx.settings.zone).strftime("%H:%M")
        who = f"客人 {code}" if r.role == "customer" else r.agent_name
        content = e(r.text) if r.text else f"［{KIND_LABEL.get(r.kind, '訊息')}］"
        lines.append(f"<code>{t}</code> <b>{who}</b>：{content}")
    await show(cb, f"🗂 <b>對話紀錄｜🧑‍💼 老闆視角</b>\n分派：<b>{agent_for(user.id)}</b> 負責 客人 {code}\n\n" + "\n".join(lines),
               kb([btn("⬅️ 回多客服轉接", "m5")], back_main()))
    await cb.answer()


# ---------------------------------------------------------------- 正式模式（客服群組＋討論主題）
async def _forward_to_support_group(bot: Bot, ctx: AppContext, user: User, message: Message) -> None:
    gid = ctx.settings.support_group_id
    try:
        async with ctx.db.session() as s:
            topic = await s.get(RelayTopic, user.id)
            if topic is None:
                t = await bot.create_forum_topic(gid, name=f"客人 {customer_code(user.id)}")
                topic = RelayTopic(customer_id=user.id, thread_id=t.message_thread_id)
                s.add(topic)
                await s.commit()
            thread = topic.thread_id
        await bot.copy_message(gid, user.id, message.message_id, message_thread_id=thread)
    except TelegramAPIError as ex:
        log.warning("轉到客服群組失敗：%s", ex)


async def is_support_group(message: Message, ctx: AppContext) -> bool:
    gid = ctx.settings.support_group_id
    return bool(gid) and message.chat.id == gid and not (message.from_user and message.from_user.is_bot)


@router.message(is_support_group, F.message_thread_id)
async def on_support_group_reply(message: Message, bot: Bot, ctx: AppContext):
    """客服在客服群組的主題裡回覆 → 轉回客人。"""
    async with ctx.db.session() as s:
        topic = (await s.execute(select(RelayTopic).where(RelayTopic.thread_id == message.message_thread_id))).scalar_one_or_none()
        if not topic:
            return
        s.add(RelayMessage(user_id=topic.customer_id, role="agent", agent_name="客服", kind=kind_of(message),
                           text=(message.text or message.caption or "")[:500], created_at=utcnow()))
        await s.commit()
    try:
        await bot.copy_message(topic.customer_id, message.chat.id, message.message_id)
    except TelegramAPIError as ex:
        log.info("轉回客人失敗：%s", ex)
