import pytest

from app.services import money
from app.services.money import fmt, parse_price, price, to_units


@pytest.fixture(autouse=True)
def _back_to_twd():
    yield
    money.configure({"code": "TWD", "symbol": "NT$", "decimals": 0})


def test_twd_default():
    money.configure({"code": "TWD", "symbol": "NT$", "decimals": 0})
    assert to_units("380") == 380
    assert to_units("1,280") == 1280
    assert to_units("NT$990") == 990
    assert to_units("12.5") == 13  # 台幣只到元，四捨五入
    assert fmt(1280) == "1,280"
    assert price(1280) == "NT$1,280"
    with pytest.raises(ValueError):
        to_units("abc")
    with pytest.raises(ValueError):
        to_units("-1")


def test_switch_to_usd():
    money.configure({"code": "usd", "symbol": "US$", "decimals": 2})
    assert money.current().code == "USD"
    assert to_units("12.5") == 1250
    assert to_units("US$1,000") == 100_000
    assert fmt(1250) == "12.50"
    assert price(100_000) == "US$1,000.00"


def test_parse_price_follows_currency_decimals():
    money.configure({"code": "TWD", "symbol": "NT$", "decimals": 0})
    assert parse_price("420") == 420
    with pytest.raises(ValueError):
        parse_price("420.5")  # 台幣不收小數
    with pytest.raises(ValueError):
        parse_price("0")
    money.configure({"code": "USD", "symbol": "US$", "decimals": 2})
    assert parse_price("12.99") == 1299
    with pytest.raises(ValueError):
        parse_price("12.999")
    with pytest.raises(ValueError):
        parse_price("999999", max_units=parse_price("1000"))


def test_seed_sets_currency():
    from app.context import load_seed

    seed = load_seed()
    money.configure(seed["currency"])
    assert money.current().code == seed["currency"]["code"]
