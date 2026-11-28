import subprocess
import sys

from harness.cli import build_parser, load_config


def run_cli(*args, cwd):
    return subprocess.run([sys.executable, "-m", "harness.cli", *args], cwd=cwd, capture_output=True, text=True)


def test_run_args_have_safe_defaults():
    a = build_parser().parse_args(["run", "fix the bug"])
    assert a.task == "fix the bug"
    assert a.yes is False  # every diff needs approval unless --yes
    assert a.attempts == 3


def test_config_file_supplies_defaults(tmp_path):
    (tmp_path / ".harness.toml").write_text('model = "qwen3.5:9b"\ntest = "pytest -q"\nprotect = ["tests/*"]\n')
    cfg = load_config(tmp_path)
    assert cfg["model"] == "qwen3.5:9b" and cfg["test"] == "pytest -q" and cfg["protect"] == ["tests/*"]


def test_map_command_prints_ranked_outline(tmp_path):
    (tmp_path / "shop").mkdir()
    (tmp_path / "shop" / "tax.py").write_text("def tax_for(cents, region):\n    pass\n")
    out = run_cli("map", "--repo", str(tmp_path), "--task", "tax rounding", cwd=tmp_path)
    assert out.returncode == 0, out.stderr
    assert "shop/tax.py" in out.stdout and "def tax_for(cents, region)" in out.stdout


def test_undo_command_restores_latest_run(tmp_path):
    from harness.journal import Journal
    (tmp_path / "a.py").write_text("new\n")
    j = Journal(tmp_path)
    j.record({"a.py": "old\n"}, ["a.py"])
    out = run_cli("undo", "--repo", str(tmp_path), cwd=tmp_path)
    assert out.returncode == 0, out.stderr
    assert (tmp_path / "a.py").read_text() == "old\n"
    assert "a.py" in out.stdout
