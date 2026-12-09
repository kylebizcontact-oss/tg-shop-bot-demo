from datetime import timedelta

from app.db import Order, Payment, utcnow
from app.flows import on_paid
from app.services import payments as pay
from app.services.money import to_units
from app.services.shop import create_order, ensure_user, list_products

from .conftest import OWNER, VISITOR_A, VISITOR_B


async def test_create_payment_uses_order_amount(db, settings):
    async with db.session() as s:
        p = await pay.create_payment(s, settings, user_id=VISITOR_A, base_units=to_units("990"), purpose="demo")
        assert p.amount_units == 990 and p.status == "pending" and p.mode == "mock"
        minutes = (p.expires_at - p.created_at).total_seconds() / 60
        assert abs(minutes - settings.payment_window_minutes) < 0.01


async def test_mark_paid_once(db, settings):
    async with db.session() as s:
        p = await pay.create_payment(s, settings, user_id=VISITOR_A, base_units=500, purpose="demo")
        assert await pay.mark_paid(s, p)
        assert p.status == "paid" and p.txid == f"DEMO-{p.id:06d}" and p.paid_at is not None
        # 同一筆不能付兩次
        assert not await pay.mark_paid(s, p)


async def test_cancelled_cannot_be_paid(db, settings):
    async with db.session() as s:
        p = await pay.create_payment(s, settings, user_id=VISITOR_A, base_units=500, purpose="demo")
        p.status = "cancelled"
        await s.commit()
        assert not await pay.mark_paid(s, p)
        assert p.status == "cancelled"


async def test_latest_pending_is_per_user(db, settings):
    async with db.session() as s:
        pa = await pay.create_payment(s, settings, user_id=VISITOR_A, base_units=100, purpose="demo")
        await pay.create_payment(s, settings, user_id=VISITOR_B, base_units=200, purpose="demo")
        got = await pay.latest_pending(s, VISITOR_A)
        assert got is not None and got.id == pa.id


async def test_expire(db, settings):
    async with db.session() as s:
        p = await pay.create_payment(s, settings, user_id=VISITOR_A, base_units=100, purpose="demo")
        p.expires_at = utcnow() - timedelta(minutes=10)
        await s.commit()
        rows = await pay.expire_payments(s)
        assert [r.id for r in rows] == [p.id] and rows[0].status == "expired"


async def test_on_paid_marks_order_and_notifies_both_sides(db, ctx, seed, fake_bot):
    async with db.session() as s:
        await ensure_user(s, VISITOR_A, "a", "A", seed)
        prod = (await list_products(s, VISITOR_A))[0]
        order = await create_order(s, VISITOR_A, {str(prod.id): 1},
                                   {"name": "王小明", "phone": "0900", "address": "台北"}, ctx.settings.zone)
        p = await pay.create_payment(s, ctx.settings, user_id=VISITOR_A, base_units=order.total_units,
                                     purpose="order", order_id=order.id)
        assert await pay.mark_paid(s, p)
    await on_paid(fake_bot, ctx, p.id)
    async with db.session() as s:
        o = await s.get(Order, order.id)
        assert o.status == "paid"
        p = await s.get(Payment, p.id)
        assert p.status == "paid"
    texts = [t for _, t in fake_bot.sent]
    assert any("付款成功" in t for t in texts)  # 客人收到
    assert any("收到款項" in t and order.order_no in t for t in texts)  # 老闆視角收到
    assert all(chat_id in (VISITOR_A, OWNER) for chat_id, _ in fake_bot.sent)
