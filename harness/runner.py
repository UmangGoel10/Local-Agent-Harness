"""Running the project's own commands (tests, linters) and condensing their output.

The model never chooses commands: only commands from the user's config or CLI
flags are run. Output is condensed to the parts that explain the failure, because
every token of test output costs ~7 ms of prompt processing on an M3 Pro.
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from .context import estimate_tokens, trim_middle


@dataclass
class RunResult:
    exit_code: int
    output: str
    duration: float
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


def run_command(cmd: str, cwd: Path | str, timeout: float = 300, env: dict | None = None) -> RunResult:
    start = time.monotonic()
    proc = subprocess.Popen(
        cmd, shell=True, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, start_new_session=True, env={**os.environ, **(env or {})},
    )
    try:
        out, _ = proc.communicate(timeout=timeout)
        return RunResult(proc.returncode, out, time.monotonic() - start)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        out, _ = proc.communicate()
        return RunResult(-9, (out or "") + f"\n[timed out after {timeout}s]", time.monotonic() - start, True)


_FAIL_HINT = re.compile(r"error|fail|exception|traceback|assert", re.I)


def summarize_test_output(output: str, max_tokens: int = 1200) -> str:
    """Keep the failure details and the summary; drop progress noise."""
    if estimate_tokens(output) <= max_tokens:
        return output.strip()
    lines = output.splitlines()

    def find(pattern):
        rx = re.compile(pattern)
        return next((i for i, l in enumerate(lines) if rx.search(l)), None)

    start = find(r"^=+ (FAILURES|ERRORS) =+$")
    summary = find(r"^=+ short test summary info =+$")
    if start is not None:
        end = summary if summary is not None else len(lines)
        tail = "\n".join(lines[end:]) if summary is not None else "\n".join(lines[-3:])
        tail = trim_middle(tail, max_tokens // 4)
        body = trim_middle("\n".join(lines[start:end]), max_tokens - estimate_tokens(tail) - 10)
        return body + "\n" + tail

    # generic: lines that look like errors with a little context, plus the tail
    keep = set()
    for i, l in enumerate(lines):
        if _FAIL_HINT.search(l):
            keep.update(range(max(0, i - 2), min(len(lines), i + 3)))
    keep.update(range(max(0, len(lines) - 15), len(lines)))
    picked, prev = [], -2
    for i in sorted(keep):
        if i != prev + 1:
            picked.append("...")
        picked.append(lines[i])
        prev = i
    return trim_middle("\n".join(picked), max_tokens)


_PY_TB = re.compile(r'File "([^"]+)", line (\d+)')
_PATH_LINE = re.compile(r"^\s*([\w./\-]+\.\w+):(\d+)", re.M)


def extract_locations(output: str, root: Path | str) -> list[tuple[str, int]]:
    """(repo-relative path, line) pairs mentioned in tracebacks and error lines."""
    root = Path(root).resolve()
    found: list[tuple[str, int]] = []
    for rx in (_PY_TB, _PATH_LINE):
        for m in rx.finditer(output):
            raw, line = m.group(1), int(m.group(2))
            p = Path(raw)
            p = p.resolve() if p.is_absolute() else (root / p).resolve()
            try:
                rel = p.relative_to(root).as_posix()
            except ValueError:
                continue
            if p.is_file() and (rel, line) not in found:
                found.append((rel, line))
    return found


def count_failures(output: str) -> int | None:
    """Failed + errored tests from a pytest-style summary line; None if it can't tell."""
    summaries = re.findall(r"^=*\s*(\d+ (?:failed|passed|errors?)\b.*?) in [\d.]+s", output, re.M)
    text = summaries[-1] if summaries else ""
    if not text:
        return None
    bad = sum(int(n) for n in re.findall(r"(\d+) (?:failed|errors?)\b", text))
    return bad
