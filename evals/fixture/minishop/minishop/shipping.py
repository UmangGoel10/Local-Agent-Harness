from dataclasses import dataclass

from .money import round_cents

ZONES = {"domestic": 500, "eu": 1500, "world": 2500}
FREE_SHIPPING_OVER = 5000


@dataclass
class Parcel:
    weight_grams: int
    zone: str = "domestic"


def shipping_cost(parcel: Parcel, order_total_cents: int) -> int:
    """Flat zone price plus 1 cent per 10 g over 1 kg; free for big domestic orders."""
    if parcel.zone not in ZONES:
        raise ValueError(f"unknown zone {parcel.zone!r}")
    if parcel.zone == "domestic" and order_total_cents >= FREE_SHIPPING_OVER:
        return 0
    extra = max(parcel.weight_grams - 1000, 0) / 10
    return ZONES[parcel.zone] + round_cents(extra)


def estimate_days(zone: str) -> range:
    return {"domestic": range(1, 3), "eu": range(3, 7), "world": range(7, 15)}[zone]
