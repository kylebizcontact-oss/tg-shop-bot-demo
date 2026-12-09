"""主選單、語言切換、重置、我要報價、/myid、/chatid、切換視角。"""
from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, ChatMemberUpdated, Message

from ..context import AppContext
from ..db import Lead, User
from ..flows import kick_member
from ..i18n import LANG_CACHE, current_lang
from ..registry import HOME_RENDERERS
from ..services.files import make_xlsx
from ..services.shop import reset_sandbox, to_local
from ..states import Quote
from ..ui import btn, e, kb, safe_send, show

router = Router(name="common")


def main_menu_text(ctx: AppContext) -> str:
    return (
        "👋 <b>歡迎來到 Telegram 機器人示範大廳</b>\n\n"
        f"這裡用一間虛構的「{e(ctx.shop_name)}」，讓你親手試玩 7 種 TG 商家最常用的機器人。\n\n"
        "每個功能都可以切換兩種視角：\n"
        "👤 <b>客人視角</b>：你的客人會看到什麼\n"
        "🧑‍💼 <b>老闆視角</b>：你會收到的通知和後台\n\n"
        f"你在這裡的操作只有你自己看得到，{ctx.settings.sandbox_reset_hours} 小時後自動重置。\n"
        "👇 點一個功能開始試試看"
    )


def main_menu_kb():
    return kb(
        [btn("🤖 自動客服", "m1"), btn("🛒 下單＋訂單", "m2")],
        [btn("👑 付費會員群", "m4"), btn("🎧 多客服轉接", "m5")],
        [btn("🛡 群組管理", "m6"), btn("🧠 AI 客服助理", "m7")],
        [btn("📊 營運報表", "m8")],
        [btn("💬 我要報價／聯絡我們", "quote")],
        [btn("♻️ 重置我的示範", "reset"), btn("🌐 繁體／简体", "lang")],
    )


async def send_main_menu(target, ctx: AppContext):
    await show(target, main_menu_text(ctx), main_menu_kb())


async def reset_view(ctx: AppContext, user_id: int) -> None:
    """回主選單時視角回到「客人」，每個功能都先從客人端看起。"""
    async with ctx.db.session() as s:
        u = await s.get(User, user_id)
        if u and u.view != "customer":
            u.view = "customer"
            await s.commit()


@router.message(CommandStart())
@router.message(Command("menu"))
async def cmd_start(message: Message, state: FSMContext, ctx: AppContext):
    await state.clear()
    await reset_view(ctx, message.from_user.id)
    await message.answer(main_menu_text(ctx), reply_markup=main_menu_kb())


@router.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer(
        "ℹ️ 使用說明\n\n/start 或 /menu：回主選單\n/myid：查看你的 chat id\n\n"
        "每個功能進去後，都可以按「切換到老闆視角」看老闆端的通知和後台。",
        reply_markup=kb([btn("⬅️ 回主選單", "menu")]),
    )


@router.callback_query(F.data == "menu")
async def cb_menu(cb: CallbackQuery, state: FSMContext, ctx: AppContext):
    await state.clear()
    await reset_view(ctx, cb.from_user.id)
    await send_main_menu(cb, ctx)
    await cb.answer()


@router.callback_query(F.data == "noop")
async def cb_noop(cb: CallbackQuery):
    await cb.answer()


@router.callback_query(F.data == "lang")
async def cb_lang(cb: CallbackQuery, ctx: AppContext, user: User):
    new = "sc" if user.lang == "tc" else "tc"
    async with ctx.db.session() as s:
        u = await s.get(User, user.id)
        u.lang = new
        await s.commit()
    LANG_CACHE[user.id] = new
    current_lang.set(new)
    await send_main_menu(cb, ctx)
    await cb.answer("已切換成简体中文" if new == "sc" else "已切換成繁體中文")


@router.callback_query(F.data.startswith("v:"))
async def cb_toggle_view(cb: CallbackQuery, state: FSMContext, ctx: AppContext, user: User):
    module = cb.data.split(":", 1)[1]
    await state.clear()
    async with ctx.db.session() as s:
        u = await s.get(User, user.id)
        u.view = "owner" if u.view == "customer" else "customer"
        await s.commit()
        user = u
    render = HOME_RENDERERS.get(module)
    if render:
        await render(cb, ctx, user)
    await cb.answer("🧑‍💼 已切換到老闆視角" if user.view == "owner" else "👤 已切換到客人視角")


# ---------------------------------------------------------------- 重置
@router.callback_query(F.data == "reset")
async def cb_reset(cb: CallbackQuery):
    await show(cb, "♻️ 確定要重置你的示範資料嗎？\n訂單、付款紀錄、修改過的價格和 FAQ 都會回到初始狀態。",
               kb([btn("✅ 確定重置", "reset:yes"), btn("取消", "menu")]))
    await cb.answer()


@router.callback_query(F.data == "reset:yes")
async def cb_reset_yes(cb: CallbackQuery, state: FSMContext, bot: Bot, ctx: AppContext, user: User):
    await state.clear()
    async with ctx.db.session() as s:
        active = await reset_sandbox(s, user.id, ctx.seed)
    for m in active:
        await kick_member(bot, ctx, m)
    await cb.answer("✅ 已重置")
    await show(cb, "✅ 已重置，所有示範資料都回到初始狀態。\n\n" + main_menu_text(ctx), main_menu_kb())


# ---------------------------------------------------------------- 我要報價
@router.callback_query(F.data == "quote")
async def cb_quote(cb: CallbackQuery, state: FSMContext):
    await state.set_state(Quote.business)
    await show(cb, "💬 <b>我要報價</b>\n\n只要回答 2 個問題，24 小時內給你建議做法和報價。\n\n"
                   "<b>1/2</b>　你做的是什麼生意？（例如：賣咖啡豆、付費教學群、代購…）",
               kb([btn("取消", "menu")]))
    await cb.answer()


@router.message(Quote.business, F.text)
async def quote_business(message: Message, state: FSMContext):
    await state.update_data(business=message.text[:500])
    await state.set_state(Quote.wish)
    await message.answer("<b>2/2</b>　你最想交給機器人處理的一件事是什麼？\n"
                         "（例如：自動回覆客人、訂單自動通知、付費會員到期自動移出…）",
                         reply_markup=kb([btn("取消", "menu")]))


@router.message(Quote.wish, F.text)
async def quote_wish(message: Message, state: FSMContext, bot: Bot, ctx: AppContext, user: User):
    data = await state.get_data()
    await state.clear()
    async with ctx.db.session() as s:
        lead = Lead(user_id=user.id, username=message.from_user.username, full_name=message.from_user.full_name,
                    business=data.get("business", ""), wish=message.text[:500])
        s.add(lead)
        await s.commit()
    await message.answer("✅ 收到了！我們會在 24 小時內透過 Telegram 聯絡你，給你建議做法和報價。\n\n"
                         "在這之前，歡迎繼續試玩其他功能 👇",
                         reply_markup=kb([btn("⬅️ 回主選單", "menu")]))
    owner = ctx.settings.owner_chat_id
    if owner:
        who = f"@{e(lead.username)}" if lead.username else "（沒有設定 username）"
        when = to_local(lead.created_at, ctx.settings.zone).strftime("%Y-%m-%d %H:%M")
        await safe_send(
            bot, owner,
            f"🆕 <b>新名單（有人按了報價）</b>\n\n"
            f"名字：{e(lead.full_name or '')}\n帳號：{who}\nchat id：<code>{lead.user_id}</code>\n"
            f"生意：{e(lead.business)}\n最想交給機器人：{e(lead.wish)}\n時間：{when}",
            kb([btn("💬 開啟對話", url=f"tg://user?id={lead.user_id}")]),
        )


# ---------------------------------------------------------------- 擁有者工具
@router.message(Command("myid"))
async def cmd_myid(message: Message):
    await message.answer(f"你的 chat id：<code>{message.from_user.id}</code>\n（填進 .env 的 OWNER_CHAT_ID）")


@router.message(Command("chatid"))
async def cmd_chatid(message: Message, ctx: AppContext):
    if message.chat.type == "private":
        await message.answer("把我加進群組或頻道後，在那裡傳 /chatid 就會告訴你那個群組的 ID。")
        return
    # 匿名管理員發的訊息：sender_chat 就是群組本身（只有管理員能這樣發），視同擁有者
    anonymous_admin = message.sender_chat is not None and message.sender_chat.id == message.chat.id
    if (ctx.settings.owner_chat_id and not anonymous_admin and message.from_user
            and message.from_user.id != ctx.settings.owner_chat_id):
        return
    await message.answer(f"這個{('頻道' if message.chat.type == 'channel' else '群組')}的 ID：<code>{message.chat.id}</code>")


@router.channel_post(Command("chatid"))
async def channel_chatid(message: Message):
    # 頻道貼文只有頻道管理員能發，所以不另外檢查身分
    await message.answer(f"這個頻道的 ID：<code>{message.chat.id}</code>\n（記下來後可以刪掉這則訊息）")


@router.my_chat_member()
async def on_bot_membership_changed(event: ChatMemberUpdated, bot: Bot, ctx: AppContext):
    """機器人被加進群組／頻道或被設成管理員時，私訊擁有者該群組的 ID，方便填 .env。"""
    owner = ctx.settings.owner_chat_id
    if not owner or event.chat.type == "private":
        return
    status = event.new_chat_member.status
    kind = "頻道" if event.chat.type == "channel" else "群組"
    label = {"administrator": "管理員", "member": "一般成員", "left": "已離開", "kicked": "被移除",
             "restricted": "受限制成員"}.get(status, status)
    await safe_send(bot, owner, f"🤖 機器人在{kind}「{e(event.chat.title or '')}」的身分變成：{label}\n"
                                f"ID：<code>{event.chat.id}</code>")


@router.message(Command("leads"))
async def cmd_leads_xlsx(message: Message, ctx: AppContext):
    if message.from_user.id != ctx.settings.owner_chat_id:
        return
    await send_leads_xlsx(message.bot, ctx, message.chat.id)


async def send_leads_xlsx(bot: Bot, ctx: AppContext, chat_id: int):
    from sqlalchemy import select

    async with ctx.db.session() as s:
        leads = list((await s.execute(select(Lead).order_by(Lead.id.desc()))).scalars())
    rows = [[l.id, to_local(l.created_at, ctx.settings.zone).strftime("%Y-%m-%d %H:%M"), l.full_name or "",
             f"@{l.username}" if l.username else "", l.user_id, l.business, l.wish] for l in leads]
    data = make_xlsx(["編號", "時間", "名字", "帳號", "chat id", "生意", "最想交給機器人"], rows, "名單")
    await bot.send_document(chat_id, BufferedInputFile(data, "leads.xlsx"), caption=f"📤 名單共 {len(rows)} 筆")
