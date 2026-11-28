from .money import round_cents

TAX_RATES = {
    "US-CA": 0.0725,
    "US-NY": 0.04,
    "US-OR": 0.0,
    "DE": 0.19,
}


def tax_rate(region: str) -> float:
    try:
        return TAX_RATES[region]
    except KeyError:
        raise ValueError(f"unknown tax region {region!r}") from None


def tax_for(cents: int, region: str) -> int:
    """Tax owed on an amount, rounded half up to the cent."""
    return round_cents(cents * tax_rate(region))
