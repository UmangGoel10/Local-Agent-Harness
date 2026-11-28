import sys

import pytest

from harness.journal import undo_run
from harness.pipeline import Pipeline, TaskConfig
from tests.fakes import ScriptedLLM, block

OPS = "def add(a, b):\n    return a - b\n\n\ndef mul(a, b):\n    return a * b\n"
TESTS = (
    "from calc.ops import add, mul\n\n\n"
    "def test_add():\n    assert add(2, 3) == 5\n\n\n"
    "def test_mul():\n    assert mul(2, 3) == 6\n"
)
FIX = block("calc/ops.py", "    return a - b\n", "    return a + b\n")
WRONG = block("calc/ops.py", "    return a - b\n", "    return a + b + 1\n")


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "calc").mkdir()
    (tmp_path / "calc" / "__init__.py").write_text("")
    (tmp_path / "calc" / "ops.py").write_text(OPS)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_ops.py").write_text(TESTS)
    return tmp_path


def cfg(repo, **kw):
    base = dict(
        task="add() returns the wrong result", repo=repo,
        test_cmd=f'"{sys.executable}" -m pytest -q -p no:cacheprovider tests',
        max_attempts=3, protected=["tests/*"],
    )
    base.update(kw)
    return TaskConfig(**base)


def test_fixes_bug_in_one_attempt(repo):
    llm = ScriptedLLM(["The subtraction should be addition.\n" + FIX], locate_files=["calc/ops.py"])
    report = Pipeline(llm, cfg(repo)).run()
    assert report.success, report.stop_reason
    assert report.attempts == 1
    assert report.files_changed == ["calc/ops.py"]
    assert "return a + b\n" in (repo / "calc" / "ops.py").read_text()


def test_retry_feeds_back_test_failure(repo):
    llm = ScriptedLLM([WRONG, "Off by one.\n" + block("calc/ops.py", "    return a + b + 1\n", "    return a + b\n")],
                      locate_files=["calc/ops.py"])
    report = Pipeline(llm, cfg(repo)).run()
    assert report.success
    assert report.attempts == 2
    feedback = llm.edit_calls[1][-1]["content"]
    assert "assert 6 == 5" in feedback  # the real pytest failure for add(2, 3) == 6
    assert "return a + b + 1" in feedback  # current content of the changed file


def test_prompt_prefix_is_stable_across_retries(repo):
    """Retries must only append, so the server can reuse its cached prompt prefix."""
    llm = ScriptedLLM([WRONG, block("calc/ops.py", "    return a + b + 1\n", "    return a + b\n")],
                      locate_files=["calc/ops.py"])
    Pipeline(llm, cfg(repo)).run()
    first, second = llm.edit_calls
    assert second[: len(first)] == first


def test_stops_when_model_repeats_same_edit(repo):
    again = block("calc/ops.py", "    return a - b\n", "    return a * 1 - b\n")
    llm = ScriptedLLM([again, "same\n" + block("calc/ops.py", "    return a * 1 - b\n", "    return a * 1 - b\n"),
                       "same\n" + block("calc/ops.py", "    return a * 1 - b\n", "    return a * 1 - b\n")],
                      locate_files=["calc/ops.py"])
    report = Pipeline(llm, cfg(repo)).run()
    assert not report.success
    assert report.stop_reason == "stuck"


def test_malformed_reply_gets_format_feedback(repo):
    bad = "calc/ops.py\n<<<<<<< SEARCH\n    return a - b\n=======\n    return a + b\n"
    llm = ScriptedLLM([bad, FIX], locate_files=["calc/ops.py"])
    report = Pipeline(llm, cfg(repo)).run()
    assert report.success
    assert "REPLACE" in llm.edit_calls[1][-1]["content"]


def test_need_file_request_is_served(repo):
    (repo / "calc" / "helpers.py").write_text("def sign():\n    return -1\n")
    (repo / "calc" / "ops.py").write_text(
        "from calc.helpers import sign\n\n\ndef add(a, b):\n    return a + sign() * b\n\n\ndef mul(a, b):\n    return a * b\n"
    )
    llm = ScriptedLLM(
        ["NEED_FILE: calc/helpers.py", block("calc/helpers.py", "    return -1\n", "    return 1\n")],
        locate_files=["calc/ops.py"],
    )
    report = Pipeline(llm, cfg(repo)).run()
    assert report.success, report.stop_reason
    assert "def sign():" in llm.edit_calls[1][-1]["content"]


def test_protected_test_files_are_not_edited(repo):
    cheat = block("tests/test_ops.py", "    assert add(2, 3) == 5\n", "    assert add(2, 3) == -1\n")
    llm = ScriptedLLM([cheat, FIX], locate_files=["calc/ops.py"])
    report = Pipeline(llm, cfg(repo)).run()
    assert report.success
    assert (repo / "tests" / "test_ops.py").read_text() == TESTS
    assert "protected" in llm.edit_calls[1][-1]["content"]


def test_rejected_diff_feeds_user_feedback(repo):
    answers = iter([(False, "use addition, not a lookup table"), (True, None)])
    llm = ScriptedLLM([WRONG, FIX], locate_files=["calc/ops.py"])
    report = Pipeline(llm, cfg(repo), approve=lambda diff: next(answers)).run()
    assert report.success
    assert "use addition, not a lookup table" in llm.edit_calls[1][-1]["content"]


def test_locate_falls_back_to_traceback_and_ranking(repo):
    llm = ScriptedLLM([FIX], locate_files=["does/not/exist.py"])
    report = Pipeline(llm, cfg(repo)).run()
    assert report.success
    assert "def add(a, b):" in llm.edit_calls[0][-1]["content"]


def test_undo_restores_original_files(repo):
    llm = ScriptedLLM([FIX], locate_files=["calc/ops.py"])
    report = Pipeline(llm, cfg(repo)).run()
    assert report.success
    restored = undo_run(repo, report.run_id)
    assert restored == ["calc/ops.py"]
    assert (repo / "calc" / "ops.py").read_text() == OPS


def test_copied_placeholder_path_still_applies(repo):
    """Seen with qwen2.5-coder:7b: it prefixed the path with the prompt's 'path/to/' example."""
    llm = ScriptedLLM([FIX.replace("calc/ops.py", "path/to/calc/ops.py", 1)], locate_files=["calc/ops.py"])
    report = Pipeline(llm, cfg(repo)).run()
    assert report.success, report.stop_reason


def test_system_prompt_example_uses_a_real_repo_path(repo):
    llm = ScriptedLLM([FIX], locate_files=["calc/ops.py"])
    Pipeline(llm, cfg(repo)).run()
    system = llm.edit_calls[0][0]["content"]
    assert "path/to/" not in system
    assert "calc/ops.py" in system


def test_need_file_for_already_shown_file_says_so(repo):
    llm = ScriptedLLM(["NEED_FILE: path/to/calc/ops.py", FIX], locate_files=["calc/ops.py"])
    report = Pipeline(llm, cfg(repo)).run()
    assert report.success
    assert "already shown" in llm.edit_calls[1][-1]["content"]


def test_attempt_that_breaks_more_tests_is_reverted(repo):
    """Seen with qwen2.5-coder:7b: a bad first edit cascaded; later attempts built on the damage."""
    worse = block("calc/ops.py", "def mul(a, b):\n    return a * b\n", "def mul(a, b):\n    return a ** b\n")
    llm = ScriptedLLM([worse, FIX], locate_files=["calc/ops.py"])
    report = Pipeline(llm, cfg(repo)).run()
    assert report.success
    feedback = llm.edit_calls[1][-1]["content"]
    assert "reverted" in feedback
    assert "a ** b" not in (repo / "calc" / "ops.py").read_text()
    assert report.files_changed == ["calc/ops.py"]


def test_count_failures_reads_pytest_summary():
    from harness.runner import count_failures
    assert count_failures("=== 2 failed, 11 passed in 0.05s ===") == 2
    assert count_failures("=== 1 failed, 3 passed, 1 error in 0.1s ===") == 2
    assert count_failures("=== 14 passed in 0.02s ===") == 0
    assert count_failures("make: *** [all] Error 2") is None


def test_report_totals_model_usage(repo):
    llm = ScriptedLLM([FIX], locate_files=["calc/ops.py"])
    report = Pipeline(llm, cfg(repo)).run()
    assert report.llm_calls == 2  # locate + one edit
    assert report.prompt_tokens == 110 and report.output_tokens == 55


def test_whole_file_reply_is_accepted_when_it_looks_complete(repo):
    """Seen with qwen2.5-coder:7b: it answered with the entire fixed file instead of blocks."""
    whole = "Fixed.\n\ncalc/ops.py\n```python\n" + OPS.replace("a - b", "a + b") + "```\n"
    llm = ScriptedLLM([whole], locate_files=["calc/ops.py"])
    report = Pipeline(llm, cfg(repo)).run()
    assert report.success, report.stop_reason


def test_snippet_reply_without_blocks_is_not_treated_as_whole_file(repo):
    snippet = "calc/ops.py\n```python\n    return a + b\n```\n"
    llm = ScriptedLLM([snippet, FIX], locate_files=["calc/ops.py"])
    report = Pipeline(llm, cfg(repo)).run()
    assert report.success and report.attempts == 2
    assert "def mul" in (repo / "calc" / "ops.py").read_text()
