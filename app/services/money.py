"""金額：新台幣，一律用整數（元）儲存與計算，不用浮點數。"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CURRENCY = "NT$"


def to_units(value: str | int | Decimal) -> int:
    """'390' -> 390；'12.5' 四捨五入成 13。允許千分位逗號。"""
    raw = str(value).replace(",", "").replace("NT$", "").replace("元", "").strip()
    try:
        d = Decimal(raw)
    except InvalidOperation as e:
        raise ValueError(f"不是有效金額：{value}") from e
    if d < 0:
        raise ValueError("金額不可為負")
    return int(d.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def fmt(units: int, places: int | None = None) -> str:
    """1280 -> '1,280'。places 參數保留相容，台幣不顯示小數。"""
    return f"{int(units):,}"


def price(units: int) -> str:
    """1280 -> 'NT$1,280'。"""
    return f"{CURRENCY}{fmt(units)}"
