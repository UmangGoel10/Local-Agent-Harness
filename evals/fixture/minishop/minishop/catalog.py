from dataclasses import dataclass, field


@dataclass
class Product:
    sku: str
    name: str
    price_cents: int
    tags: list[str] = field(default_factory=list)


class Catalog:
    def __init__(self):
        self._products: dict[str, Product] = {}

    def add(self, product: Product) -> None:
        if product.sku in self._products:
            raise ValueError(f"duplicate sku {product.sku}")
        self._products[product.sku] = product

    def get(self, sku: str) -> Product:
        return self._products[sku]

    def search(self, query: str) -> list[Product]:
        """Products whose name or tags contain the query, ignoring case."""
        q = query.strip().lower()
        return [
            p for p in self._products.values()
            if q in p.name.lower() or any(q in t.lower() for t in p.tags)
        ]

    def by_tag(self, tag: str) -> list[Product]:
        return [p for p in self._products.values() if tag in p.tags]

    def __len__(self):
        return len(self._products)
