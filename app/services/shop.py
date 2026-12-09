"""沙盒：每位訪客一份獨立的示範小舖資料（商品、FAQ、訂單、付款…）。"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import (
    Announcement,
    Faq,
    Membership,
    Order,
    Payment,
    Product,
    RelayMessage,
    RelayTopic,
    Shop,
    User,
    utcnow,
)
from .money import to_units

STATUS_LABEL = {
    "pending": "待付款",
    "paid": "已付款",
    "shipped": "已出貨",
    "done": "完成",
    "cancelled": "已取消",
}

# 購物車放記憶體就好（示範用，重啟會清空）：user_id -> {product_id(str): qty}
CARTS: dict[int, dict[str, int]] = {}


async def ensure_user(session: AsyncSession, tg_id: int, username: str | None, full_name: str | None,
                      seed: dict) -> tuple[User, bool]:
    user = await session.get(User, tg_id)
    created = False
    if user is None:
        user = User(id=tg_id, username=username, full_name=full_name)
        session.add(user)
        await session.flush()
        await seed_sandbox(session, tg_id, seed)
        created = True
    else:
        user.username = username
        user.full_name = full_name
        user.last_seen = utcnow()
    await session.commit()
    return user, created


async def seed_sandbox(session: AsyncSession, user_id: int, seed: dict) -> None:
    shop = seed["shop"]
    session.add(Shop(user_id=user_id, open_time=shop["open_time"], close_time=shop["close_time"]))
    for i, p in enumerate(seed["products"]):
        session.add(Product(user_id=user_id, sku=p["sku"], name=p["name"], description=p.get("description", ""),
                            price_units=to_units(p["price"]), sort=i))
    for i, f in enumerate(seed["faqs"]):
        session.add(Faq(user_id=user_id, question=f["question"], answer=f["answer"],
                        keywords=f.get("keywords", ""), sort=i))
    await session.flush()


async def reset_sandbox(session: AsyncSession, user_id: int, seed: dict) -> list[Membership]:
    """清空這位訪客的示範資料並重新建立。回傳原本有效的會員（呼叫端要負責把人移出頻道）。

    Event、Lead、AiUsage 不刪：統計與 AI 費用上限都要跨重置保留。
    """
    active = (await session.execute(
        select(Membership).where(Membership.user_id == user_id, Membership.status == "active")
    )).scalars().all()
    for model in (Product, Faq, Shop, Payment, Order, Membership, RelayMessage):
        await session.execute(delete(model).where(model.user_id == user_id))
    await session.execute(delete(RelayTopic).where(RelayTopic.customer_id == user_id))
    await session.execute(delete(Announcement).where(Announcement.created_by == user_id,
                                                     Announcement.sent.is_(False)))
    CARTS.pop(user_id, None)
    user = await session.get(User, user_id)
    if user:
        user.sandbox_started_at = utcnow()
        user.view = "customer"
        user.report_push = False
        user.report_last_pushed = None
    await seed_sandbox(session, user_id, seed)
    await session.commit()
    return list(active)


async def get_shop(session: AsyncSession, user_id: int) -> Shop:
    shop = await session.get(Shop, user_id)
    if shop is None:
        shop = Shop(user_id=user_id)
        session.add(shop)
        await session.flush()
    return shop


async def list_products(session: AsyncSession, user_id: int) -> list[Product]:
    return list((await session.execute(
        select(Product).where(Product.user_id == user_id).order_by(Product.sort, Product.id)
    )).scalars())


async def list_faqs(session: AsyncSession, user_id: int) -> list[Faq]:
    return list((await session.execute(
        select(Faq).where(Faq.user_id == user_id).order_by(Faq.sort, Faq.id)
    )).scalars())


def parse_hhmm(s: str) -> tuple[int, int]:
    hh, mm = s.strip().split(":")
    h, m = int(hh), int(mm)
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError
    return h, m


def is_open(shop: Shop, now_local: datetime) -> bool:
    if shop.force_closed:
        return False
    oh, om = parse_hhmm(shop.open_time)
    ch, cm = parse_hhmm(shop.close_time)
    cur = now_local.hour * 60 + now_local.minute
    start, end = oh * 60 + om, ch * 60 + cm
    if start == end:
        return True
    if start < end:
        return start <= cur < end
    return cur >= start or cur < end  # 跨午夜


def to_local(dt_utc: datetime | None, zone: ZoneInfo) -> datetime | None:
    if dt_utc is None:
        return None
    from datetime import timezone

    return dt_utc.replace(tzinfo=timezone.utc).astimezone(zone)


def shipping_rule() -> tuple[int, int]:
    """(滿多少免運, 未滿收多少運費)，都用店家設定的幣種。"""
    from ..context import load_seed

    rule = load_seed()["shop"].get("shipping_rule") or {}
    return to_units(rule.get("free_over", "0")), to_units(rule.get("fee", "0"))


def shipping_for(subtotal_units: int) -> int:
    free_over, fee = shipping_rule()
    return 0 if subtotal_units >= free_over else fee


async def next_order_no(session: AsyncSession, user_id: int, zone: ZoneInfo) -> str:
    today = to_local(utcnow(), zone).strftime("%Y%m%d")
    prefix = f"DEMO-{today}-"
    count = (await session.execute(
        select(func.count()).select_from(Order).where(Order.user_id == user_id, Order.order_no.like(prefix + "%"))
    )).scalar_one()
    return f"{prefix}{count + 1:04d}"


async def create_order(session: AsyncSession, user_id: int, cart: dict[str, int], contact: dict,
                       zone: ZoneInfo) -> Order:
    products = {p.id: p for p in await list_products(session, user_id)}
    items = []
    subtotal = 0
    for pid_s, qty in cart.items():
        p = products.get(int(pid_s))
        if not p or qty <= 0:
            continue
        items.append({"name": p.name, "qty": qty, "price_units": p.price_units})
        subtotal += p.price_units * qty
    if not items:
        raise ValueError("購物車是空的")
    ship = shipping_for(subtotal)
    if ship:
        items.append({"name": "運費", "qty": 1, "price_units": ship})
    order = Order(
        user_id=user_id,
        order_no=await next_order_no(session, user_id, zone),
        items=items,
        total_units=subtotal + ship,
        contact_name=contact.get("name", ""),
        contact_phone=contact.get("phone", ""),
        address=contact.get("address", ""),
        status="pending",
    )
    session.add(order)
    await session.commit()
    return order


def cart_summary(cart: dict[str, int], products: dict[int, Product]) -> tuple[list[str], int, int]:
    lines, subtotal = [], 0
    for pid_s, qty in cart.items():
        p = products.get(int(pid_s))
        if not p:
            continue
        subtotal += p.price_units * qty
        lines.append((p, qty))
    return lines, subtotal, shipping_for(subtotal) if subtotal else 0


def sandbox_expired(user: User, hours: int, now: datetime | None = None) -> bool:
    now = now or utcnow()
    return user.sandbox_started_at < now - timedelta(hours=hours)
