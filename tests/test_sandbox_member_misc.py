import logging
from datetime import timedelta

from sqlalchemy import select

from app.db import Membership, Order, utcnow
from app.flows import activate_membership
from app.i18n import convert
from app.jobs import Scheduler
from app.logging_setup import RedactFilter
from app.services import payments as pay
from app.services.money import to_units
from app.services.reports import sandbox_report
from app.services.shop import (
    CARTS,
    create_order,
    ensure_user,
    list_faqs,
    list_products,
    reset_sandbox,
    sandbox_expired,
)

from .conftest import VISITOR_A, VISITOR_B


async def test_sandbox_isolation_and_reset(db, ctx, seed):
    async with db.session() as s:
        await ensure_user(s, VISITOR_A, "a", "A", seed)
        await ensure_user(s, VISITOR_B, "b", "B", seed)
        pa = (await list_products(s, VISITOR_A))[0]
        pa.price_units = to_units("600")
        await s.commit()
        pb = (await list_products(s, VISITOR_B))[0]
        assert pb.price_units != to_units("600")  # B 不受 A 影響
        order = await create_order(s, VISITOR_A, {str(pa.id): 2}, {"name": "王小明", "phone": "0912", "address": "台北"},
                                   ctx.settings.zone)
        assert order.order_no.startswith("DEMO-") and order.order_no.endswith("-0001")
        assert order.total_units == to_units("1200")  # 滿 1,000 免運
        assert (await s.execute(select(Order).where(Order.user_id == VISITOR_B))).first() is None

    CARTS[VISITOR_A] = {"1": 1}
    async with db.session() as s:
        await reset_sandbox(s, VISITOR_A, seed)
        prods = await list_products(s, VISITOR_A)
        assert prods[0].price_units == to_units(seed["products"][0]["price"])
        assert (await s.execute(select(Order).where(Order.user_id == VISITOR_A))).first() is None
        assert len(await list_faqs(s, VISITOR_A)) == len(seed["faqs"])
        assert len(await list_products(s, VISITOR_B)) == len(seed["products"])  # B 的資料還在
    assert VISITOR_A not in CARTS


async def test_shipping_fee_under_threshold(db, ctx, seed):
    async with db.session() as s:
        await ensure_user(s, VISITOR_A, "a", "A", seed)
        drip = [p for p in await list_products(s, VISITOR_A) if p.sku == "DRIP-10"][0]
        o = await create_order(s, VISITOR_A, {str(drip.id): 1}, {}, ctx.settings.zone)
        assert o.total_units == to_units("330")  # 250 + 運費 80
        assert o.items[-1]["name"] == "運費"


async def test_sandbox_expiry_flag(db, seed):
    async with db.session() as s:
        u, _ = await ensure_user(s, VISITOR_A, "a", "A", seed)
        assert not sandbox_expired(u, 24)
        u.sandbox_started_at = utcnow() - timedelta(hours=25)
        assert sandbox_expired(u, 24)


async def test_membership_activate_remind_expire(db, ctx, seed, fake_bot):
    async with db.session() as s:
        await ensure_user(s, VISITOR_A, "a", "A", seed)
        p = await pay.create_payment(s, ctx.settings, user_id=VISITOR_A, base_units=to_units("199"), purpose="member")
        s.add(Membership(user_id=VISITOR_A, payment_id=p.id, status="awaiting"))
        await s.commit()
    await activate_membership(fake_bot, ctx, p)
    # 一次性、有時限的邀請連結
    inv = fake_bot.invites[0]
    assert inv["member_limit"] == 1 and inv["expire_date"] is not None
    async with db.session() as s:
        m = (await s.execute(select(Membership).where(Membership.user_id == VISITOR_A))).scalar_one()
        assert m.status == "active"
        minutes = (m.expires_at - m.starts_at).total_seconds() / 60
        assert abs(minutes - ctx.settings.membership_minutes) < 0.01
        # 快到期 → 提醒
        m.expires_at = utcnow() + timedelta(minutes=1)
        await s.commit()
    sch = Scheduler(fake_bot, ctx)
    await sch.memberships()
    assert any("即將到期" in t for _, t in fake_bot.sent)
    async with db.session() as s:
        m = (await s.execute(select(Membership).where(Membership.user_id == VISITOR_A))).scalar_one()
        assert m.reminded
        m.expires_at = utcnow() - timedelta(seconds=1)
        await s.commit()
    await sch.memberships()
    # 到期：ban 後立刻 unban（之後可以再加入）
    assert fake_bot.banned == [(ctx.settings.demo_channel_id, VISITOR_A)]
    assert fake_bot.unbanned == [(ctx.settings.demo_channel_id, VISITOR_A)]
    async with db.session() as s:
        m = (await s.execute(select(Membership).where(Membership.user_id == VISITOR_A))).scalar_one()
        assert m.status == "expired"
    # 再付款 → 可以重新加入（新的邀請連結）
    async with db.session() as s:
        p2 = await pay.create_payment(s, ctx.settings, user_id=VISITOR_A, base_units=to_units("199"), purpose="member")
        s.add(Membership(user_id=VISITOR_A, payment_id=p2.id, status="awaiting"))
        await s.commit()
    await activate_membership(fake_bot, ctx, p2)
    assert len(fake_bot.invites) == 2


async def test_report_numbers_match_db(db, ctx, seed):
    async with db.session() as s:
        await ensure_user(s, VISITOR_A, "a", "A", seed)
        prods = await list_products(s, VISITOR_A)
        o1 = await create_order(s, VISITOR_A, {str(prods[0].id): 3}, {}, ctx.settings.zone)  # 380 × 3 = 1,140（免運）
        await create_order(s, VISITOR_A, {str(prods[1].id): 1}, {}, ctx.settings.zone)  # 320 + 運費 80
        o1.status = "paid"
        await s.commit()
        rep = await sandbox_report(s, VISITOR_A, ctx.settings.zone)
        assert rep.order_count == 2 and rep.paid_count == 1
        assert rep.revenue_units == o1.total_units == to_units("1140")
        assert rep.pending_payment == 1 and rep.to_ship == 1
        assert rep.top[0] == (prods[0].name, 3)


def test_log_redaction(settings):
    flt = RedactFilter(settings.secrets() + ["sk-ant-secret-key-1234567890"])
    rec = logging.LogRecord("x", logging.INFO, __file__, 1,
                            "token=%s key=%s url=https://api.telegram.org/bot%s/getMe",
                            (settings.bot_token, "sk-ant-secret-key-1234567890", settings.bot_token), None)
    flt.filter(rec)
    out = rec.getMessage()
    assert settings.bot_token not in out
    assert "sk-ant-secret-key-1234567890" not in out
    assert "••••" in out
    # 沒列在 secrets 裡的 bot token 也會被 pattern 遮掉
    rec2 = logging.LogRecord("x", logging.INFO, __file__, 1, "987654321:ZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZ", None, None)
    RedactFilter([]).filter(rec2)
    assert "ZZZZZZZZZZZZZZZZ" not in rec2.getMessage()


def test_traditional_simplified():
    assert convert("價格與營業時間", "sc") == "价格与营业时间"
    assert convert("價格", "tc") == "價格"
