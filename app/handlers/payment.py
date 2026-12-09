"""付款（展示版）：訂單付款、模擬付款完成、取消付款。不串金流、不會真的扣款。"""
from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery
from sqlalchemy import select

from ..context import AppContext
from ..db import Order, Payment, User, utcnow
from ..flows import on_paid, send_payment_screen
from ..services import payments as pay
from ..ui import back_main, kb

router = Router(name="payment")

STATUS = {"pending": "⏳ 待付款", "paid": "✅ 已付款", "expired": "⌛ 逾時", "cancelled": "✖️ 已取消"}


async def _get_own_payment(ctx: AppContext, user: User, pid: int) -> Payment | None:
    async with ctx.db.session() as s:
        p = await s.get(Payment, pid)
    return p if p and p.user_id == user.id else None


@router.callback_query(F.data.startswith("pay:order:"))
async def cb_pay_order(cb: CallbackQuery, ctx: AppContext, user: User):
    oid = int(cb.data.split(":")[2])
    async with ctx.db.session() as s:
        o = await s.get(Order, oid)
        existing = (await s.execute(
            select(Payment).where(Payment.order_id == oid, Payment.status == "pending")
        )).scalars().all()
    if not o or o.user_id != user.id:
        await cb.answer("找不到這張訂單")
        return
    if o.status != "pending":
        await cb.answer("這張訂單已經不是待付款狀態")
        return
    await cb.answer()
    for p in existing:
        if p.expires_at > utcnow():
            await send_payment_screen(cb.bot, ctx, user.id, p, f"訂單 {o.order_no} 付款")
            return
    async with ctx.db.session() as s:
        p = await pay.create_payment(s, ctx.settings, user_id=user.id, base_units=o.total_units,
                                     purpose="order", order_id=oid)
    await send_payment_screen(cb.bot, ctx, user.id, p, f"訂單 {o.order_no} 付款")


@router.callback_query(F.data.startswith("pay:sim:"))
async def cb_simulate(cb: CallbackQuery, bot: Bot, ctx: AppContext, user: User):
    """模擬：客人付款完成 → 訂單改已付款／開通會員 → 客人與老闆都收到通知。"""
    p = await _get_own_payment(ctx, user, int(cb.data.split(":")[2]))
    if not p:
        await cb.answer("找不到這筆付款")
        return
    async with ctx.db.session() as s:
        p = await s.get(Payment, p.id)
        if p.status == "pending" and p.expires_at <= utcnow():
            p.status = "expired"
            await s.commit()
        ok = await pay.mark_paid(s, p)
    if not ok:
        await cb.answer(f"這筆付款狀態：{STATUS.get(p.status, p.status)}")
        return
    await cb.answer("✅ 模擬付款完成")
    await on_paid(bot, ctx, p.id)


@router.callback_query(F.data.startswith("pay:cancel:"))
async def cb_cancel(cb: CallbackQuery, ctx: AppContext, user: User):
    async with ctx.db.session() as s:
        p = await s.get(Payment, int(cb.data.split(":")[2]))
        if p and p.user_id == user.id and p.status == "pending":
            p.status = "cancelled"
            await s.commit()
    await cb.answer("已取消這筆付款")
    await cb.message.answer("✖️ 已取消這筆付款。", reply_markup=kb(back_main()))
