from minishop.discounts import FixedOff, PercentOff, apply_discounts


def test_percent_then_fixed_regardless_of_order():
    assert apply_discounts(10000, [FixedOff(1000), PercentOff(10)]) == 8000
    assert apply_discounts(10000, [PercentOff(10), FixedOff(1000)]) == 8000


def test_never_negative():
    assert apply_discounts(500, [FixedOff(1000)]) == 0


def test_percent_rounds_half_up():
    assert apply_discounts(999, [PercentOff(50)]) == 499  # 499.5 off rounds to 500
