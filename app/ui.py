"""按鈕、畫面切換、通知等共用小工具。"""
from __future__ import annotations

import hashlib
import html
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

log = logging.getLogger(__name__)

OWNER_HEAD = "🔔 <b>【老闆收到的通知】</b>\n"
CUSTOMER_HEAD = "📩 <b>【客人收到的通知】</b>\n"
MOCK_HEAD = "🧪 <b>【模擬】這是流程示範，不會真的扣款</b>\n"

e = html.escape


def btn(text: str, data: str | None = None, url: str | None = None) -> InlineKeyboardButton:
    if url:
        return InlineKeyboardButton(text=text, url=url)
    return InlineKeyboardButton(text=text, callback_data=data)


def kb(*rows: list[InlineKeyboardButton] | InlineKeyboardButton) -> InlineKeyboardMarkup:
    out = []
    for r in rows:
        if not r:  # None 或空的一列都略過
            continue
        out.append(r if isinstance(r, list) else [r])
    return InlineKeyboardMarkup(inline_keyboard=out)


def back_main() -> list[InlineKeyboardButton]:
    return [btn("⬅️ 回主選單", "menu")]


def view_toggle(module: str, view: str) -> list[InlineKeyboardButton]:
    if view == "owner":
        return [btn("👤 切換到客人視角", f"v:{module}")]
    return [btn("🧑‍💼 切換到老闆視角", f"v:{module}")]


def view_badge(view: str) -> str:
    return "🧑‍💼 老闆視角" if view == "owner" else "👤 客人視角"


def customer_code(user_id: int) -> str:
    """客人代號（不顯示真實帳號）。不用 # 開頭，避免被 Telegram 當成 hashtag。"""
    return "C-" + hashlib.sha1(str(user_id).encode()).hexdigest()[:4].upper()


AGENTS = ["客服小美", "客服阿傑", "客服小芳"]


def agent_for(user_id: int) -> str:
    return AGENTS[int(hashlib.sha1(str(user_id).encode()).hexdigest(), 16) % len(AGENTS)]


async def show(target: CallbackQuery | Message, text: str, markup: InlineKeyboardMarkup | None = None) -> Message | None:
    """按鈕觸發時盡量原地更新畫面；不能更新（例如原訊息是圖片）就發新訊息。"""
    if isinstance(target, CallbackQuery):
        msg = target.message
        try:
            if msg and msg.text is not None:
                return await msg.edit_text(text, reply_markup=markup, disable_web_page_preview=True)
        except TelegramBadRequest as ex:
            if "message is not modified" in str(ex):
                return None
        if msg:
            return await msg.answer(text, reply_markup=markup, disable_web_page_preview=True)
        return await target.bot.send_message(target.from_user.id, text, reply_markup=markup)
    return await target.answer(text, reply_markup=markup, disable_web_page_preview=True)


async def safe_send(bot: Bot, chat_id: int, text: str, markup: InlineKeyboardMarkup | None = None, **kw) -> Message | None:
    try:
        return await bot.send_message(chat_id, text, reply_markup=markup, disable_web_page_preview=True, **kw)
    except (TelegramForbiddenError, TelegramBadRequest) as ex:
        log.info("訊息送不出去 chat=%s：%s", chat_id, ex)
        return None


async def notify_owner_view(bot: Bot, user_id: int, text: str, markup: InlineKeyboardMarkup | None = None) -> None:
    """示範：老闆收到的通知，直接發給訪客本人。"""
    await safe_send(bot, user_id, OWNER_HEAD + text, markup)


async def notify_customer_view(bot: Bot, user_id: int, text: str, markup: InlineKeyboardMarkup | None = None) -> None:
    await safe_send(bot, user_id, CUSTOMER_HEAD + text, markup)
