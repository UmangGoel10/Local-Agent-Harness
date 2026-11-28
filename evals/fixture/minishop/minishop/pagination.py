from dataclasses import dataclass


@dataclass
class Page:
    items: list
    number: int
    total_pages: int

    @property
    def has_next(self) -> bool:
        return self.number < self.total_pages


def paginate(items: list, page: int, per_page: int = 10) -> Page:
    """Return 1-based page `page` of items."""
    if per_page <= 0:
        raise ValueError("per_page must be positive")
    total_pages = max(1, (len(items) + per_page - 1) // per_page)
    if page < 1 or page > total_pages:
        raise ValueError(f"page {page} out of range 1..{total_pages}")
    start = (page - 1) * per_page
    return Page(items[start:start + per_page], page, total_pages)
