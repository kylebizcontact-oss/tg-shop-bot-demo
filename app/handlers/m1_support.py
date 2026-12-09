"""M1 自動客服選單：按鈕選單、關鍵字自動回覆、非營業時間自動回覆、轉真人；老闆可在 TG 裡直接改 FAQ 和價格。"""
from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from ..context import AppContext
from ..db import Faq, Product, Shop, User
from ..i18n import to_simplified
from ..registry import home
from ..services.money import fmt, to_units
from ..services.shop import get_shop, is_open, list_faqs, list_products, parse_hhmm
from ..states import M1Edit
from ..ui import back_main, btn, customer_code, e, kb, notify_owner_view, show, view_badge, view_toggle

router = Router(name="m1")


# ---------------------------------------------------------------- 共用文字
def price_list_text(products: list[Product]) -> str:
    lines = [f"• {e(p.name)}：<b>NT${fmt(p.price_units)}</b>" for p in products]
    return "💲 <b>價目表</b>\n\n" + "\n".join(lines)


def products_text(products: list[Product]) -> str:
    lines = [f"📦 <b>{e(p.name)}</b>　NT${fmt(p.price_units)}\n　{e(p.description)}" for p in products]
    return "🛍 <b>商品一覽</b>\n\n" + "\n\n".join(lines)


def hours_text(shop: Shop, open_now: bool) -> str:
    status = "🟢 營業中" if open_now else "🌙 非營業時間"
    extra = "\n（目前開啟「模擬非營業時間」）" if shop.force_closed else ""
    return f"🕘 <b>營業時間</b>\n\n每天 {shop.open_time}–{shop.close_time}\n現在：{status}{extra}"


def now_local(ctx: AppContext) -> datetime:
    return datetime.now(ctx.settings.zone)


# ---------------------------------------------------------------- 首頁
@router.callback_query(F.data == "m1")
async def cb_home(cb: CallbackQuery, state: FSMContext, ctx: AppContext, user: User):
    await state.clear()
    await render_home(cb, ctx, user)
    await cb.answer()


@home("m1")
async def render_home(target, ctx: AppContext, user: User):
    async with ctx.db.session() as s:
        shop = await get_shop(s, user.id)
        open_now = is_open(shop, now_local(ctx))
    status = "🟢 營業中" if open_now else "🌙 非營業時間"
    if user.view == "owner":
        text = (
            f"🤖 <b>自動客服｜{view_badge(user.view)}</b>\n\n"
            "在 TG 裡就能直接改價格、常見問題、營業時間，改完客人那邊<b>馬上生效</b>，不用找工程師。\n\n"
            f"營業時間：{shop.open_time}–{shop.close_time}（現在 {status}）"
        )
        markup = kb(
            [btn("💲 修改價格", "m1:ep"), btn("❓ 修改常見問題", "m1:ef")],
            [btn("➕ 新增常見問題", "m1:nf"), btn("🕘 修改營業時間", "m1:eh")],
            [btn(f"🌙 模擬非營業時間：{'開' if shop.force_closed else '關'}", "m1:closed")],
            view_toggle("m1", user.view),
            back_main(),
        )
    else:
        text = (
            f"🤖 <b>自動客服｜{view_badge(user.view)}</b>\n\n"
            "這是客人一打開機器人會看到的畫面。\n"
            "按按鈕，或<b>直接打字問</b>（例如「多少錢」「運費」「多久到」），都會自動回覆；"
            "半夜也有人回，不會漏掉客人。\n\n"
            f"營業時間：{shop.open_time}–{shop.close_time}（現在 {status}）"
        )
        markup = kb(
            [btn("📦 商品", "m1:products"), btn("💲 價格", "m1:prices")],
            [btn("🕘 營業時間", "m1:hours"), btn("🧾 怎麼下單", "m1:how")],
            [btn("❓ 常見問題", "m1:faq"), btn("🙋 聯絡真人", "m1:human")],
            view_toggle("m1", user.view),
            back_main(),
        )
    await show(target, text, markup)


def _back_m1():
    return kb([btn("⬅️ 回自動客服", "m1")], back_main())


# ---------------------------------------------------------------- 客人視角
@router.callback_query(F.data == "m1:products")
async def cb_products(cb: CallbackQuery, ctx: AppContext, user: User):
    async with ctx.db.session() as s:
        products = await list_products(s, user.id)
    await show(cb, products_text(products), kb([btn("🛒 去下單", "m2:cat")], [btn("⬅️ 回自動客服", "m1")]))
    await cb.answer()


@router.callback_query(F.data == "m1:prices")
async def cb_prices(cb: CallbackQuery, ctx: AppContext, user: User):
    async with ctx.db.session() as s:
        products = await list_products(s, user.id)
    await show(cb, price_list_text(products), _back_m1())
    await cb.answer()


@router.callback_query(F.data == "m1:hours")
async def cb_hours(cb: CallbackQuery, ctx: AppContext, user: User):
    async with ctx.db.session() as s:
        shop = await get_shop(s, user.id)
    await show(cb, hours_text(shop, is_open(shop, now_local(ctx))), _back_m1())
    await cb.answer()


@router.callback_query(F.data == "m1:how")
async def cb_how(cb: CallbackQuery, ctx: AppContext):
    await show(cb, "🧾 <b>怎麼下單</b>\n\n" + e(ctx.seed["shop"]["how_to_order"]),
               kb([btn("🛒 去下單", "m2:cat")], [btn("⬅️ 回自動客服", "m1")]))
    await cb.answer()


@router.callback_query(F.data == "m1:faq")
async def cb_faq(cb: CallbackQuery, ctx: AppContext, user: User):
    async with ctx.db.session() as s:
        faqs = await list_faqs(s, user.id)
    rows = [[btn(f"❓ {f.question}", f"m1:f:{f.id}")] for f in faqs]
    await show(cb, "❓ <b>常見問題</b>\n點一題看答案：", kb(*rows, [btn("⬅️ 回自動客服", "m1")]))
    await cb.answer()


@router.callback_query(F.data.startswith("m1:f:"))
async def cb_faq_one(cb: CallbackQuery, ctx: AppContext, user: User):
    fid = int(cb.data.split(":")[2])
    async with ctx.db.session() as s:
        f = await s.get(Faq, fid)
    if not f or f.user_id != user.id:
        await cb.answer("這題已經不存在了")
        return
    await show(cb, f"❓ <b>{e(f.question)}</b>\n\n{e(f.answer)}",
               kb([btn("⬅️ 回常見問題", "m1:faq")], [btn("⬅️ 回自動客服", "m1")]))
    await cb.answer()


@router.callback_query(F.data == "m1:human")
async def cb_human(cb: CallbackQuery, state: FSMContext, ctx: AppContext, user: User):
    async with ctx.db.session() as s:
        shop = await get_shop(s, user.id)
    open_now = is_open(shop, now_local(ctx))
    await state.set_state(M1Edit.human)
    await state.update_data(open_now=open_now)
    if open_now:
        text = "🙋 <b>轉接真人客服</b>\n\n請直接輸入你的問題，我會馬上轉給客服。"
    else:
        text = (f"🌙 現在是<b>非營業時間</b>（營業 {shop.open_time}–{shop.close_time}）。\n\n"
                f"請直接輸入你的問題，我會幫你留言，客服上班後第一時間回覆你。")
    await show(cb, text, kb([btn("取消", "m1")]))
    await cb.answer()


@router.message(M1Edit.human)
async def human_question(message: Message, state: FSMContext, bot: Bot, ctx: AppContext, user: User):
    data = await state.get_data()
    await state.clear()
    question = message.text or message.caption or "（傳了一則非文字訊息）"
    if data.get("open_now"):
        await message.answer("✅ 已轉給真人客服，一般 10 分鐘內會回覆你。", reply_markup=_back_m1())
        head = "🙋 有客人要找真人客服"
    else:
        await message.answer("✅ 已幫你留言，客服上班後第一時間回覆你。", reply_markup=_back_m1())
        head = "🌙 有客人在非營業時間留言"
    await notify_owner_view(
        bot, user.id,
        f"{head}\n客人：{customer_code(user.id)}\n問題全文：\n「{e(question)}」",
        kb([btn("🎧 用多客服轉接回覆他", "m5")]),
    )


# ---------------------------------------------------------------- 關鍵字自動回覆（給 fallback 呼叫）
_BUILTIN = [
    ("price", ["多少錢", "價格", "價錢", "價目", "幾塊", "多少u", "多少 u"]),
    ("hours", ["營業", "幾點", "開門", "打烊", "營業時間", "上班"]),
    ("how", ["怎麼買", "怎麼下單", "如何下單", "如何購買", "怎麼訂", "購買方式"]),
    ("products", ["商品", "賣什麼", "有什麼", "菜單", "目錄", "產品"]),
    ("human", ["真人", "人工", "找客服", "轉客服"]),
]


def _norm(s: str) -> str:
    return to_simplified(s.lower().strip())


async def keyword_reply(message: Message, ctx: AppContext, user: User) -> bool:
    """有對上關鍵字就自動回覆並回傳 True。"""
    text = _norm(message.text or "")
    if not text:
        return False
    async with ctx.db.session() as s:
        products = await list_products(s, user.id)
        faqs = await list_faqs(s, user.id)
        shop = await get_shop(s, user.id)
    open_now = is_open(shop, now_local(ctx))
    off_note = "" if open_now else f"\n\n🌙 現在是非營業時間（{shop.open_time}–{shop.close_time}），自動回覆照常服務。"

    for f in faqs:
        keys = [k for k in (f.keywords or "").split(",") if k.strip()] + [f.question.rstrip("？?")]
        if any(_norm(k) in text for k in keys):
            await message.answer(f"🤖 <b>{e(f.question)}</b>\n{e(f.answer)}{off_note}", reply_markup=_back_m1())
            return True
    for kind, words in _BUILTIN:
        if any(_norm(w) in text for w in words):
            if kind == "price":
                await message.answer("🤖 " + price_list_text(products) + off_note, reply_markup=_back_m1())
            elif kind == "hours":
                await message.answer("🤖 " + hours_text(shop, open_now), reply_markup=_back_m1())
            elif kind == "how":
                await message.answer("🤖 🧾 <b>怎麼下單</b>\n\n" + e(ctx.seed["shop"]["how_to_order"]) + off_note,
                                     reply_markup=kb([btn("🛒 去下單", "m2:cat")], back_main()))
            elif kind == "products":
                await message.answer("🤖 " + products_text(products) + off_note,
                                     reply_markup=kb([btn("🛒 去下單", "m2:cat")], back_main()))
            elif kind == "human":
                await message.answer("🤖 要找真人客服嗎？按下面按鈕留下你的問題 👇",
                                     reply_markup=kb([btn("🙋 聯絡真人", "m1:human")], back_main()))
            return True
    return False


async def off_hours_reply(message: Message, bot: Bot, ctx: AppContext, user: User) -> bool:
    """非營業時間：沒對上關鍵字的訊息自動留言並通知老闆。"""
    async with ctx.db.session() as s:
        shop = await get_shop(s, user.id)
    if is_open(shop, now_local(ctx)):
        return False
    await message.answer(
        f"🌙 現在是非營業時間（營業 {shop.open_time}–{shop.close_time}）。\n"
        "你的訊息已經幫你留言給客服，上班後第一時間回覆你 🙏",
        reply_markup=_back_m1(),
    )
    await notify_owner_view(
        bot, user.id,
        f"🌙 非營業時間有客人留言\n客人：{customer_code(user.id)}\n內容：「{e(message.text or '')}」",
    )
    return True


# ---------------------------------------------------------------- 老闆視角：改價格
@router.callback_query(F.data == "m1:ep")
async def cb_edit_price(cb: CallbackQuery, state: FSMContext, ctx: AppContext, user: User):
    await state.clear()
    async with ctx.db.session() as s:
        products = await list_products(s, user.id)
    rows = [[btn(f"{p.name}｜NT${fmt(p.price_units)}", f"m1:ep:{p.id}")] for p in products]
    await show(cb, "💲 <b>修改價格</b>\n選一個商品：", kb(*rows, [btn("⬅️ 回後台", "m1")]))
    await cb.answer()


@router.callback_query(F.data.startswith("m1:ep:"))
async def cb_edit_price_one(cb: CallbackQuery, state: FSMContext, ctx: AppContext, user: User):
    pid = int(cb.data.split(":")[2])
    async with ctx.db.session() as s:
        p = await s.get(Product, pid)
    if not p or p.user_id != user.id:
        await cb.answer("找不到這個商品")
        return
    await state.set_state(M1Edit.price)
    await state.update_data(pid=pid)
    await show(cb, f"💲 <b>{e(p.name)}</b>\n目前價格：NT${fmt(p.price_units)}\n\n請輸入新價格（整數，例如 420）：",
               kb([btn("取消", "m1")]))
    await cb.answer()


@router.message(M1Edit.price, F.text)
async def edit_price_value(message: Message, state: FSMContext, ctx: AppContext, user: User):
    raw = message.text.strip().replace("NT$", "").replace("元", "").replace(",", "").strip()
    try:
        d = Decimal(raw)
        if d <= 0 or d > 1000000 or d != d.to_integral_value():
            raise InvalidOperation
    except InvalidOperation:
        await message.answer("請輸入有效的價格，例如 420（整數）：")
        return
    data = await state.get_data()
    await state.clear()
    async with ctx.db.session() as s:
        p = await s.get(Product, data["pid"])
        old = p.price_units
        p.price_units = to_units(raw)
        await s.commit()
        name = p.name
    await message.answer(
        f"✅ 已更新：{e(name)}\n{fmt(old)} → <b>NT${fmt(to_units(raw))}</b>\n\n"
        "客人端已經立刻生效。切到客人視角按「價格」，或直接打「多少錢」看看 👇",
        reply_markup=kb([btn("👤 切換到客人視角看看", "v:m1")], [btn("💲 再改一個", "m1:ep")], back_main()),
    )


# ---------------------------------------------------------------- 老闆視角：改 FAQ
@router.callback_query(F.data == "m1:ef")
async def cb_edit_faq(cb: CallbackQuery, state: FSMContext, ctx: AppContext, user: User):
    await state.clear()
    async with ctx.db.session() as s:
        faqs = await list_faqs(s, user.id)
    rows = [[btn(f"✏️ {f.question}", f"m1:ef:{f.id}")] for f in faqs]
    await show(cb, "❓ <b>修改常見問題</b>\n選一題修改答案：", kb(*rows, [btn("⬅️ 回後台", "m1")]))
    await cb.answer()


@router.callback_query(F.data.startswith("m1:ef:"))
async def cb_edit_faq_one(cb: CallbackQuery, state: FSMContext, ctx: AppContext, user: User):
    fid = int(cb.data.split(":")[2])
    async with ctx.db.session() as s:
        f = await s.get(Faq, fid)
    if not f or f.user_id != user.id:
        await cb.answer("找不到這題")
        return
    await state.set_state(M1Edit.faq_answer)
    await state.update_data(fid=fid)
    await show(cb, f"❓ <b>{e(f.question)}</b>\n目前答案：\n{e(f.answer)}\n\n請輸入新的答案：", kb([btn("取消", "m1")]))
    await cb.answer()


@router.message(M1Edit.faq_answer, F.text)
async def edit_faq_value(message: Message, state: FSMContext, ctx: AppContext):
    data = await state.get_data()
    await state.clear()
    async with ctx.db.session() as s:
        f = await s.get(Faq, data["fid"])
        f.answer = message.text[:800]
        await s.commit()
        q = f.question
    await message.answer(f"✅ 已更新「{e(q)}」的答案，客人端立刻生效。",
                         reply_markup=kb([btn("👤 切換到客人視角看看", "v:m1")], [btn("⬅️ 回後台", "m1")]))


@router.callback_query(F.data == "m1:nf")
async def cb_new_faq(cb: CallbackQuery, state: FSMContext):
    await state.set_state(M1Edit.faq_new_q)
    await show(cb, "➕ <b>新增常見問題</b>\n\n請輸入問題（例如：可以開發票嗎？）：", kb([btn("取消", "m1")]))
    await cb.answer()


@router.message(M1Edit.faq_new_q, F.text)
async def new_faq_q(message: Message, state: FSMContext):
    await state.update_data(q=message.text[:100])
    await state.set_state(M1Edit.faq_new_a)
    await message.answer("請輸入答案：", reply_markup=kb([btn("取消", "m1")]))


@router.message(M1Edit.faq_new_a, F.text)
async def new_faq_a(message: Message, state: FSMContext, ctx: AppContext, user: User):
    data = await state.get_data()
    await state.clear()
    q = data["q"]
    keyword = re.sub(r"[？?！!。，, ]", "", q)[:20]
    async with ctx.db.session() as s:
        s.add(Faq(user_id=user.id, question=q, answer=message.text[:800], keywords=keyword, sort=99))
        await s.commit()
    await message.answer(f"✅ 已新增「{e(q)}」。客人點「常見問題」或打字問到都會自動回覆。",
                         reply_markup=kb([btn("👤 切換到客人視角看看", "v:m1")], [btn("⬅️ 回後台", "m1")]))


# ---------------------------------------------------------------- 老闆視角：營業時間
@router.callback_query(F.data == "m1:eh")
async def cb_edit_hours(cb: CallbackQuery, state: FSMContext, ctx: AppContext, user: User):
    async with ctx.db.session() as s:
        shop = await get_shop(s, user.id)
    await state.set_state(M1Edit.hours)
    await show(cb, f"🕘 目前營業時間：{shop.open_time}–{shop.close_time}\n\n請輸入新的營業時間，格式：<code>10:00-22:00</code>",
               kb([btn("取消", "m1")]))
    await cb.answer()


@router.message(M1Edit.hours, F.text)
async def edit_hours_value(message: Message, state: FSMContext, ctx: AppContext, user: User):
    m = re.match(r"^\s*(\d{1,2}:\d{2})\s*[-–~～到]\s*(\d{1,2}:\d{2})\s*$", message.text)
    try:
        if not m:
            raise ValueError
        o, c = m.group(1), m.group(2)
        parse_hhmm(o), parse_hhmm(c)
    except ValueError:
        await message.answer("格式不對，請輸入像 <code>10:00-22:00</code> 這樣：")
        return
    await state.clear()
    o = f"{int(o.split(':')[0]):02d}:{o.split(':')[1]}"
    c = f"{int(c.split(':')[0]):02d}:{c.split(':')[1]}"
    async with ctx.db.session() as s:
        shop = await get_shop(s, user.id)
        shop.open_time, shop.close_time = o, c
        await s.commit()
    await message.answer(f"✅ 營業時間已改成 {o}–{c}，非營業時間的自動回覆會跟著調整。",
                         reply_markup=kb([btn("⬅️ 回後台", "m1")]))


@router.callback_query(F.data == "m1:closed")
async def cb_toggle_closed(cb: CallbackQuery, ctx: AppContext, user: User):
    async with ctx.db.session() as s:
        shop = await get_shop(s, user.id)
        shop.force_closed = not shop.force_closed
        await s.commit()
        on = shop.force_closed
    await cb.answer("🌙 已開啟：現在當作非營業時間" if on else "🟢 已關閉：恢復正常營業時間", show_alert=False)
    if on:
        await cb.message.answer(
            "🌙 已開啟「模擬非營業時間」。\n切到客人視角，隨便打一句話（例如「請問有現貨嗎」）看看自動留言＋老闆通知。",
            reply_markup=kb([btn("👤 切換到客人視角", "v:m1")]),
        )
    await render_home(cb, ctx, user)
