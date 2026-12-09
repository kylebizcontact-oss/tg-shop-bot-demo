import pytest

from app.config import Settings
from app.context import AppContext, load_seed
from app.db import Database

OWNER = 111
VISITOR_A = 1001
VISITOR_B = 1002


def make_settings(**kw) -> Settings:
    base = dict(
        _env_file=None,
        bot_token="123456789:AAFakeTokenForTestsOnly_abcdefghijklmno",
        owner_chat_id=OWNER,
        demo_channel_id=-1001234567890,
        payment_window_minutes=30,
    )
    base.update(kw)
    return Settings(**base)


@pytest.fixture
def settings():
    return make_settings()


@pytest.fixture
async def db(tmp_path):
    d = Database(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    await d.create_all()
    yield d
    await d.dispose()


@pytest.fixture
async def ctx(settings, db):
    return AppContext(settings=settings, db=db)


@pytest.fixture
def seed():
    return load_seed()


class FakeBot:
    """記錄機器人呼叫的假 Bot（測試用，不連網）。"""

    def __init__(self):
        self.sent: list[tuple[int, str]] = []
        self.banned: list[tuple[int, int]] = []
        self.unbanned: list[tuple[int, int]] = []
        self.invites: list[dict] = []

    async def send_message(self, chat_id, text, reply_markup=None, **kw):
        self.sent.append((chat_id, text))
        return None

    async def send_photo(self, chat_id, photo, caption=None, reply_markup=None, **kw):
        self.sent.append((chat_id, caption or ""))

    async def create_chat_invite_link(self, chat_id, name=None, expire_date=None, member_limit=None, **kw):
        self.invites.append(dict(chat_id=chat_id, name=name, expire_date=expire_date, member_limit=member_limit))

        class _L:
            invite_link = f"https://t.me/+fake{len(self.invites)}"

        return _L()

    async def get_chat_member(self, chat_id, user_id, **kw):
        class _M:
            status = "member"

        return _M()

    async def ban_chat_member(self, chat_id, user_id, **kw):
        self.banned.append((chat_id, user_id))
        return True

    async def unban_chat_member(self, chat_id, user_id, only_if_banned=False, **kw):
        self.unbanned.append((chat_id, user_id))
        return True


@pytest.fixture
def fake_bot():
    return FakeBot()
