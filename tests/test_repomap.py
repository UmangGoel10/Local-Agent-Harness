from harness.context import estimate_tokens
from harness.repomap import build_repo_map, extract_symbols, list_files, task_terms


PY = '''
import os

class Cart:
    def add(self, product, qty=1):
        pass
    def total(self, region="US-CA"):
        pass

def apply_discounts(subtotal, discounts):
    return subtotal

_private = 1
'''


def test_python_symbols_have_signatures():
    syms = extract_symbols("cart.py", PY)
    assert "class Cart: add(product, qty), total(region)" in syms
    assert "def apply_discounts(subtotal, discounts)" in syms


def test_js_symbols_by_regex():
    js = "export function formatMoney(cents) {}\nclass Store {}\nexport const slugify = (s) => s\n"
    syms = extract_symbols("a.js", js)
    assert any("formatMoney" in s for s in syms)
    assert any("Store" in s for s in syms)
    assert any("slugify" in s for s in syms)


def test_python_syntax_error_falls_back_to_regex():
    syms = extract_symbols("bad.py", "def ok(a):\n    pass\ndef broken(:\n")
    assert any("ok" in s for s in syms)


def make_repo(tmp_path):
    files = {
        "shop/cart.py": PY,
        "shop/text.py": "def slugify(value):\n    pass\n",
        "shop/dates.py": "def date_range(start, end):\n    pass\n",
        ".venv/lib/x.py": "def junk(): pass\n",
        "shop/__pycache__/c.py": "def junk(): pass\n",
        "README.md": "# hi\n",
    }
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return tmp_path


def test_list_files_skips_virtualenvs_and_caches(tmp_path):
    files = list_files(make_repo(tmp_path))
    assert "shop/cart.py" in files
    assert not any(".venv" in f or "__pycache__" in f for f in files)


def test_task_terms_split_identifiers():
    terms = task_terms("The slugify() helper drops accents in dateRange and is_valid")
    assert {"slugify", "date", "range", "valid", "accents"} <= terms
    assert "the" not in terms


def test_rank_prefers_traceback_locations_then_terms(tmp_path):
    root = make_repo(tmp_path)
    m = build_repo_map(root, "slugify drops accents", locations=[("shop/dates.py", 2)], max_tokens=500)
    assert m.ranked_files[0] == "shop/dates.py"
    assert m.ranked_files[1] == "shop/text.py"
    assert "def slugify(value)" in m.text


def test_map_respects_budget(tmp_path):
    root = tmp_path
    for i in range(200):
        (root / f"mod{i}.py").write_text(f"def function_number_{i}(alpha, beta, gamma):\n    pass\n")
    m = build_repo_map(root, "anything", locations=[], max_tokens=300)
    assert estimate_tokens(m.text) <= 330
    assert "more files" in m.text
