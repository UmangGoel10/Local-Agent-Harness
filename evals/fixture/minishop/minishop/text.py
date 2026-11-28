import re
import unicodedata


def slugify(value: str) -> str:
    """'Café Crème!' -> 'cafe-creme'"""
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    value = re.sub(r"[^a-zA-Z0-9]+", "-", value).strip("-")
    return value.lower()


def truncate(text: str, width: int, suffix: str = "…") -> str:
    """Cut text to at most `width` characters, including the suffix."""
    if len(text) <= width:
        return text
    return text[: max(width - len(suffix), 0)].rstrip() + suffix
