import pytest

from minishop.inventory import Inventory, OutOfStock


def test_reserve_and_release():
    inv = Inventory()
    inv.add_stock("A", 5)
    inv.reserve("A", 3)
    assert inv.available("A") == 2
    inv.release("A", 1)
    assert inv.available("A") == 3


def test_reserve_more_than_available():
    inv = Inventory()
    inv.add_stock("A", 1)
    with pytest.raises(OutOfStock):
        inv.reserve("A", 2)


@pytest.mark.parametrize("qty", [0, -3])
def test_reserve_rejects_non_positive(qty):
    inv = Inventory()
    inv.add_stock("A", 5)
    with pytest.raises(ValueError):
        inv.reserve("A", qty)
    assert inv.available("A") == 5
