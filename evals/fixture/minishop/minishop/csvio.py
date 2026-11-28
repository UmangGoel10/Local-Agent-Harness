from .catalog import Product
from .money import to_cents


def parse_line(line: str) -> list[str]:
    """Split one CSV line. Handles quoted fields with commas and doubled quotes ("")."""
    fields, buf, quoted, i = [], [], False, 0
    while i < len(line):
        ch = line[i]
        if quoted:
            if ch == '"':
                if i + 1 < len(line) and line[i + 1] == '"':
                    buf.append('"')
                    i += 1
                else:
                    quoted = False
            else:
                buf.append(ch)
        elif ch == '"':
            quoted = True
        elif ch == ",":
            fields.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
        i += 1
    fields.append("".join(buf))
    return fields


def load_products(text: str) -> list[Product]:
    """Rows: sku,name,price,tags (tags separated by '|'). The first line is a header."""
    products = []
    for line in text.strip().splitlines()[1:]:
        if not line.strip():
            continue
        sku, name, price, tags = parse_line(line)
        products.append(Product(sku, name, to_cents(price), [t for t in tags.split("|") if t]))
    return products
