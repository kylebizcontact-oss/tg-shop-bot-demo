from types import SimpleNamespace

from app.context import load_seed
from app.flows import kick_member
from app.handlers.m6_group import FLOOD_COUNT, _group_keyword_reply, has_link, is_flooding
from app.db import Membership

from .conftest import FakeBot


def _msg(text, entities=None):
    return SimpleNamespace(text=text, caption=None, entities=entities or [], caption_entities=[])


def test_link_detection():
    assert has_link(_msg("快來看 https://spam.example"))
    assert has_link(_msg("加我 t.me/spamchannel"))
    assert has_link(_msg("www.spam.com 便宜"))
    assert has_link(_msg("點這裡", [SimpleNamespace(type="text_link")]))
    assert not has_link(_msg("請問禮盒還有貨嗎"))
    assert not has_link(_msg("價格多少"))


def test_flood_detection():
    t0 = 1000.0
    flags = [is_flooding(-1, 42, t0 + i * 0.5) for i in range(FLOOD_COUNT + 1)]
    assert flags[:FLOOD_COUNT] == [False] * FLOOD_COUNT
    assert flags[FLOOD_COUNT] is True
    # 慢慢講話不算洗版
    assert not any(is_flooding(-1, 43, t0 + i * 5) for i in range(10))


def test_group_keyword_reply():
    seed = load_seed()
    assert "價目表" in _group_keyword_reply("請問價格", seed)
    assert "营业" not in (_group_keyword_reply("營業時間？", seed) or "")
    assert "營業時間" in _group_keyword_reply("營業時間？", seed)
    assert "怎麼下單" in _group_keyword_reply("怎麼下單", seed)
    assert _group_keyword_reply("大家好", seed) is None
    # 簡體輸入也能對上
    assert "價目表" in _group_keyword_reply("多少钱", seed)


async def test_kick_skips_channel_admin(ctx):
    class AdminBot(FakeBot):
        async def get_chat_member(self, chat_id, user_id, **kw):
            return SimpleNamespace(status="creator")

    bot = AdminBot()
    assert await kick_member(bot, ctx, Membership(user_id=1)) == "admin"
    assert bot.banned == []
    assert await kick_member(FakeBot(), ctx, Membership(user_id=2)) == "kicked"
