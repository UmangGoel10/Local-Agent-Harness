from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime


@dataclass
class Order:
    id: str
    customer: str
    created: datetime
    total_cents: int


class OrderBook:
    def __init__(self):
        self._orders: list[Order] = []

    def add(self, order: Order) -> None:
        self._orders.append(order)

    def for_customer(self, customer: str) -> list[Order]:
        return [o for o in self._orders if o.customer == customer]

    def revenue_by_day(self) -> dict:
        totals = defaultdict(int)
        for o in self._orders:
            totals[o.created.date()] += o.total_cents
        return dict(totals)

    def __iter__(self):
        return iter(self._orders)
