"""啟動：python -m app"""
from __future__ import annotations

import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, BotCommandScopeAllPrivateChats
from sqlalchemy import select

from .config import get_settings
from .context import AppContext, load_seed
from .db import Database, User
from .handlers import build_router
from .i18n import LANG_CACHE, LangRequestMiddleware
from .jobs import Scheduler
from .logging_setup import setup_logging
from .middlewares import UserMiddleware
from .services.ai import AIProvider

log = logging.getLogger("app")

BOT_DESCRIPTION = (
    "👋 這是 Telegram 商家機器人示範大廳。\n\n"
    "用一間虛構的「示範小舖」，讓你親手試玩 7 種 TG 商家最常用的機器人：自動客服、下單與付款、"
    "付費會員群、多客服轉接、群組管理、AI 客服、營運報表。\n\n按下方「開始」就能試玩。"
)
BOT_SHORT = "親手試玩 7 種 TG 商家機器人：自動客服、下單與付款、付費會員群、多客服轉接…"


async def setup_bot_profile(bot: Bot) -> None:
    """設定指令選單與機器人簡介（失敗不影響啟動）。"""
    try:
        await bot.set_my_commands(
            [BotCommand(command="start", description="打開主選單"),
             BotCommand(command="menu", description="回主選單"),
             BotCommand(command="help", description="使用說明"),
             BotCommand(command="myid", description="查看我的 chat id")],
            scope=BotCommandScopeAllPrivateChats(),
        )
        current = await bot.get_my_description()
        if current.description != BOT_DESCRIPTION:
            await bot.set_my_description(BOT_DESCRIPTION)
        current_short = await bot.get_my_short_description()
        if current_short.short_description != BOT_SHORT:
            await bot.set_my_short_description(BOT_SHORT)
    except Exception as ex:  # noqa: BLE001
        log.warning("設定機器人簡介失敗：%s", ex)


async def main() -> None:
    st = get_settings()
    setup_logging(st.secrets())
    if not st.bot_token:
        print("❌ 還沒設定 BOT_TOKEN。請複製 .env.example 成 .env，填入 @BotFather 給你的 token 後再啟動。")
        sys.exit(1)

    db = Database(st.database_url)
    await db.create_all()
    async with db.session() as s:
        for uid, lang in (await s.execute(select(User.id, User.lang))).all():
            LANG_CACHE[uid] = lang

    ai = AIProvider(st.ai_provider_resolved, st.ai_key, st.ai_model) if st.ai_ready else None
    load_seed()

    bot = Bot(st.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    bot.session.middleware(LangRequestMiddleware())
    me = await bot.get_me()
    ctx = AppContext(settings=st, db=db, ai=ai, bot_username=me.username or "")

    dp = Dispatcher(storage=MemoryStorage())
    dp["ctx"] = ctx
    dp.message.outer_middleware(UserMiddleware())
    dp.callback_query.outer_middleware(UserMiddleware())
    dp.include_router(build_router())

    await setup_bot_profile(bot)
    scheduler = Scheduler(bot, ctx)
    scheduler.start()
    log.info(
        "機器人啟動：@%s｜M4 頻道=%s｜M6 群組=%s｜M7 AI=%s",
        me.username, "有" if st.demo_channel_id else "無",
        "有" if st.demo_group_id else "無", "開" if ai else "關",
    )
    try:
        allowed = sorted(set(dp.resolve_used_update_types()) | {"chat_member", "my_chat_member", "channel_post"})
        await dp.start_polling(bot, allowed_updates=allowed)
    finally:
        await scheduler.stop()
        if ai:
            await ai.close()
        await bot.session.close()
        await db.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
