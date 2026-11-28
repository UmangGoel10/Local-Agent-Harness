import re
from dataclasses import dataclass, field

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.I)


@dataclass
class Customer:
    id: str
    name: str
    email: str
    tags: set[str] = field(default_factory=set)


class CustomerDirectory:
    def __init__(self):
        self._by_id: dict[str, Customer] = {}

    def register(self, customer: Customer) -> None:
        if not EMAIL_RE.match(customer.email):
            raise ValueError(f"invalid email {customer.email!r}")
        if any(c.email.lower() == customer.email.lower() for c in self._by_id.values()):
            raise ValueError("email already registered")
        self._by_id[customer.id] = customer

    def find_by_email(self, email: str) -> Customer | None:
        email = email.lower()
        return next((c for c in self._by_id.values() if c.email.lower() == email), None)

    def tagged(self, tag: str) -> list[Customer]:
        return sorted((c for c in self._by_id.values() if tag in c.tags), key=lambda c: c.name)
