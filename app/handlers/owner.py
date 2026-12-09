"""/owner：只有擁有者（OWNER_CHAT_ID）能看的後台：訪客數、各功能點擊、名單、匯出名單。"""
from __future__ import annotations

from datetime import datetime

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select

from ..config import mask
from ..context import AppContext
from ..db import Lead
from ..services.reports import owner_stats, render_owner_stats
from ..services.shop import to_local
from ..ui import btn, e, kb, show
from .common import send_leads_xlsx

router = Router(name="owner")


def _is_owner(ctx: AppContext, uid: int) -> bool:
    return bool(ctx.settings.owner_chat_id) and uid == ctx.settings.owner_chat_id


def _owner_kb():
    return kb([btn("📝 最新名單", "own:leads"), btn("📤 匯出名單 Excel", "own:xlsx")],
              [btn("⚙️ 設定狀態", "own:cfg"), btn("🔄 重新整理", "own:home")])


async def _home_text(ctx: AppContext) -> str:
    now = datetime.now(ctx.settings.zone)
    async with ctx.db.session() as s:
        st = await owner_stats(s, ctx.settings.zone, now)
    return render_owner_stats(st, f"擁有者後台｜今天 {now.strftime('%m/%d')}")


@router.message(Command("owner"))
async def cmd_owner(message: Message, ctx: AppContext):
    if not _is_owner(ctx, message.from_user.id):
        return
    await message.answer(await _home_text(ctx), reply_markup=_owner_kb())


@router.callback_query(F.data == "own:home")
async def cb_home(cb: CallbackQuery, ctx: AppContext):
    if not _is_owner(ctx, cb.from_user.id):
        await cb.answer()
        return
    await show(cb, await _home_text(ctx), _owner_kb())
    await cb.answer("已更新")


@router.callback_query(F.data == "own:leads")
async def cb_leads(cb: CallbackQuery, ctx: AppContext):
    if not _is_owner(ctx, cb.from_user.id):
        await cb.answer()
        return
    async with ctx.db.session() as s:
        leads = list((await s.execute(select(Lead).order_by(Lead.id.desc()).limit(10))).scalars())
    if not leads:
        text = "📝 還沒有人按「我要報價」。"
    else:
        lines = []
        for l in leads:
            when = to_local(l.created_at, ctx.settings.zone).strftime("%m/%d %H:%M")
            who = f"@{e(l.username)}" if l.username else f"<a href=\"tg://user?id={l.user_id}\">{e(l.full_name or '對方')}</a>"
            lines.append(f"<b>{when}</b> {who}\n　生意：{e(l.business[:60])}\n　想要：{e(l.wish[:60])}")
        text = "📝 <b>最新名單</b>（最近 10 筆）\n\n" + "\n\n".join(lines)
    await show(cb, text, kb([btn("⬅️ 回後台", "own:home")]))
    await cb.answer()


@router.callback_query(F.data == "own:xlsx")
async def cb_xlsx(cb: CallbackQuery, ctx: AppContext):
    if not _is_owner(ctx, cb.from_user.id):
        await cb.answer()
        return
    await cb.answer("📤 匯出中…")
    await send_leads_xlsx(cb.bot, ctx, cb.from_user.id)


@router.callback_query(F.data == "own:cfg")
async def cb_cfg(cb: CallbackQuery, ctx: AppContext):
    if not _is_owner(ctx, cb.from_user.id):
        await cb.answer()
        return
    st = ctx.settings
    ok = lambda v: "✅" if v else "⬜"  # noqa: E731
    text = (
        "⚙️ <b>設定狀態</b>（金鑰只顯示末 4 碼）\n\n"
        f"{ok(st.bot_token)} BOT_TOKEN {mask(st.bot_token)}\n"
        f"{ok(st.owner_chat_id)} OWNER_CHAT_ID\n"
        f"{ok(st.demo_channel_id)} M4 會員頻道 DEMO_CHANNEL_ID\n"
        f"{ok(st.demo_group_id)} M6 示範群組 DEMO_GROUP_ID\n"
        f"{ok(st.demo_group_invite_url)} M6 群組邀請連結\n"
        f"{ok(st.support_group_id)} M5 正式客服群組（選填）\n"
        f"{ok(ctx.ai)} M7 AI 客服（{e(st.ai_provider_resolved or '未設定')}）"
    )
    await show(cb, text, kb([btn("⬅️ 回後台", "own:home")]))
    await cb.answer()
