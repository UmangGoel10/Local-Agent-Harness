import pytest

from minishop.catalog import Catalog, Product


def make():
    c = Catalog()
    c.add(Product("M1", "Coffee Mug", 1200, ["kitchen", "Gift"]))
    c.add(Product("T1", "Tea Towel", 800, ["kitchen"]))
    c.add(Product("P1", "Poster", 2500, ["art"]))
    return c


def test_search_ignores_case():
    c = make()
    assert [p.sku for p in c.search("mug")] == ["M1"]
    assert [p.sku for p in c.search("COFFEE")] == ["M1"]


def test_search_matches_tags():
    assert [p.sku for p in make().search("gift")] == ["M1"]


def test_by_tag():
    assert {p.sku for p in make().by_tag("kitchen")} == {"M1", "T1"}


def test_duplicate_sku_rejected():
    c = make()
    with pytest.raises(ValueError):
        c.add(Product("M1", "Other", 1, []))
