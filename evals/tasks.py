"""Evaluation tasks for the minishop fixture.

Each task starts from the clean fixture, applies `breaks` (SEARCH/REPLACE edits that
plant a bug or remove a feature) and `add_files` (new failing tests for a feature),
then asks the harness to complete `description`. A task is solved only if the whole
test suite passes afterwards AND no test file was modified.

`fix_files` is the ground truth for localization accuracy. `solution` (feature tasks)
proves the added tests are satisfiable; tests/test_eval_suite.py checks every task.
"""

TASKS = [
    {
        "id": "01-pagination",
        "difficulty": "easy",
        "description": "When the number of products isn't an exact multiple of the page size, the last page of results is missing.",
        "breaks": [("minishop/pagination.py",
                    "    total_pages = max(1, (len(items) + per_page - 1) // per_page)\n",
                    "    total_pages = max(1, len(items) // per_page)\n")],
        "fix_files": ["minishop/pagination.py"],
    },
    {
        "id": "02-to-cents",
        "difficulty": "easy",
        "description": "Converting the price '19.99' to cents gives 1998 instead of 1999.",
        "breaks": [("minishop/money.py",
                    "    value = Decimal(str(amount))\n    return int((value * 100).quantize(Decimal(\"1\"), rounding=ROUND_HALF_UP))\n",
                    "    return int(float(amount) * 100)\n")],
        "fix_files": ["minishop/money.py"],
    },
    {
        "id": "03-search-case",
        "difficulty": "easy",
        "description": "Searching the catalog for 'mug' does not find the product 'Coffee Mug'. Search should ignore upper/lower case.",
        "breaks": [("minishop/catalog.py",
                    "            if q in p.name.lower() or any(q in t.lower() for t in p.tags)\n",
                    "            if q in p.name or any(q in t for t in p.tags)\n")],
        "fix_files": ["minishop/catalog.py"],
    },
    {
        "id": "04-csv-quotes",
        "difficulty": "medium",
        "description": 'Importing a product whose name contains a double quote, written as "" inside a quoted CSV field (for example "12"" pizza"), produces the wrong name.',
        "breaks": [("minishop/csvio.py",
                    "            if ch == '\"':\n                if i + 1 < len(line) and line[i + 1] == '\"':\n                    buf.append('\"')\n                    i += 1\n                else:\n                    quoted = False\n",
                    "            if ch == '\"':\n                quoted = False\n")],
        "fix_files": ["minishop/csvio.py"],
    },
    {
        "id": "05-discount-order",
        "difficulty": "medium",
        "description": "When a cart has both a percentage discount and a fixed discount, the total depends on the order the discounts were added in. Percentage discounts must always be applied before fixed ones.",
        "breaks": [("minishop/discounts.py",
                    "    for d in discounts:\n        if isinstance(d, PercentOff):\n            total = total - round_cents(total * d.percent / 100)\n    for d in discounts:\n        if isinstance(d, FixedOff):\n            total = total - d.cents\n",
                    "    for d in discounts:\n        if isinstance(d, PercentOff):\n            total = total - round_cents(total * d.percent / 100)\n        elif isinstance(d, FixedOff):\n            total = total - d.cents\n")],
        "fix_files": ["minishop/discounts.py"],
    },
    {
        "id": "06-negative-total",
        "difficulty": "easy",
        "description": "A fixed discount larger than the cart value makes the order total negative. Totals must never go below zero.",
        "breaks": [("minishop/discounts.py", "    return max(total, 0)\n", "    return total\n")],
        "fix_files": ["minishop/discounts.py"],
    },
    {
        "id": "07-reserve-validation",
        "difficulty": "easy",
        "description": "Inventory.reserve() accepts zero or negative quantities, which can make available stock go up. It should raise ValueError for them, like add_stock does.",
        "breaks": [("minishop/inventory.py",
                    "    def reserve(self, sku: str, qty: int) -> None:\n        if qty <= 0:\n            raise ValueError(\"qty must be positive\")\n",
                    "    def reserve(self, sku: str, qty: int) -> None:\n")],
        "fix_files": ["minishop/inventory.py"],
    },
    {
        "id": "08-report-last-day",
        "difficulty": "medium",
        "description": "Sales reports for a date range are missing the last day of the range.",
        "breaks": [("minishop/dates.py",
                    "    return [start + timedelta(days=i) for i in range((end - start).days + 1)]\n",
                    "    return [start + timedelta(days=i) for i in range((end - start).days)]\n")],
        "fix_files": ["minishop/dates.py"],
    },
    {
        "id": "09-slugify-accents",
        "difficulty": "easy",
        "description": "slugify('Café Crème') returns 'caf-cr-me'. Accented letters should become plain letters, giving 'cafe-creme'.",
        "breaks": [("minishop/text.py",
                    "    value = unicodedata.normalize(\"NFKD\", value).encode(\"ascii\", \"ignore\").decode(\"ascii\")\n    value = re.sub(",
                    "    value = re.sub(")],
        "fix_files": ["minishop/text.py"],
    },
    {
        "id": "10-lru-get",
        "difficulty": "medium",
        "description": "The product cache sometimes throws away an entry that was just read, instead of the entry that has gone unused the longest.",
        "breaks": [("minishop/cache.py",
                    "            return default\n        self._data.move_to_end(key)\n",
                    "            return default\n")],
        "fix_files": ["minishop/cache.py"],
    },
    {
        "id": "11-report-total-row",
        "difficulty": "hard",
        "kind": "feature",
        "description": "Add a final 'Total' row to sales_report showing the sum over all days, right-aligned like the other rows. The revenue column must be wide enough for the total too.",
        "breaks": [],
        "add_files": {"tests/test_report_total.py": '''from datetime import date, datetime

from minishop.orders import Order
from minishop.report import sales_report


def test_report_ends_with_total_row():
    orders = [Order("o1", "c1", datetime(2026, 3, 2, 10), 1500),
              Order("o2", "c1", datetime(2026, 3, 3, 9), 250)]
    out = sales_report(orders, date(2026, 3, 2), date(2026, 3, 3)).splitlines()
    assert out[-1].split() == ["Total", "$17.50"]
    assert len(out) == 4


def test_total_row_widens_column_when_needed():
    orders = [Order("o1", "c1", datetime(2026, 3, 2, 10), 99999),
              Order("o2", "c1", datetime(2026, 3, 3, 9), 99999)]
    out = sales_report(orders, date(2026, 3, 2), date(2026, 3, 3)).splitlines()
    assert out[-1].split() == ["Total", "$1,999.98"]
    assert len({len(line) for line in out}) == 1
'''},
        "solution": [("minishop/report.py",
                      "    width = max([len(format_money(c)) for c in rows.values()] + [len(\"Revenue\")])\n",
                      "    total = sum(rows.values())\n    width = max([len(format_money(c)) for c in rows.values()] + [len(\"Revenue\"), len(format_money(total))])\n"),
                     ("minishop/report.py",
                      "    return \"\\n\".join(lines)\n",
                      "    lines.append(f\"{'Total':<10}  {format_money(total):>{width}}\")\n    return \"\\n\".join(lines)\n")],
        "fix_files": ["minishop/report.py"],
    },
    {
        "id": "12-fix-failing-test",
        "difficulty": "medium",
        "description": "Fix the failing test.",
        "breaks": [("minishop/orders.py",
                    "            totals[o.created.date()] += o.total_cents\n",
                    "            totals[o.created] += o.total_cents\n")],
        "fix_files": ["minishop/orders.py"],
    },
    {
        "id": "13-tax-rounding",
        "difficulty": "hard",
        "description": "Cart totals for California customers are sometimes one cent lower than they should be.",
        "breaks": [("minishop/tax.py",
                    "    return round_cents(cents * tax_rate(region))\n",
                    "    return int(cents * tax_rate(region))\n")],
        "fix_files": ["minishop/tax.py"],
    },
    {
        "id": "14-uk-tax-region",
        "difficulty": "medium",
        "kind": "feature",
        "description": "Add the UK tax region with 20% VAT. Region codes should also be accepted in lower case, e.g. 'uk' or 'us-ca'.",
        "breaks": [],
        "add_files": {"tests/test_tax_regions.py": '''from minishop.tax import tax_for, tax_rate


def test_uk_vat():
    assert tax_rate("UK") == 0.20
    assert tax_for(1000, "UK") == 200


def test_region_codes_ignore_case():
    assert tax_rate("us-ca") == 0.0725
    assert tax_for(1000, "uk") == 200
'''},
        "solution": [("minishop/tax.py", "    \"DE\": 0.19,\n", "    \"DE\": 0.19,\n    \"UK\": 0.20,\n"),
                     ("minishop/tax.py", "        return TAX_RATES[region]\n", "        return TAX_RATES[region.upper()]\n")],
        "fix_files": ["minishop/tax.py"],
    },
]
