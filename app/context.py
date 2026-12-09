"""整個機器人共用的物件：設定、資料庫、AI。"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from .config import Settings
from .db import Database

SEED_PATH = Path(__file__).resolve().parent.parent / "data" / "demo_seed.yaml"


@lru_cache(maxsize=1)
def load_seed(path: str | None = None) -> dict:
    with open(path or SEED_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f)


@dataclass
class AppContext:
    settings: Settings
    db: Database
    ai: object | None = None  # services.ai.AIProvider
    bot_username: str = ""

    @property
    def seed(self) -> dict:
        return load_seed()

    @property
    def shop_name(self) -> str:
        return self.seed["shop"]["name"]
