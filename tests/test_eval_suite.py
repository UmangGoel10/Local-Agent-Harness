"""The eval suite must be valid before its numbers mean anything:
the clean fixture passes, every planted bug makes the suite fail, and every
feature task is satisfiable by its reference solution."""

import sys

import pytest

from evals.tasks import TASKS
from harness.edits import EditBlock, apply_blocks, write_contents
from harness.evalrun import FIXTURE, prepare_task, suite_command, fingerprint_tests
from harness.runner import run_command


def test_clean_fixture_passes(tmp_path):
    repo = prepare_task(None, FIXTURE, tmp_path / "repo")
    assert run_command(suite_command(), cwd=repo, timeout=60).ok


@pytest.mark.parametrize("task", TASKS, ids=[t["id"] for t in TASKS])
def test_task_fails_before_and_is_solvable(task, tmp_path):
    repo = prepare_task(task, FIXTURE, tmp_path / "repo")
    before = run_command(suite_command(), cwd=repo, timeout=60)
    assert not before.ok, f"{task['id']}: suite already passes after planting the bug"

    fix = task.get("solution") or [(p, new, old) for p, old, new in task["breaks"]]
    res = apply_blocks(repo, [EditBlock(*b) for b in fix])
    assert not res.failed, res.failed
    write_contents(repo, res.new_contents)
    after = run_command(suite_command(), cwd=repo, timeout=60)
    assert after.ok, after.output[-2000:]


def test_fingerprint_detects_test_edits(tmp_path):
    repo = prepare_task(None, FIXTURE, tmp_path / "repo")
    before = fingerprint_tests(repo)
    (repo / "tests" / "test_money.py").write_text("def test_nothing():\n    pass\n")
    assert fingerprint_tests(repo) != before
