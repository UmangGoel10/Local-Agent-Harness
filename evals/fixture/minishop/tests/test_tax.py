import pytest

from minishop.tax import tax_for, tax_rate


def test_known_rates():
    assert tax_rate("US-NY") == 0.04


def test_unknown_region():
    with pytest.raises(ValueError):
        tax_rate("XX")


def test_whole_cent_tax():
    assert tax_for(1000, "DE") == 190
