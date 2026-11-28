from dataclasses import dataclass

from .money import round_cents


@dataclass
class PercentOff:
    percent: float  # 10 means 10%


@dataclass
class FixedOff:
    cents: int


def apply_discounts(subtotal_cents: int, discounts: list) -> int:
    """Apply percentage discounts first, then fixed ones. Never returns less than zero."""
    total = subtotal_cents
    for d in discounts:
        if isinstance(d, PercentOff):
            total = total - round_cents(total * d.percent / 100)
    for d in discounts:
        if isinstance(d, FixedOff):
            total = total - d.cents
    return max(total, 0)
