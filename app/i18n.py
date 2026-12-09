"""繁／简切換：所有送出去的文字與按鈕，依收訊者的語言自動轉換（OpenCC t2s）。

程式裡一律寫繁體中文；使用者選「简」時，在送出前統一轉成簡體。
"""
from __future__ import annotations

import contextvars
from functools import lru_cache

from aiogram import Bot
from aiogram.client.session.middlewares.base import BaseRequestMiddleware, NextRequestMiddlewareType
from aiogram.methods.base import Response, TelegramMethod, TelegramType
from aiogram.types import InlineKeyboardMarkup, ReplyKeyboardMarkup

# 目前這個 update 的使用者語言（給沒有 chat_id 的 API，例如 answerCallbackQuery）
current_lang: contextvars.ContextVar[str] = contextvars.ContextVar("current_lang", default="tc")

# chat_id -> 'tc' / 'sc'
LANG_CACHE: dict[int, str] = {}


@lru_cache(maxsize=1)
def _converter():
    import opencc  # opencc-python-reimplemented

    return opencc.OpenCC("t2s")


# OpenCC 的 t2s 會把「帳」轉成「帐」，大陸慣用「账」
_SC_FIXES = {"对帐": "对账", "到帐": "到账", "入帐": "入账", "帐号": "账号", "帐户": "账户", "帐款": "账款"}


@lru_cache(maxsize=4096)
def to_simplified(text: str) -> str:
    out = _converter().convert(text)
    for a, b in _SC_FIXES.items():
        out = out.replace(a, b)
    return out


def convert(text: str | None, lang: str) -> str | None:
    if not text or lang != "sc":
        return text
    return to_simplified(text)


def _convert_markup(markup, lang: str):
    if isinstance(markup, InlineKeyboardMarkup):
        rows = [[b.model_copy(update={"text": convert(b.text, lang)}) for b in row] for row in markup.inline_keyboard]
        return markup.model_copy(update={"inline_keyboard": rows})
    if isinstance(markup, ReplyKeyboardMarkup):
        rows = [[b.model_copy(update={"text": convert(b.text, lang)}) for b in row] for row in markup.keyboard]
        return markup.model_copy(update={"keyboard": rows})
    return markup


class LangRequestMiddleware(BaseRequestMiddleware):
    async def __call__(
        self,
        make_request: NextRequestMiddlewareType[TelegramType],
        bot: Bot,
        method: TelegramMethod[TelegramType],
    ) -> Response[TelegramType]:
        chat_id = getattr(method, "chat_id", None)
        if isinstance(chat_id, int) and chat_id in LANG_CACHE:
            lang = LANG_CACHE[chat_id]
        elif isinstance(chat_id, int) and chat_id < 0:
            lang = "tc"  # 群組一律繁體
        else:
            lang = current_lang.get()
        if lang == "sc":
            for attr in ("text", "caption"):
                val = getattr(method, attr, None)
                if isinstance(val, str):
                    setattr(method, attr, convert(val, lang))
            markup = getattr(method, "reply_markup", None)
            if markup is not None:
                method.reply_markup = _convert_markup(markup, lang)
        return await make_request(bot, method)
