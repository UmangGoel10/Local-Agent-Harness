from datetime import date, datetime

from minishop.orders import Order
from minishop.report import daily_sales, sales_report

ORDERS = [
    Order("o1", "c1", datetime(2026, 3, 2, 10, 0), 1500),
    Order("o2", "c2", datetime(2026, 3, 2, 18, 30), 250),
    Order("o3", "c1", datetime(2026, 3, 4, 9, 0), 100000),
]


def test_daily_sales_includes_empty_days_and_last_day():
    s = daily_sales(ORDERS, date(2026, 3, 2), date(2026, 3, 4))
    assert s == {date(2026, 3, 2): 1750, date(2026, 3, 3): 0, date(2026, 3, 4): 100000}


def test_sales_report_layout():
    out = sales_report(ORDERS, date(2026, 3, 2), date(2026, 3, 3)).splitlines()
    assert out[0].split() == ["Date", "Revenue"]
    assert out[1].split() == ["2026-03-02", "$17.50"]
    assert len({len(line) for line in out}) == 1
