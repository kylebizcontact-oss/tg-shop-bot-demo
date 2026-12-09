"""金額與幣種。

幣種可依店家需求設定（data/demo_seed.yaml 的 currency）：新台幣、美元、港幣、日圓…都可以。
金額一律用整數（幣種的最小單位）儲存與計算，不用浮點數：
  新台幣 decimals=0 → 1 單位 = 1 元
  美元   decimals=2 → 1 單位 = 1 cent
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation


@dataclass(frozen=True)
class Currency:
    code: str = "TWD"
    symbol: str = "NT$"
    decimals: int = 0

    @property
    def unit(self) -> int:
        return 10 ** self.decimals


_current = Currency()


def configure(cfg: dict | None) -> Currency:
    """依店家設定切換幣種。cfg 例：{"code": "USD", "symbol": "US$", "decimals": 2}"""
    global _current
    cfg = cfg or {}
    decimals = int(cfg.get("decimals", 0))
    if not 0 <= decimals <= 6:
        raise ValueError("decimals 只能是 0～6")
    _current = Currency(
        code=str(cfg.get("code", "TWD")).upper(),
        symbol=str(cfg.get("symbol", cfg.get("code", "NT$"))),
        decimals=decimals,
    )
    return _current


def current() -> Currency:
    return _current


def _clean(value: str | int | Decimal) -> str:
    raw = str(value).strip()
    for token in (_current.symbol, _current.code, _current.code.lower(), ",", "元"):
        if token:
            raw = raw.replace(token, "")
    return raw.strip()


def to_units(value: str | int | Decimal) -> int:
    """'380' → 380（TWD）；'12.5' → 1250（USD，2 位小數）。超過的小數位四捨五入。"""
    try:
        d = Decimal(_clean(value))
    except InvalidOperation as e:
        raise ValueError(f"不是有效金額：{value}") from e
    if d < 0:
        raise ValueError("金額不可為負")
    return int((d * _current.unit).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def parse_price(text: str, max_units: int | None = None) -> int:
    """老闆輸入的新價格：必須大於 0、小數位不能超過幣種允許的位數。不合格就丟 ValueError。"""
    try:
        d = Decimal(_clean(text))
    except InvalidOperation as e:
        raise ValueError("不是有效金額") from e
    if d <= 0 or -d.as_tuple().exponent > _current.decimals:
        raise ValueError("金額格式不對")
    units = to_units(d)
    if max_units is not None and units > max_units:
        raise ValueError("金額太大")
    return units


def fmt(units: int, places: int | None = None) -> str:
    """依幣種顯示：TWD 1280 → '1,280'；USD 1250 → '12.50'。"""
    d = Decimal(int(units)) / _current.unit
    return f"{d:,.{_current.decimals}f}"


def price(units: int) -> str:
    """加上幣別符號：'NT$1,280'、'US$12.50'。"""
    return f"{_current.symbol}{fmt(units)}"


def example_input() -> str:
    """改價格時給老闆看的輸入範例。"""
    return "420" if _current.decimals == 0 else "12." + "5".ljust(_current.decimals, "0")


def amount(units: int) -> Decimal:
    """最小單位 → 實際金額數字（給 Excel 匯出用）。1250 → Decimal('12.50')（USD）。"""
    return Decimal(int(units)) / _current.unit
