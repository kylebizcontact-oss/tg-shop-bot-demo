"""組合所有 router。順序很重要：指令與流程中的狀態先處理，最後才是 fallback。"""
from aiogram import Router

from . import common, fallback, m1_support, m2_orders, m4_member, m5_relay, m6_group, m7_ai, m8_report, owner, payment


def build_router() -> Router:
    root = Router(name="root")
    root.include_routers(
        common.router,
        owner.router,
        m1_support.router,
        m2_orders.router,
        payment.router,
        m4_member.router,
        m5_relay.router,
        m6_group.router,
        m7_ai.router,
        m8_report.router,
        fallback.router,
    )
    return root
