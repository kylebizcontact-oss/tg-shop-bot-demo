"""M2 下單＋訂單管理：商品目錄 → 選數量 → 填資料 → 確認 → 訂單編號；老闆端通知、改狀態、匯出 Excel。"""
from __future__ import annotations

import re

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message
from sqlalchemy import func, select

from ..context import AppContext
from ..db import Order, Product, User, utcnow
from ..registry import home
from ..services.files import make_xlsx
from ..services.money import amount, current, price
from ..services.shop import CARTS, STATUS_LABEL, cart_summary, create_order, list_products, shipping_rule, to_local
from ..states import Checkout
from ..ui import back_main, btn, customer_code, e, kb, notify_customer_view, notify_owner_view, show, view_badge, view_toggle

router = Router(name="m2")

STATUS_ICON = {"pending": "⏳", "paid": "💰", "shipped": "🚚", "done": "✅", "cancelled": "✖️"}


def order_text(o: Order, zone) -> str:
    items = "\n".join(f"• {e(i['name'])} × {i['qty']}　{price(i['price_units'] * i['qty'])}" for i in o.items)
    when = to_local(o.created_at, zone).strftime("%m/%d %H:%M")
    return (
        f"🧾 <b>訂單 {o.order_no}</b>\n"
        f"狀態：{STATUS_ICON.get(o.status, '')} {STATUS_LABEL.get(o.status, o.status)}\n"
        f"時間：{when}\n\n{items}\n\n合計：<b>{price(o.total_units)}</b>\n\n"
        f"收件人：{e(o.contact_name)}\n電話：{e(o.contact_phone)}\n地址：{e(o.address)}"
    )


# ---------------------------------------------------------------- 首頁
@router.callback_query(F.data == "m2")
async def cb_home(cb: CallbackQuery, state: FSMContext, ctx: AppContext, user: User):
    await state.clear()
    await render_home(cb, ctx, user)
    await cb.answer()


@home("m2")
async def render_home(target, ctx: AppContext, user: User):
    if user.view == "owner":
        async with ctx.db.session() as s:
            rows = (await s.execute(
                select(Order.status, func.count()).where(Order.user_id == user.id).group_by(Order.status)
            )).all()
        counts = {k: v for k, v in rows}
        summary = "\n".join(f"{STATUS_ICON[k]} {STATUS_LABEL[k]}：{counts.get(k, 0)}" for k in STATUS_LABEL)
        text = (f"🛒 <b>訂單管理｜{view_badge(user.view)}</b>\n\n"
                "新訂單會即時通知你；在 TG 裡就能改狀態，客人會自動收到更新；一鍵匯出 Excel。\n\n" + summary)
        markup = kb([btn("📋 訂單列表", "m2:list"), btn("📤 匯出 Excel", "m2:xlsx")],
                    view_toggle("m2", user.view), back_main())
    else:
        cart = CARTS.get(user.id, {})
        n = sum(cart.values())
        text = (f"🛒 <b>下單｜{view_badge(user.view)}</b>\n\n"
                "客人在 TG 裡直接選商品、填資料、下單，訂單編號自動產生，不用再一則一則對聊天紀錄。")
        markup = kb([btn("📦 商品目錄", "m2:cat"), btn(f"🧺 購物車（{n}）", "m2:cart")],
                    [btn("📄 我的訂單", "m2:mine")], view_toggle("m2", user.view), back_main())
    await show(target, text, markup)


# ---------------------------------------------------------------- 客人：選商品
@router.callback_query(F.data == "m2:cat")
async def cb_catalog(cb: CallbackQuery, state: FSMContext, ctx: AppContext, user: User):
    await state.clear()
    async with ctx.db.session() as s:
        products = await list_products(s, user.id)
    rows = [[btn(f"{p.name}｜{price(p.price_units)}", f"m2:p:{p.id}")] for p in products]
    n = sum(CARTS.get(user.id, {}).values())
    await show(cb, "📦 <b>商品目錄</b>\n點商品選數量：",
               kb(*rows, [btn(f"🧺 購物車（{n}）", "m2:cart")], [btn("⬅️ 回下單", "m2")]))
    await cb.answer()


@router.callback_query(F.data.regexp(r"^m2:p:\d+$"))
async def cb_product(cb: CallbackQuery, ctx: AppContext, user: User):
    pid = int(cb.data.split(":")[2])
    async with ctx.db.session() as s:
        p = await s.get(Product, pid)
    if not p or p.user_id != user.id:
        await cb.answer("商品不存在")
        return
    await show(cb, f"📦 <b>{e(p.name)}</b>\n{e(p.description)}\n\n價格：<b>{price(p.price_units)}</b>\n\n要幾個？",
               kb([btn("1", f"m2:add:{pid}:1"), btn("2", f"m2:add:{pid}:2"), btn("3", f"m2:add:{pid}:3"),
                   btn("5", f"m2:add:{pid}:5")], [btn("⬅️ 回目錄", "m2:cat")]))
    await cb.answer()


@router.callback_query(F.data.startswith("m2:add:"))
async def cb_add(cb: CallbackQuery, user: User):
    _, _, pid, qty = cb.data.split(":")
    cart = CARTS.setdefault(user.id, {})
    cart[pid] = min(cart.get(pid, 0) + int(qty), 99)
    await cb.answer(f"✅ 已加入 {qty} 個")
    await show(cb, f"✅ 已加入購物車（共 {sum(cart.values())} 件）",
               kb([btn("➕ 繼續選購", "m2:cat"), btn("🧺 去結帳", "m2:cart")], [btn("⬅️ 回下單", "m2")]))


@router.callback_query(F.data == "m2:cart")
async def cb_cart(cb: CallbackQuery, ctx: AppContext, user: User):
    cart = CARTS.get(user.id, {})
    async with ctx.db.session() as s:
        products = {p.id: p for p in await list_products(s, user.id)}
    lines, subtotal, ship = cart_summary(cart, products)
    if not lines:
        await show(cb, "🧺 購物車是空的。", kb([btn("📦 去逛逛", "m2:cat")], [btn("⬅️ 回下單", "m2")]))
        await cb.answer()
        return
    body = "\n".join(f"• {e(p.name)} × {q}　{price(p.price_units * q)}" for p, q in lines)
    ship_line = "運費：免運 🎉" if ship == 0 else f"運費：{price(ship)}（滿 {price(shipping_rule()[0])} 免運）"
    await show(cb, f"🧺 <b>購物車</b>\n\n{body}\n\n小計：{price(subtotal)}\n{ship_line}\n"
                   f"合計：<b>{price(subtotal + ship)}</b>",
               kb([btn("✅ 結帳", "m2:checkout")], [btn("➕ 繼續選購", "m2:cat"), btn("🗑 清空", "m2:clear")],
                  [btn("⬅️ 回下單", "m2")]))
    await cb.answer()


@router.callback_query(F.data == "m2:clear")
async def cb_clear(cb: CallbackQuery, ctx: AppContext, user: User):
    CARTS.pop(user.id, None)
    await cb.answer("已清空")
    await render_home(cb, ctx, user)


# ---------------------------------------------------------------- 客人：填資料（FSM 表單）
@router.callback_query(F.data == "m2:checkout")
async def cb_checkout(cb: CallbackQuery, state: FSMContext, user: User):
    if not CARTS.get(user.id):
        await cb.answer("購物車是空的")
        return
    await state.set_state(Checkout.name)
    await show(cb, "📝 <b>填寫收件資料</b>（1/3）\n\n收件人姓名：", kb([btn("取消", "m2:cart")]))
    await cb.answer()


@router.message(Checkout.name, F.text)
async def co_name(message: Message, state: FSMContext):
    await state.update_data(name=message.text.strip()[:30])
    await state.set_state(Checkout.phone)
    await message.answer("📝（2/3）手機號碼：\n<i>示範用，可以亂填，例如 0912345678</i>", reply_markup=kb([btn("取消", "m2:cart")]))


@router.message(Checkout.phone, F.text)
async def co_phone(message: Message, state: FSMContext):
    phone = re.sub(r"[^\d+]", "", message.text)
    if not 8 <= len(phone) <= 15:
        await message.answer("手機號碼格式不對，請再輸入一次（8–15 位數字）：")
        return
    await state.update_data(phone=phone)
    await state.set_state(Checkout.address)
    await message.answer("📝（3/3）收件地址：\n<i>示範用，可以亂填</i>", reply_markup=kb([btn("取消", "m2:cart")]))


@router.message(Checkout.address, F.text)
async def co_address(message: Message, state: FSMContext, ctx: AppContext, user: User):
    await state.update_data(address=message.text.strip()[:120])
    await state.set_state(Checkout.confirm)
    data = await state.get_data()
    async with ctx.db.session() as s:
        products = {p.id: p for p in await list_products(s, user.id)}
    lines, subtotal, ship = cart_summary(CARTS.get(user.id, {}), products)
    body = "\n".join(f"• {e(p.name)} × {q}" for p, q in lines)
    await message.answer(
        f"🔎 <b>確認訂單</b>\n\n{body}\n合計：<b>{price(subtotal + ship)}</b>（含運費 {price(ship)}）\n\n"
        f"收件人：{e(data['name'])}\n電話：{e(data['phone'])}\n地址：{e(data['address'])}",
        reply_markup=kb([btn("✅ 確認下單", "m2:confirm")], [btn("✏️ 重填", "m2:checkout"), btn("取消", "m2:cart")]),
    )


@router.callback_query(Checkout.confirm, F.data == "m2:confirm")
async def cb_confirm(cb: CallbackQuery, state: FSMContext, bot: Bot, ctx: AppContext, user: User):
    data = await state.get_data()
    await state.clear()
    cart = CARTS.get(user.id, {})
    try:
        async with ctx.db.session() as s:
            order = await create_order(s, user.id, cart, data, ctx.settings.zone)
    except ValueError:
        await cb.answer("購物車是空的")
        return
    CARTS.pop(user.id, None)
    await cb.answer("🎉 下單成功")
    await show(cb, f"🎉 <b>訂單成立！</b>\n\n{order_text(order, ctx.settings.zone)}\n\n下一步：付款，付款完成後訂單會自動改成「已付款」。",
               kb([btn("💳 去付款", f"pay:order:{order.id}")], [btn("📄 我的訂單", "m2:mine")], back_main()))
    items = "、".join(f"{i['name']}×{i['qty']}" for i in order.items if i["name"] != "運費")
    await notify_owner_view(
        bot, user.id,
        f"🛒 <b>新訂單</b> <code>{order.order_no}</code>\n客人：{e(order.contact_name)}（{customer_code(user.id)}）\n"
        f"商品：{e(items)}\n金額：{price(order.total_units)}\n狀態：⏳ 待付款",
        kb([btn("🧑‍💼 去後台處理這張訂單", f"m2:o:{order.id}")]),
    )


@router.callback_query(F.data == "m2:mine")
async def cb_mine(cb: CallbackQuery, ctx: AppContext, user: User):
    async with ctx.db.session() as s:
        orders = list((await s.execute(
            select(Order).where(Order.user_id == user.id).order_by(Order.id.desc()).limit(5)
        )).scalars())
    if not orders:
        await show(cb, "📄 你還沒有訂單。", kb([btn("📦 去下單", "m2:cat")], back_main()))
        await cb.answer()
        return
    lines = [f"{STATUS_ICON[o.status]} <code>{o.order_no}</code>　{price(o.total_units)}　{STATUS_LABEL[o.status]}"
             for o in orders]
    rows = [[btn(f"💰 付款 {o.order_no[-4:]}", f"pay:order:{o.id}")] for o in orders if o.status == "pending"][:3]
    await show(cb, "📄 <b>我的訂單</b>（最近 5 筆）\n\n" + "\n".join(lines), kb(*rows, [btn("⬅️ 回下單", "m2")]))
    await cb.answer()


# ---------------------------------------------------------------- 老闆：訂單列表、改狀態、匯出
@router.callback_query(F.data == "m2:list")
async def cb_list(cb: CallbackQuery, ctx: AppContext, user: User):
    async with ctx.db.session() as s:
        orders = list((await s.execute(
            select(Order).where(Order.user_id == user.id).order_by(Order.id.desc()).limit(10)
        )).scalars())
    if not orders:
        await show(cb, "📋 還沒有訂單。\n切到客人視角下一張試試，你會馬上收到新訂單通知。",
                   kb([btn("👤 切換到客人視角", "v:m2")], back_main()))
        await cb.answer()
        return
    rows = [[btn(f"{STATUS_ICON[o.status]} {o.order_no}｜{price(o.total_units)}｜{e(o.contact_name)}", f"m2:o:{o.id}")]
            for o in orders]
    await show(cb, "📋 <b>訂單列表</b>（最近 10 筆）\n點一張訂單查看、改狀態：", kb(*rows, [btn("⬅️ 回訂單管理", "m2")]))
    await cb.answer()


def _status_kb(o: Order):
    choices = [k for k in STATUS_LABEL if k != o.status]
    rows = [[btn(f"{STATUS_ICON[k]} 改成「{STATUS_LABEL[k]}」", f"m2:s:{o.id}:{k}")] for k in choices]
    return kb(*rows, [btn("⬅️ 回訂單列表", "m2:list")])


@router.callback_query(F.data.regexp(r"^m2:o:\d+$"))
async def cb_order(cb: CallbackQuery, ctx: AppContext, user: User):
    oid = int(cb.data.split(":")[2])
    async with ctx.db.session() as s:
        o = await s.get(Order, oid)
        if o and o.user_id == user.id and user.view != "owner":
            u = await s.get(User, user.id)
            u.view = "owner"
            await s.commit()
    if not o or o.user_id != user.id:
        await cb.answer("找不到這張訂單")
        return
    await show(cb, f"🧑‍💼 老闆視角\n\n{order_text(o, ctx.settings.zone)}", _status_kb(o))
    await cb.answer()


@router.callback_query(F.data.startswith("m2:s:"))
async def cb_set_status(cb: CallbackQuery, bot: Bot, ctx: AppContext, user: User):
    _, _, oid, status = cb.data.split(":")
    if status not in STATUS_LABEL:
        await cb.answer()
        return
    async with ctx.db.session() as s:
        o = await s.get(Order, int(oid))
        if not o or o.user_id != user.id:
            await cb.answer("找不到這張訂單")
            return
        o.status = status
        o.updated_at = utcnow()
        await s.commit()
    await cb.answer(f"已改成「{STATUS_LABEL[status]}」")
    await show(cb, f"🧑‍💼 老闆視角\n\n{order_text(o, ctx.settings.zone)}", _status_kb(o))
    extra = {"shipped": "\n包裹已經寄出，1–2 天內送達 🚚", "done": "\n謝謝你的購買，期待再次光臨 ☕",
             "cancelled": "\n如有疑問請聯絡客服。", "paid": "", "pending": ""}[status]
    await notify_customer_view(
        bot, user.id,
        f"你的訂單 <code>{o.order_no}</code> 狀態更新：{STATUS_ICON[status]} <b>{STATUS_LABEL[status]}</b>{extra}",
    )


@router.callback_query(F.data == "m2:xlsx")
async def cb_xlsx(cb: CallbackQuery, bot: Bot, ctx: AppContext, user: User):
    async with ctx.db.session() as s:
        orders = list((await s.execute(select(Order).where(Order.user_id == user.id).order_by(Order.id))).scalars())
    rows = [[o.order_no, to_local(o.created_at, ctx.settings.zone).strftime("%Y-%m-%d %H:%M"),
             STATUS_LABEL[o.status], "、".join(f"{i['name']}×{i['qty']}" for i in o.items),
             float(amount(o.total_units)), o.contact_name, o.contact_phone, o.address] for o in orders]
    data = make_xlsx(["訂單編號", "時間", "狀態", "商品", f"金額({current().code})", "收件人", "電話", "地址"], rows, "訂單")
    await cb.answer("📤 匯出中…")
    await bot.send_document(user.id, BufferedInputFile(data, "orders.xlsx"),
                            caption=f"📤 訂單匯出：共 {len(rows)} 筆（示範資料）")
