"""沒有在任何流程中的私訊：先試關鍵字自動回覆（M1），再看是不是非營業時間，最後給選單。"""
from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.filters import StateFilter
from aiogram.types import CallbackQuery, Message

from ..context import AppContext
from ..db import User
from ..ui import back_main, btn, kb
from .m1_support import keyword_reply, off_hours_reply

router = Router(name="fallback")
router.message.filter(F.chat.type == "private")


@router.message(StateFilter(None), F.text)
async def on_text(message: Message, bot: Bot, ctx: AppContext, user: User):
    if message.text.startswith("/"):
        await message.answer("看不懂這個指令，按 /start 回主選單。")
        return
    if await keyword_reply(message, ctx, user):
        return
    if await off_hours_reply(message, bot, ctx, user):
        return
    rows = [[btn("🙋 聯絡真人", "m1:human")]]
    if ctx.ai is not None:
        rows.insert(0, [btn("🧠 讓 AI 客服回答", "m7:start")])
    await message.answer(
        "🤖 這句我還看不懂 🙏\n你可以換個說法（例如「多少錢」「運費」「多久到」），或用下面的按鈕。",
        reply_markup=kb(*rows, back_main()),
    )


@router.message(StateFilter(None))
async def on_other(message: Message):
    await message.answer("收到！要試玩功能請按下面按鈕 👇", reply_markup=kb(back_main()))


@router.message(~StateFilter(None))
async def on_wrong_type_in_form(message: Message):
    await message.answer("請用文字回覆，或按「取消」離開。", reply_markup=kb(back_main()))


@router.callback_query()
async def on_stale_button(cb: CallbackQuery):
    await cb.answer("這個按鈕已經過期了，請回主選單重新開始。", show_alert=True)
