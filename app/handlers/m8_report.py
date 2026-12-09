"""M8 營運報表：今日營收、訂單數、熱門商品、待處理事項；可設定每天固定時間自動推播。"""
from __future__ import annotations

from datetime import datetime, timedelta

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from ..context import AppContext
from ..db import KV, User, utcnow
from ..registry import home
from ..services.reports import render_sandbox_report, sandbox_report
from ..services.shop import to_local
from ..ui import back_main, btn, kb, show

router = Router(name="m8")


@router.callback_query(F.data == "m8")
async def cb_home(cb: CallbackQuery, state: FSMContext, ctx: AppContext, user: User):
    await state.clear()
    await render_home(cb, ctx, user)
    await cb.answer()


@home("m8")
async def render_home(target, ctx: AppContext, user: User):
    async with ctx.db.session() as s:
        u = await s.get(User, user.id)
    push = f"開（每天 {u.report_push_time}）" if u.report_push else "關"
    text = ("📊 <b>營運報表｜🧑‍💼 老闆視角</b>\n\n"
            "不用開電腦，營收、訂單數、熱門商品、待處理事項，每天自動推到你的 TG。\n\n"
            "數字來自你在這裡的示範訂單：先去「下單」下幾張、付款、改狀態，報表就會有數字。")
    await show(target, text, kb(
        [btn("📊 產生今日報表", "m8:now")],
        [btn(f"⏰ 每日自動推播：{push}", "m8:toggle")],
        [btn("🧪 1 分鐘後推一次看看", "m8:once")],
        [btn("🛒 去下單", "m2:cat")],
        back_main(),
    ))


@router.callback_query(F.data == "m8:now")
async def cb_now(cb: CallbackQuery, ctx: AppContext, user: User):
    now = datetime.now(ctx.settings.zone)
    async with ctx.db.session() as s:
        rep = await sandbox_report(s, user.id, ctx.settings.zone, now)
    await cb.answer()
    await cb.message.answer(render_sandbox_report(rep, now.strftime("%m/%d")),
                            reply_markup=kb([btn("⬅️ 回營運報表", "m8")], back_main()))


@router.callback_query(F.data == "m8:toggle")
async def cb_toggle(cb: CallbackQuery, ctx: AppContext, user: User):
    async with ctx.db.session() as s:
        u = await s.get(User, user.id)
        u.report_push = not u.report_push
        u.report_push_time = ctx.settings.daily_report_time
        await s.commit()
        on = u.report_push
    await cb.answer(f"✅ 已開啟：每天 {ctx.settings.daily_report_time} 推播" if on else "已關閉每日推播")
    await render_home(cb, ctx, user)


@router.callback_query(F.data == "m8:once")
async def cb_once(cb: CallbackQuery, ctx: AppContext, user: User):
    at = utcnow() + timedelta(minutes=1)
    async with ctx.db.session() as s:
        await s.merge(KV(key=f"push_once:{user.id}", value=at.isoformat()))
        await s.commit()
    when = to_local(at, ctx.settings.zone).strftime("%H:%M")
    await cb.answer(f"⏰ {when} 會自動推一次報表給你", show_alert=True)
