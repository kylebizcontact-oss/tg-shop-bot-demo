import pytest

from app.services.money import fmt, price, to_units


def test_to_units_and_fmt():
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
