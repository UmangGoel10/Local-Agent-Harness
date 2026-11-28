from datetime import date, timedelta


def date_range(start: date, end: date) -> list[date]:
    """All dates from start to end, both included."""
    if end < start:
        return []
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def business_days_between(start: date, end: date) -> int:
    """Weekdays from start to end, both included."""
    return sum(1 for d in date_range(start, end) if d.weekday() < 5)
