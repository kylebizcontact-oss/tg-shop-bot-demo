"""M7 AI 客服助理：依店家資料回答自由提問，答不出來就轉真人（M5）。沒有金鑰就顯示「尚未啟用」。"""
from __future__ import annotations

from datetime import datetime

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from ..context import AppContext
from ..db import AiUsage, User
from ..registry import home
from ..services.ai import HANDOFF, AIError, build_system_prompt
from ..services.money import price
from ..services.shop import get_shop, list_faqs, list_products
from ..states import AIChat
from ..ui import back_main, btn, customer_code, e, kb, notify_owner_view, show, view_badge, view_toggle

router = Router(name="m7")


@router.callback_query(F.data == "m7")
async def cb_home(cb: CallbackQuery, state: FSMContext, ctx: AppContext, user: User):
    await state.clear()
    await render_home(cb, ctx, user)
    await cb.answer()


@home("m7")
async def render_home(target, ctx: AppContext, user: User):
    intro = ("讀你提供的商品和店家規則，用自然的話回答客人的各種問題；"
             "資料裡沒有的不會亂編，答不出來就自動轉真人客服。")
    if ctx.ai is None:
        await show(target, f"🧠 <b>AI 客服助理｜{view_badge(user.view)}</b>\n\n{intro}\n\n"
                           "⚠️ <b>AI 模組尚未啟用</b>（老闆還沒設定 AI 金鑰）。",
                   kb(view_toggle("m7", user.view), back_main()))
        return
    if user.view == "owner":
        text = (f"🧠 <b>AI 客服助理｜{view_badge(user.view)}</b>\n\n{intro}\n\n"
                "AI 讀的就是你在「自動客服」後台改的價格和常見問題，<b>改一次，兩邊同步</b>。\n"
                f"每位客人每天最多問 {ctx.settings.ai_daily_limit_per_user} 題，避免費用被刷爆。")
        markup = kb([btn("💲 去改價格／FAQ", "m1:ep")], view_toggle("m7", user.view), back_main())
    else:
        text = (f"🧠 <b>AI 客服助理｜{view_badge(user.view)}</b>\n\n{intro}\n\n"
                "試著問問看：\n• 送朋友的話買哪個好？\n• 我喝不慣酸的，推薦哪一款？\n• 下午訂明天會到嗎？")
        markup = kb([btn("💬 開始問 AI", "m7:start")], view_toggle("m7", user.view), back_main())
    await show(target, text, markup)


@router.callback_query(F.data == "m7:start")
async def cb_start(cb: CallbackQuery, state: FSMContext, ctx: AppContext):
    if ctx.ai is None:
        await cb.answer("AI 模組尚未啟用", show_alert=True)
        return
    await state.set_state(AIChat.active)
    await cb.answer()
    await cb.message.answer("🧠 直接輸入你的問題吧 👇", reply_markup=kb([btn("🛑 結束", "m7:end")]))


@router.callback_query(F.data == "m7:end")
async def cb_end(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await cb.answer()
    await cb.message.answer("已結束 AI 客服。", reply_markup=kb([btn("⬅️ 回 AI 客服", "m7")], back_main()))


async def _system_prompt(ctx: AppContext, user_id: int) -> str:
    async with ctx.db.session() as s:
        products = await list_products(s, user_id)
        faqs = await list_faqs(s, user_id)
        shop = await get_shop(s, user_id)
    sd = ctx.seed["shop"]
    return build_system_prompt(
        ctx.seed["ai"]["persona"], sd["name"], sd["intro"], f"每天 {shop.open_time}–{shop.close_time}",
        [(p.name, price(p.price_units), p.description) for p in products],
        [(f.question, f.answer) for f in faqs], sd["how_to_order"], sd["shipping"],
    )


@router.message(AIChat.active, F.text)
async def on_question(message: Message, bot: Bot, ctx: AppContext, user: User):
    day = datetime.now(ctx.settings.zone).strftime("%Y-%m-%d")
    async with ctx.db.session() as s:
        usage = await s.get(AiUsage, (user.id, day)) or AiUsage(user_id=user.id, day=day, count=0)
        if usage.count >= ctx.settings.ai_daily_limit_per_user:
            await message.answer(f"今天的 AI 提問次數已用完（每天 {ctx.settings.ai_daily_limit_per_user} 題），明天再來 🙏",
                                 reply_markup=kb(back_main()))
            return
        usage.count += 1
        await s.merge(usage)
        await s.commit()
    await bot.send_chat_action(message.chat.id, "typing")
    try:
        answer = await ctx.ai.answer(await _system_prompt(ctx, user.id), message.text[:500])
    except AIError:
        await message.answer("AI 暫時無法回覆，我幫你轉真人客服 🙋", reply_markup=kb([btn("🎧 轉真人客服", "m5:start")]))
        return
    if not answer or HANDOFF in answer:
        await message.answer("🧠 這個問題我幫你轉給真人客服，請稍等 🙋",
                             reply_markup=kb([btn("🎧 跟真人客服說", "m5:start")], [btn("🛑 結束", "m7:end")]))
        await notify_owner_view(bot, user.id, f"🧠➡️🙋 AI 答不出來，已轉真人\n客人 {customer_code(user.id)} 問：「{e(message.text)}」")
        return
    await message.answer(f"🧠 <b>AI 客服</b>：\n{e(answer)}", reply_markup=kb([btn("🛑 結束", "m7:end")]))
