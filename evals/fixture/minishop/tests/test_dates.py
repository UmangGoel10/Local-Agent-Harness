from datetime import date

from minishop.dates import business_days_between, date_range


def test_range_includes_both_ends():
    r = date_range(date(2026, 3, 1), date(2026, 3, 3))
    assert r == [date(2026, 3, 1), date(2026, 3, 2), date(2026, 3, 3)]


def test_empty_when_reversed():
    assert date_range(date(2026, 3, 3), date(2026, 3, 1)) == []


def test_business_days():
    assert business_days_between(date(2026, 3, 2), date(2026, 3, 8)) == 5  # Mon..Sun
