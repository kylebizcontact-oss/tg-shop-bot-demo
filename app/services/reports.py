"""營運報表（M8，每個沙盒自己的）與擁有者統計（/owner）。"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import Event, Lead, Order, User
from .money import price

PAID_STATES = {"paid", "shipped", "done"}

MODULE_LABEL = {
    "m1": "自動客服",
    "m2": "下單管理",
    "pay": "付款",
    "m4": "付費會員",
    "m5": "多客服轉接",
    "m6": "群組管理",
    "m7": "AI 客服",
    "m8": "營運報表",
    "quote": "我要報價",
    "reset": "重置示範",
    "start": "開始",
    "lang": "繁简切換",
}


def local_day_bounds(day_local: datetime, zone: ZoneInfo) -> tuple[datetime, datetime]:
    """某個當地日期 → UTC（不含時區）起訖。"""
    start_local = day_local.astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0)
    end_local = start_local + timedelta(days=1)
    to_utc = lambda d: d.astimezone(timezone.utc).replace(tzinfo=None)  # noqa: E731
    return to_utc(start_local), to_utc(end_local)


@dataclass
class SandboxReport:
    revenue_units: int = 0
    order_count: int = 0
    paid_count: int = 0
    top: list[tuple[str, int]] = field(default_factory=list)
    pending_payment: int = 0
    to_ship: int = 0


async def sandbox_report(session: AsyncSession, user_id: int, zone: ZoneInfo,
                         now_local: datetime | None = None) -> SandboxReport:
    now_local = now_local or datetime.now(zone)
    start, end = local_day_bounds(now_local, zone)
    orders = list((await session.execute(
        select(Order).where(Order.user_id == user_id, Order.created_at >= start, Order.created_at < end)
    )).scalars())
    rep = SandboxReport(order_count=len(orders))
    counter: Counter[str] = Counter()
    for o in orders:
        if o.status in PAID_STATES:
            rep.paid_count += 1
            rep.revenue_units += o.total_units
        if o.status != "cancelled":
            for it in o.items:
                if it["name"] != "運費":
                    counter[it["name"]] += it["qty"]
    rep.top = counter.most_common(3)
    rep.pending_payment = (await session.execute(
        select(func.count()).select_from(Order).where(Order.user_id == user_id, Order.status == "pending")
    )).scalar_one()
    rep.to_ship = (await session.execute(
        select(func.count()).select_from(Order).where(Order.user_id == user_id, Order.status == "paid")
    )).scalar_one()
    return rep


def render_sandbox_report(rep: SandboxReport, date_str: str) -> str:
    top = "\n".join(f"  {i}. {n} × {q}" for i, (n, q) in enumerate(rep.top, 1)) or "  （今天還沒有賣出商品）"
    return (
        f"📊 <b>示範小舖｜{date_str} 營運日報</b>\n\n"
        f"💰 今日營收：<b>{price(rep.revenue_units)}</b>（已付款 {rep.paid_count} 筆）\n"
        f"🧾 今日訂單：{rep.order_count} 筆\n"
        f"🔥 熱門商品：\n{top}\n\n"
        f"📌 待處理\n"
        f"  • 待付款：{rep.pending_payment} 筆\n"
        f"  • 已付款待出貨：{rep.to_ship} 筆"
    )


@dataclass
class OwnerStats:
    visitors: int = 0
    new_visitors: int = 0
    clicks: list[tuple[str, int]] = field(default_factory=list)
    leads: int = 0
    total_users: int = 0
    total_leads: int = 0


async def owner_stats(session: AsyncSession, zone: ZoneInfo, day_local: datetime) -> OwnerStats:
    start, end = local_day_bounds(day_local, zone)
    st = OwnerStats()
    st.visitors = (await session.execute(
        select(func.count(func.distinct(Event.user_id))).where(Event.created_at >= start, Event.created_at < end)
    )).scalar_one()
    st.new_visitors = (await session.execute(
        select(func.count()).select_from(User).where(User.created_at >= start, User.created_at < end)
    )).scalar_one()
    rows = (await session.execute(
        select(Event.module, func.count()).where(Event.created_at >= start, Event.created_at < end)
        .group_by(Event.module).order_by(func.count().desc())
    )).all()
    st.clicks = [(m, c) for m, c in rows]
    st.leads = (await session.execute(
        select(func.count()).select_from(Lead).where(Lead.created_at >= start, Lead.created_at < end)
    )).scalar_one()
    st.total_users = (await session.execute(select(func.count()).select_from(User))).scalar_one()
    st.total_leads = (await session.execute(select(func.count()).select_from(Lead))).scalar_one()
    return st


def render_owner_stats(st: OwnerStats, title: str) -> str:
    clicks = "\n".join(f"  • {MODULE_LABEL.get(m, m)}：{c}" for m, c in st.clicks
                       if m in {f"m{i}" for i in range(1, 9)}) or "  （沒有點擊）"
    return (
        f"🗂 <b>{title}</b>\n\n"
        f"👀 訪客：{st.visitors} 人（新訪客 {st.new_visitors}）\n"
        f"📝 新名單：{st.leads} 筆\n"
        f"🖱 各功能點擊次數：\n{clicks}\n\n"
        f"累計：訪客 {st.total_users} 人｜名單 {st.total_leads} 筆"
    )
