"""私訊的共用前置處理：建立訪客沙盒、逾時自動重置、設定語言、記錄點擊。"""
from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from .context import AppContext
from .db import Event
from .flows import kick_member
from .i18n import LANG_CACHE, current_lang
from .services.shop import ensure_user, reset_sandbox, sandbox_expired

log = logging.getLogger(__name__)


def _module_of(event: TelegramObject) -> tuple[str | None, str]:
    if isinstance(event, CallbackQuery) and event.data:
        parts = event.data.split(":")
        head = parts[0]
        if head == "v" and len(parts) > 1:
            return parts[1], "view"
        if head in {"m1", "m2", "m4", "m5", "m6", "m7", "m8"}:
            return head, ":".join(parts[1:3])
        if head == "pay":
            return "pay", parts[1] if len(parts) > 1 else ""
        if head in {"quote", "reset", "lang", "menu"}:
            return head, ""
        return None, ""
    if isinstance(event, Message) and event.text and event.text.startswith("/start"):
        return "start", ""
    return None, ""


class UserMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        ctx: AppContext = data["ctx"]
        tg_user = data.get("event_from_user")
        chat = data.get("event_chat")
        if tg_user is None or tg_user.is_bot or chat is None or chat.type != "private":
            return await handler(event, data)

        async with ctx.db.session() as s:
            user, created = await ensure_user(s, tg_user.id, tg_user.username, tg_user.full_name, ctx.seed)
            if not created and sandbox_expired(user, ctx.settings.sandbox_reset_hours):
                active = await reset_sandbox(s, user.id, ctx.seed)
                for m in active:
                    await kick_member(data["bot"], ctx, m)
                user = await s.get(type(user), user.id)
                data["sandbox_was_reset"] = True
            module, action = _module_of(event)
            if module:
                s.add(Event(user_id=user.id, module=module, action=action[:64]))
                await s.commit()

        LANG_CACHE[user.id] = user.lang
        current_lang.set(user.lang)
        data["user"] = user
        data["is_new_user"] = created
        return await handler(event, data)
