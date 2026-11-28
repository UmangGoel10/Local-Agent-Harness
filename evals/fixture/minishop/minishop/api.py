"""Thin request handlers that glue the modules together (framework-free for testing)."""

from .cart import Cart
from .catalog import Catalog
from .pagination import paginate


def list_products(catalog: Catalog, page: int = 1, per_page: int = 10, query: str = "") -> dict:
    products = catalog.search(query) if query else list(catalog._products.values())
    p = paginate(sorted(products, key=lambda x: x.name), page, per_page)
    return {
        "items": [{"sku": x.sku, "name": x.name, "price_cents": x.price_cents} for x in p.items],
        "page": p.number,
        "total_pages": p.total_pages,
        "has_next": p.has_next,
    }


def cart_summary(cart: Cart, region: str) -> dict:
    return {
        "items": cart.item_count(),
        "subtotal_cents": cart.subtotal(),
        "total_cents": cart.total(region),
    }
