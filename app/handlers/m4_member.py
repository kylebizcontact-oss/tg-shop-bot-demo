"""M4 付費會員群：付款 → 一次性限時邀請連結 → 到期前提醒 → 到期自動移出（之後可再付款重新加入）。"""
from __future__ import annotations

from datetime import timedelta

from aiogram import Bot, F, Router
from aiogram.filters import IS_MEMBER, IS_NOT_MEMBER, ChatMemberUpdatedFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, ChatMemberUpdated
from sqlalchemy import select

from ..context import AppContext
from ..db import Membership, User, utcnow
from ..flows import kick_member, send_payment_screen
from ..registry import home
from ..services import payments as pay
from ..services.money import price, to_units
from ..services.shop import to_local
from ..ui import back_main, btn, e, kb, notify_customer_view, show, view_badge, view_toggle

router = Router(name="m4")

M_STATUS = {"awaiting": "⏳ 等待付款", "active": "✅ 有效", "expired": "⌛ 已到期", "removed": "🚪 已移出",
            "merged": "↪️ 已併入續費"}


def plan(ctx: AppContext) -> dict:
    return ctx.seed["membership"]


@router.callback_query(F.data == "m4")
async def cb_home(cb: CallbackQuery, state: FSMContext, ctx: AppContext, user: User):
    await state.clear()
    await render_home(cb, ctx, user)
    await cb.answer()


@home("m4")
async def render_home(target, ctx: AppContext, user: User):
    st = ctx.settings
    pl = plan(ctx)
    ready = bool(st.demo_channel_id)
    warn = "" if ready else "\n\n⚠️ <b>尚未設定</b>：老闆還沒建立示範用的會員頻道，目前只能看說明。"
    if user.view == "owner":
        text = (f"👑 <b>付費會員群｜{view_badge(user.view)}</b>\n\n"
                "收款、發連結、到期提醒、到期踢人全部自動，你只要看名單。\n"
                "每條邀請連結只能用 1 次、有時限，被轉傳出去也沒用。" + warn)
        markup = kb([btn("📇 會員列表", "m4:list")], view_toggle("m4", user.view), back_main())
    else:
        text = (f"👑 <b>付費會員群｜{view_badge(user.view)}</b>\n\n"
                f"方案：<b>{e(pl['plan_name'])}</b>\n價格：{price(to_units(pl['price']))}\n福利：{e(pl['perks'])}\n\n"
                "流程：付款 → 機器人自動發<b>專屬邀請連結</b>（只能用 1 次）→ "
                f"到期前 {st.membership_remind_before_minutes} 分鐘提醒續費 → 到期自動移出頻道。" + warn)
        rows = []
        if ready:
            rows.append([btn("💳 加入會員（模擬付款）", "m4:join:mock")])
        rows.append([btn("📇 我的會員狀態", "m4:me")])
        markup = kb(*rows, view_toggle("m4", user.view), back_main())
    await show(target, text, markup)


@router.callback_query(F.data.startswith("m4:join:"))
async def cb_join(cb: CallbackQuery, ctx: AppContext, user: User):
    if not ctx.settings.demo_channel_id:
        await cb.answer("會員頻道尚未設定", show_alert=True)
        return
    async with ctx.db.session() as s:
        p = await pay.create_payment(s, ctx.settings, user_id=user.id, base_units=to_units(plan(ctx)["price"]),
                                     purpose="member")
        s.add(Membership(user_id=user.id, payment_id=p.id, status="awaiting"))
        await s.commit()
    await cb.answer()
    await send_payment_screen(cb.bot, ctx, user.id, p, f"會員費：{plan(ctx)['plan_name']}")


@router.callback_query(F.data == "m4:me")
async def cb_me(cb: CallbackQuery, ctx: AppContext, user: User):
    async with ctx.db.session() as s:
        m = (await s.execute(
            select(Membership).where(Membership.user_id == user.id, Membership.status.in_(["active", "expired", "removed"]))
            .order_by(Membership.id.desc()).limit(1)
        )).scalar_one_or_none()
    if not m:
        text = "📇 你目前不是會員。"
        markup = kb([btn("💳 加入會員", "m4")], back_main())
    else:
        until = to_local(m.expires_at, ctx.settings.zone).strftime("%H:%M") if m.expires_at else "-"
        joined = "已進入頻道" if m.joined_at else "還沒用邀請連結進頻道"
        text = f"📇 <b>我的會員</b>\n\n狀態：{M_STATUS.get(m.status, m.status)}\n到期：{until}\n{joined}"
        rows = []
        if m.status == "active" and m.invite_link and not m.joined_at:
            rows.append([btn("👉 加入會員頻道", url=m.invite_link)])
        rows.append([btn("💳 續費／再次加入（模擬付款）", "m4:join:mock")])
        markup = kb(*rows, back_main())
    await show(cb, text, markup)
    await cb.answer()


# ---------------------------------------------------------------- 老闆：會員列表
@router.callback_query(F.data == "m4:list")
async def cb_list(cb: CallbackQuery, ctx: AppContext, user: User):
    async with ctx.db.session() as s:
        ms = list((await s.execute(
            select(Membership).where(Membership.user_id == user.id, Membership.status != "awaiting")
            .order_by(Membership.id.desc()).limit(5)
        )).scalars())
    if not ms:
        await show(cb, "📇 還沒有會員。切到客人視角加入一次看看。", kb([btn("👤 切換到客人視角", "v:m4")], back_main()))
        await cb.answer()
        return
    lines, rows = [], []
    name = e(user.full_name or "你")
    for m in ms:
        until = to_local(m.expires_at, ctx.settings.zone).strftime("%m/%d %H:%M") if m.expires_at else "-"
        lines.append(f"{M_STATUS.get(m.status, m.status)}｜{name}｜到期 {until}｜{'已進頻道' if m.joined_at else '未進頻道'}")
        if m.status == "active":
            rows.append([btn("➕ 延長 10 分鐘", f"m4:ext:{m.id}"), btn("🚪 立即移出", f"m4:kick:{m.id}")])
    await show(cb, "📇 <b>會員列表</b>（示範：只會看到你自己）\n\n" + "\n".join(lines), kb(*rows, [btn("⬅️ 回會員群", "m4")]))
    await cb.answer()


@router.callback_query(F.data.startswith("m4:ext:"))
async def cb_extend(cb: CallbackQuery, bot: Bot, ctx: AppContext, user: User):
    async with ctx.db.session() as s:
        m = await s.get(Membership, int(cb.data.split(":")[2]))
        if not m or m.user_id != user.id or m.status != "active":
            await cb.answer("這位會員已經不是有效狀態")
            return
        m.expires_at = max(m.expires_at, utcnow()) + timedelta(minutes=10)
        m.reminded = False
        await s.commit()
        until = to_local(m.expires_at, ctx.settings.zone).strftime("%H:%M")
    await cb.answer(f"已延長到 {until}")
    await notify_customer_view(bot, user.id, f"👑 你的會員已延長到 {until} 🎉")
    await cb_list(cb, ctx, user)


@router.callback_query(F.data.startswith("m4:kick:"))
async def cb_kick(cb: CallbackQuery, bot: Bot, ctx: AppContext, user: User):
    async with ctx.db.session() as s:
        m = await s.get(Membership, int(cb.data.split(":")[2]))
        if not m or m.user_id != user.id or m.status != "active":
            await cb.answer("這位會員已經不是有效狀態")
            return
        await kick_member(bot, ctx, m)
        m.status = "removed"
        await s.commit()
    await cb.answer("已移出頻道")
    await notify_customer_view(bot, user.id, "🚪 你已被移出會員頻道。想再加入可以重新付款。",
                               kb([btn("💳 再次加入", "m4")]))
    await cb_list(cb, ctx, user)


# ---------------------------------------------------------------- 有人用邀請連結進頻道
async def is_member_channel(event: ChatMemberUpdated, ctx: AppContext) -> bool:
    return bool(ctx.settings.demo_channel_id) and event.chat.id == ctx.settings.demo_channel_id


@router.chat_member(is_member_channel, ChatMemberUpdatedFilter(IS_NOT_MEMBER >> IS_MEMBER))
async def on_channel_join(event: ChatMemberUpdated, ctx: AppContext):
    uid = event.new_chat_member.user.id
    async with ctx.db.session() as s:
        m = (await s.execute(
            select(Membership).where(Membership.user_id == uid, Membership.status == "active")
            .order_by(Membership.id.desc()).limit(1)
        )).scalar_one_or_none()
        if m and not m.joined_at:
            m.joined_at = utcnow()
            await s.commit()
