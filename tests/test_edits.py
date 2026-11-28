import pytest

from harness.edits import EditBlock, apply_blocks, parse_blocks


SIMPLE = """I'll fix the bug.

minishop/pagination.py
```python
<<<<<<< SEARCH
    total_pages = len(items) // per_page
=======
    total_pages = max(1, -(-len(items) // per_page))
>>>>>>> REPLACE
```
"""


def test_parse_single_block_with_path_before_fence():
    blocks = parse_blocks(SIMPLE)
    assert blocks == [
        EditBlock(
            path="minishop/pagination.py",
            search="    total_pages = len(items) // per_page\n",
            replace="    total_pages = max(1, -(-len(items) // per_page))\n",
        )
    ]


def test_parse_path_decorations_are_stripped():
    text = "**`src/a.py`**\n<<<<<<< SEARCH\nx = 1\n=======\nx = 2\n>>>>>>> REPLACE\n"
    assert parse_blocks(text)[0].path == "src/a.py"


def test_parse_reuses_previous_path_when_missing():
    text = (
        "a.py\n<<<<<<< SEARCH\nx = 1\n=======\nx = 2\n>>>>>>> REPLACE\n"
        "<<<<<<< SEARCH\ny = 1\n=======\ny = 2\n>>>>>>> REPLACE\n"
    )
    blocks = parse_blocks(text)
    assert [b.path for b in blocks] == ["a.py", "a.py"]


def test_parse_unterminated_block_raises():
    with pytest.raises(ValueError, match="REPLACE"):
        parse_blocks("a.py\n<<<<<<< SEARCH\nx\n=======\ny\n")


def test_parse_no_blocks_returns_empty():
    assert parse_blocks("I don't know what to change.") == []


def write(tmp_path, rel, content):
    p = tmp_path / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content)
    return p


def test_apply_exact_match(tmp_path):
    write(tmp_path, "a.py", "def f():\n    return 1\n")
    res = apply_blocks(tmp_path, [EditBlock("a.py", "    return 1\n", "    return 2\n")])
    assert res.failed == []
    assert res.new_contents["a.py"] == "def f():\n    return 2\n"
    assert "-    return 1" in res.diff and "+    return 2" in res.diff
    # apply_blocks must not write to disk by itself
    assert (tmp_path / "a.py").read_text() == "def f():\n    return 1\n"


def test_apply_tolerates_trailing_whitespace_differences(tmp_path):
    write(tmp_path, "a.py", "x = 1   \ny = 2\n")
    res = apply_blocks(tmp_path, [EditBlock("a.py", "x = 1\ny = 2\n", "x = 3\ny = 2\n")])
    assert res.failed == []
    assert res.new_contents["a.py"] == "x = 3\ny = 2\n"


def test_apply_fixes_uniform_indentation_offset(tmp_path):
    write(tmp_path, "a.py", "class A:\n    def f(self):\n        return 1\n")
    # model dropped one indent level on both search and replace
    block = EditBlock("a.py", "def f(self):\n    return 1\n", "def f(self):\n    return 2\n")
    res = apply_blocks(tmp_path, [block])
    assert res.failed == []
    assert res.new_contents["a.py"] == "class A:\n    def f(self):\n        return 2\n"


def test_apply_ambiguous_match_fails_with_reason(tmp_path):
    write(tmp_path, "a.py", "x = 1\nx = 1\n")
    res = apply_blocks(tmp_path, [EditBlock("a.py", "x = 1\n", "x = 2\n")])
    assert len(res.failed) == 1
    assert "2 places" in res.failed[0].reason


def test_apply_missing_search_reports_closest_lines(tmp_path):
    write(tmp_path, "a.py", "def total(items):\n    return sum(items)\n")
    res = apply_blocks(tmp_path, [EditBlock("a.py", "def totl(itms):\n", "def t():\n")])
    assert len(res.failed) == 1
    assert "def total(items):" in res.failed[0].reason


def test_apply_creates_new_file_with_empty_search(tmp_path):
    res = apply_blocks(tmp_path, [EditBlock("pkg/new.py", "", "print('hi')\n")])
    assert res.failed == []
    assert res.new_contents["pkg/new.py"] == "print('hi')\n"


def test_apply_empty_search_on_existing_file_fails(tmp_path):
    write(tmp_path, "a.py", "x = 1\n")
    res = apply_blocks(tmp_path, [EditBlock("a.py", "", "y = 2\n")])
    assert len(res.failed) == 1


def test_apply_rejects_path_outside_repo(tmp_path):
    res = apply_blocks(tmp_path, [EditBlock("../evil.py", "", "x")])
    assert len(res.failed) == 1
    assert "outside" in res.failed[0].reason


def test_apply_rejects_protected_paths(tmp_path):
    write(tmp_path, "tests/test_a.py", "assert False\n")
    res = apply_blocks(
        tmp_path,
        [EditBlock("tests/test_a.py", "assert False\n", "assert True\n")],
        protected=["tests/*"],
    )
    assert len(res.failed) == 1
    assert "protected" in res.failed[0].reason


def test_apply_multiple_blocks_same_file_sequentially(tmp_path):
    write(tmp_path, "a.py", "a = 1\nb = 1\n")
    res = apply_blocks(
        tmp_path,
        [EditBlock("a.py", "a = 1\n", "a = 2\n"), EditBlock("a.py", "b = 1\n", "b = 2\n")],
    )
    assert res.failed == []
    assert res.new_contents["a.py"] == "a = 2\nb = 2\n"


def test_resolve_path_strips_copied_placeholder_prefix():
    from harness.edits import resolve_path
    files = ["minishop/cart.py", "minishop/tax.py", "tests/test_cart.py"]
    assert resolve_path("path/to/minishop/cart.py", files) == "minishop/cart.py"
    assert resolve_path("tax.py", files) == "minishop/tax.py"
    assert resolve_path("minishop/cart.py", files) == "minishop/cart.py"
    assert resolve_path("other/thing.py", files) is None


def test_resolve_path_refuses_ambiguous_basename():
    from harness.edits import resolve_path
    assert resolve_path("util.py", ["a/util.py", "b/util.py"]) is None


def test_apply_uses_known_files_to_fix_wrong_paths(tmp_path):
    write(tmp_path, "minishop/cart.py", "x = 1\n")
    res = apply_blocks(tmp_path, [EditBlock("path/to/minishop/cart.py", "x = 1\n", "x = 2\n")],
                       known_files=["minishop/cart.py"])
    assert res.failed == []
    assert res.new_contents == {"minishop/cart.py": "x = 2\n"}


def test_write_contents_invalidates_stale_bytecode(tmp_path):
    """Same-size edits within the same second leave .pyc files that Python treats as fresh."""
    import subprocess, sys
    from harness.edits import write_contents

    write(tmp_path, "m.py", "def f():\n    return 1 - 1\n")
    run = lambda: subprocess.run([sys.executable, "-c", "import m; print(m.f())"], cwd=tmp_path,
                                 capture_output=True, text=True).stdout.strip()
    assert run() == "0"  # creates __pycache__/m.*.pyc
    write_contents(tmp_path, {"m.py": "def f():\n    return 1 + 1\n"})
    assert run() == "2"


def test_apply_partial_success_keeps_good_blocks(tmp_path):
    write(tmp_path, "a.py", "a = 1\n")
    res = apply_blocks(
        tmp_path,
        [EditBlock("a.py", "a = 1\n", "a = 2\n"), EditBlock("a.py", "zzz\n", "q\n")],
    )
    assert res.new_contents["a.py"] == "a = 2\n"
    assert len(res.failed) == 1


def test_parse_accepts_fence_fused_marker():
    """Seen with qwen2.5-coder:7b: '```SEARCH' instead of '<<<<<<< SEARCH'."""
    text = "minishop/catalog.py\n```SEARCH\n    x = 1\n=======\n    x = 2\n>>>>>>> REPLACE\n```\n"
    assert parse_blocks(text) == [EditBlock("minishop/catalog.py", "    x = 1\n", "    x = 2\n")]


def test_parse_whole_files_finds_path_then_fenced_code():
    from harness.edits import parse_whole_files
    text = "Here is the fix:\n\nminishop/discounts.py\n```python\nx = 1\ny = 2\n```\nDone."
    assert parse_whole_files(text) == [("minishop/discounts.py", "x = 1\ny = 2\n")]
