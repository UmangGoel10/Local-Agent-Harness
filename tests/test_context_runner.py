import sys

from harness.context import estimate_tokens, trim_middle
from harness.runner import extract_locations, run_command, summarize_test_output


def test_estimate_tokens_is_conservative_for_code():
    code = "def add(a, b):\n    return a + b\n" * 50
    # real tokenizers give ~1 token per 3.5-4 chars of code; we must not underestimate
    assert estimate_tokens(code) >= len(code) / 4


def test_trim_middle_keeps_head_and_tail():
    text = "\n".join(f"line {i}" for i in range(1000))
    out = trim_middle(text, max_tokens=60)
    assert out.startswith("line 0")
    assert out.rstrip().endswith("line 999")
    assert "omitted" in out
    assert estimate_tokens(out) <= 80


def test_trim_middle_leaves_short_text_alone():
    assert trim_middle("short", max_tokens=100) == "short"


PYTEST_OUT = """============================= test session starts ==============================
collected 12 items

tests/test_money.py ....F.                                               [ 50%]
tests/test_cart.py ......                                                [100%]

=================================== FAILURES ===================================
___________________________ test_to_cents_rounds ______________________________

    def test_to_cents_rounds():
>       assert to_cents("19.99") == 1999
E       AssertionError: assert 1998 == 1999
E        +  where 1998 = to_cents('19.99')

tests/test_money.py:14: AssertionError
""" + "\n".join(f"noise {i}" for i in range(400)) + """
=========================== short test summary info ============================
FAILED tests/test_money.py::test_to_cents_rounds - AssertionError: assert 1998 == 1999
========================= 1 failed, 11 passed in 0.05s =========================
"""


def test_summarize_pytest_keeps_failure_and_summary():
    out = summarize_test_output(PYTEST_OUT, max_tokens=400)
    assert "assert 1998 == 1999" in out
    assert "FAILED tests/test_money.py::test_to_cents_rounds" in out
    assert "1 failed, 11 passed" in out
    assert "test session starts" not in out
    assert estimate_tokens(out) <= 450


def test_extract_locations_finds_repo_files(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_money.py").write_text("")
    (tmp_path / "minishop").mkdir()
    (tmp_path / "minishop" / "money.py").write_text("")
    output = (
        'File "%s/minishop/money.py", line 7, in to_cents\n' % tmp_path
        + "tests/test_money.py:14: AssertionError\n"
        + 'File "/usr/lib/python3.12/decimal.py", line 1, in x\n'
    )
    locs = extract_locations(output, tmp_path)
    assert ("minishop/money.py", 7) in locs
    assert ("tests/test_money.py", 14) in locs
    assert all(not p.startswith("/") for p, _ in locs)


def test_run_command_captures_output_and_exit_code(tmp_path):
    r = run_command(f'"{sys.executable}" -c "print(42); raise SystemExit(3)"', cwd=tmp_path, timeout=10)
    assert r.exit_code == 3
    assert "42" in r.output
    assert not r.timed_out


def test_run_command_times_out(tmp_path):
    r = run_command(f'"{sys.executable}" -c "import time; time.sleep(5)"', cwd=tmp_path, timeout=0.5)
    assert r.timed_out
    assert r.exit_code != 0
