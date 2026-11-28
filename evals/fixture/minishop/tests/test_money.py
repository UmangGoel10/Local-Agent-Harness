from decimal import Decimal

from minishop.money import format_money, round_cents, to_cents


def test_to_cents_from_string():
    assert to_cents("19.99") == 1999
    assert to_cents("0.10") == 10


def test_to_cents_from_float_and_decimal():
    assert to_cents(4.35) == 435
    assert to_cents(Decimal("2.005")) == 201


def test_round_cents_half_up():
    assert round_cents(144.5) == 145
    assert round_cents(144.49) == 144


def test_format_money():
    assert format_money(123450) == "$1,234.50"
    assert format_money(-5) == "-$0.05"
    assert format_money(100, "EUR") == "€1.00"
