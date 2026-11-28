import pytest

from minishop.cart import Cart
from minishop.catalog import Product
from minishop.discounts import FixedOff, PercentOff

MUG = Product("M1", "Coffee Mug", 1999, [])
PEN = Product("P1", "Pen", 250, [])


def test_add_merges_lines():
    c = Cart()
    c.add(MUG)
    c.add(MUG, 2)
    assert len(c.lines) == 1 and c.item_count() == 3


def test_subtotal():
    c = Cart()
    c.add(MUG)
    c.add(PEN, 2)
    assert c.subtotal() == 2499


def test_total_with_california_tax():
    c = Cart()
    c.add(MUG)
    assert c.total("US-CA") == 1999 + 145  # 144.9275 cents of tax rounds to 145


def test_total_with_discounts_and_tax():
    c = Cart()
    c.add(MUG, 5)  # 9995
    c.discounts = [FixedOff(995), PercentOff(10)]
    # 10% off 9995 (999.5 -> 1000) = 8995, minus 995 = 8000, plus NY tax 320
    assert c.total("US-NY") == 8320


def test_rejects_bad_qty():
    with pytest.raises(ValueError):
        Cart().add(MUG, 0)
