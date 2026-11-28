from datetime import date

from .dates import date_range
from .money import format_money


def daily_sales(orders, start: date, end: date) -> dict[date, int]:
    """Revenue in cents per day, including days with no sales."""
    totals = {d: 0 for d in date_range(start, end)}
    for o in orders:
        day = o.created.date()
        if day in totals:
            totals[day] += o.total_cents
    return totals


def sales_report(orders, start: date, end: date) -> str:
    rows = daily_sales(orders, start, end)
    width = max([len(format_money(c)) for c in rows.values()] + [len("Revenue")])
    lines = [f"{'Date':<10}  {'Revenue':>{width}}"]
    for day, cents in rows.items():
        lines.append(f"{day.isoformat():<10}  {format_money(cents):>{width}}")
    return "\n".join(lines)
