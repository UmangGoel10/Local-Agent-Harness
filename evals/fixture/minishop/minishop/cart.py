from dataclasses import dataclass

from .catalog import Product
from .discounts import apply_discounts
from .tax import tax_for


@dataclass
class Line:
    product: Product
    qty: int

    @property
    def cents(self) -> int:
        return self.product.price_cents * self.qty


class Cart:
    def __init__(self):
        self.lines: list[Line] = []
        self.discounts: list = []

    def add(self, product: Product, qty: int = 1) -> None:
        if qty <= 0:
            raise ValueError("qty must be positive")
        for line in self.lines:
            if line.product.sku == product.sku:
                line.qty += qty
                return
        self.lines.append(Line(product, qty))

    def remove(self, sku: str) -> None:
        self.lines = [line for line in self.lines if line.product.sku != sku]

    def subtotal(self) -> int:
        return sum(line.cents for line in self.lines)

    def total(self, region: str = "US-OR") -> int:
        discounted = apply_discounts(self.subtotal(), self.discounts)
        return discounted + tax_for(discounted, region)

    def item_count(self) -> int:
        return sum(line.qty for line in self.lines)
