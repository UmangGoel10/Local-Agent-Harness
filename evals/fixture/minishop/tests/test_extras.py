import pytest

from minishop.api import cart_summary, list_products
from minishop.cart import Cart
from minishop.catalog import Catalog, Product
from minishop.customers import Customer, CustomerDirectory
from minishop.notifications import render, sms_preview
from minishop.shipping import Parcel, shipping_cost


def test_shipping_free_over_threshold_domestic_only():
    assert shipping_cost(Parcel(500), 6000) == 0
    assert shipping_cost(Parcel(500, "eu"), 6000) == 1500
    assert shipping_cost(Parcel(2000), 100) == 600


def test_customer_directory_rejects_duplicates_case_insensitively():
    d = CustomerDirectory()
    d.register(Customer("1", "Ann", "ann@example.com"))
    with pytest.raises(ValueError):
        d.register(Customer("2", "Ann B", "ANN@example.com"))
    assert d.find_by_email("Ann@Example.com").id == "1"


def test_notifications():
    msg = render("order_confirmed", name="Ann", order_id="o1", total_cents=1999)
    assert msg == "Hi Ann, your order o1 ($19.99) is confirmed."
    preview = sms_preview(msg, 20)
    assert len(preview) <= 20 and preview.endswith("…")


def test_api_handlers():
    cat = Catalog()
    for i in range(12):
        cat.add(Product(f"S{i}", f"Item {i:02d}", 100 * i, []))
    page = list_products(cat, page=2, per_page=5)
    assert [x["sku"] for x in page["items"]] == ["S5", "S6", "S7", "S8", "S9"] and page["has_next"]
    cart = Cart()
    cart.add(cat.get("S3"), 2)
    assert cart_summary(cart, "US-OR") == {"items": 2, "subtotal_cents": 600, "total_cents": 600}
