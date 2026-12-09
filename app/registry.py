"""各模組首頁的繪製函式（給「切換視角」按鈕用）。"""
from __future__ import annotations

from typing import Awaitable, Callable

HOME_RENDERERS: dict[str, Callable[..., Awaitable[None]]] = {}


def home(module: str):
    def deco(fn):
        HOME_RENDERERS[module] = fn
        return fn

    return deco
