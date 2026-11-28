from string import Template

from .money import format_money
from .text import truncate

TEMPLATES = {
    "order_confirmed": Template("Hi $name, your order $order_id ($total) is confirmed."),
    "shipped": Template("Hi $name, order $order_id has shipped and should arrive in $days days."),
}


def render(kind: str, **values) -> str:
    if kind not in TEMPLATES:
        raise KeyError(f"no template {kind!r}")
    if "total_cents" in values:
        values["total"] = format_money(values.pop("total_cents"))
    return TEMPLATES[kind].substitute(values)


def sms_preview(message: str, limit: int = 60) -> str:
    return truncate(" ".join(message.split()), limit)
