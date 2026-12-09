"""付款單的建立、模擬付款完成、逾時取消。只處理資料，不發訊息。

這是展示版：付款一律是「模擬付款」，不串接任何金流，也不會真的扣款。
正式上線時，把 mark_paid 接到金流商（例如綠界、藍新）的付款完成通知即可。
"""
from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import Settings
from ..db import Payment, utcnow

log = logging.getLogger(__name__)

DEMO_CHANNEL = "DEMO"


async def create_payment(session: AsyncSession, settings: Settings, *, user_id: int, base_units: int,
                         purpose: str, mode: str = "mock", order_id: int | None = None) -> Payment:
    now = utcnow()
    p = Payment(
        user_id=user_id, purpose=purpose, order_id=order_id, base_units=base_units, amount_units=base_units,
        address=DEMO_CHANNEL, mode="mock", status="pending", created_at=now,
        expires_at=now + timedelta(minutes=settings.payment_window_minutes),
    )
    session.add(p)
    await session.commit()
    return p


async def latest_pending(session: AsyncSession, user_id: int) -> Payment | None:
    return (await session.execute(
        select(Payment).where(Payment.user_id == user_id, Payment.status == "pending",
                              Payment.expires_at > utcnow()).order_by(Payment.id.desc()).limit(1)
    )).scalar_one_or_none()


async def mark_paid(session: AsyncSession, payment: Payment) -> bool:
    """標記已付款並產生付款編號。已經不是待付款（已付、逾時、取消）就不動，回傳 False。"""
    if payment.status != "pending":
        return False
    payment.status = "paid"
    payment.paid_at = utcnow()
    payment.txid = f"DEMO-{payment.id:06d}"
    await session.commit()
    return True


async def expire_payments(session: AsyncSession, grace_s: int = 120) -> list[Payment]:
    """超過付款時限（再加一點寬限）就標記逾時。"""
    cutoff = utcnow() - timedelta(seconds=grace_s)
    rows = list((await session.execute(
        select(Payment).where(Payment.status == "pending", Payment.expires_at <= cutoff)
    )).scalars())
    for p in rows:
        p.status = "expired"
    if rows:
        await session.commit()
    return rows
