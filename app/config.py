"""讀取 .env 設定。所有金鑰只從環境變數來，不寫死在程式碼。"""
from __future__ import annotations

from datetime import time
from functools import lru_cache
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    bot_token: str = ""
    owner_chat_id: int | None = None
    database_url: str = "sqlite+aiosqlite:///./data/bot.db"
    tz: str = Field("Asia/Taipei", alias="TZ")

    # 付款（展示版只有模擬付款）
    payment_window_minutes: int = 30

    # 頻道 / 群組
    demo_channel_id: int | None = None
    demo_group_id: int | None = None
    demo_group_invite_url: str = ""
    support_group_id: int | None = None

    # AI
    ai_provider: str = ""
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    ai_model: str = ""
    ai_daily_limit_per_user: int = 20

    # 其他
    sandbox_reset_hours: int = 24
    daily_report_time: str = "09:00"
    membership_minutes: int = 10
    membership_remind_before_minutes: int = 2

    @field_validator(
        "owner_chat_id", "demo_channel_id", "demo_group_id", "support_group_id", mode="before"
    )
    @classmethod
    def _empty_to_none(cls, v):
        if v is None or (isinstance(v, str) and v.strip() == ""):
            return None
        return v

    # ---- 衍生值 ----
    @property
    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.tz)

    @property
    def report_time(self) -> time:
        hh, mm = self.daily_report_time.split(":")
        return time(int(hh), int(mm))

    @property
    def ai_key(self) -> str:
        p = self.ai_provider.lower()
        if p == "anthropic":
            return self.anthropic_api_key
        if p == "openai":
            return self.openai_api_key
        return self.anthropic_api_key or self.openai_api_key

    @property
    def ai_provider_resolved(self) -> str:
        p = self.ai_provider.lower()
        if p in {"anthropic", "openai"}:
            return p
        if self.anthropic_api_key:
            return "anthropic"
        if self.openai_api_key:
            return "openai"
        return ""

    @property
    def ai_ready(self) -> bool:
        return bool(self.ai_provider_resolved and self.ai_key and self.ai_model)

    def secrets(self) -> list[str]:
        """需要從 log 中遮蔽的值。"""
        return [
            s
            for s in (self.bot_token, self.anthropic_api_key, self.openai_api_key)
            if s and len(s) >= 8
        ]


@lru_cache
def get_settings() -> Settings:
    return Settings()


def mask(value: str | None) -> str:
    """只顯示末 4 碼。"""
    if not value:
        return "（未設定）"
    return "••••" + value[-4:]
