from datetime import date, datetime

from minishop.orders import Order, OrderBook


def book():
    b = OrderBook()
    b.add(Order("o1", "alice", datetime(2026, 3, 2, 9, 15), 1000))
    b.add(Order("o2", "bob", datetime(2026, 3, 2, 17, 40), 500))
    b.add(Order("o3", "alice", datetime(2026, 3, 3, 12, 0), 250))
    return b


def test_for_customer():
    assert [o.id for o in book().for_customer("alice")] == ["o1", "o3"]


def test_revenue_by_day_groups_by_calendar_day():
    assert book().revenue_by_day() == {date(2026, 3, 2): 1500, date(2026, 3, 3): 250}
