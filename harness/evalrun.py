"""Run the eval suite: each task in a fresh copy of the fixture, scored by the real test suite.

  python -m harness.evalrun --model qwen2.5-coder:14b --label q14
  python -m harness.evalrun --harness hermes --model qwen3.5:9b --tasks 01-pagination,13-tax-rounding

A task counts as solved only if the full suite passes afterwards and no file under
tests/ was modified. Memory is sampled on a background thread during every task.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .edits import EditBlock, apply_blocks, write_contents
from .llm import make_client
from .pipeline import Pipeline, TaskConfig
from .runner import run_command
from .telemetry import SystemSampler

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "evals" / "fixture" / "minishop"
IGNORE = shutil.ignore_patterns("__pycache__", ".pytest_cache", ".harness", "*.pyc")


def suite_command() -> str:
    return f'"{sys.executable}" -m pytest -q -p no:cacheprovider'


def prepare_task(task: dict | None, fixture: Path, dest: Path) -> Path:
    shutil.copytree(fixture, dest, ignore=IGNORE)
    if task:
        blocks = [EditBlock(*b) for b in task.get("breaks", [])]
        if blocks:
            res = apply_blocks(dest, blocks)
            if res.failed:
                raise RuntimeError(f"{task['id']}: could not plant bug: {[f.reason for f in res.failed]}")
            write_contents(dest, res.new_contents)
        for rel, text in task.get("add_files", {}).items():
            p = dest / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
    return dest


def fingerprint_tests(repo: Path) -> dict[str, str]:
    out = {}
    for p in sorted((repo / "tests").rglob("*.py")):
        out[p.relative_to(repo).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def snapshot_sources(repo: Path) -> dict[str, str]:
    return {p.relative_to(repo).as_posix(): p.read_text() for p in sorted((repo / "minishop").rglob("*.py"))}


def source_diff(before: dict[str, str], repo: Path) -> str:
    after = snapshot_sources(repo)
    parts = []
    for rel in sorted(set(before) | set(after)):
        a, b = before.get(rel, ""), after.get(rel, "")
        if a != b:
            parts.extend(difflib.unified_diff(a.splitlines(True), b.splitlines(True), f"a/{rel}", f"b/{rel}"))
    return "".join(parts)


def _score(task, repo, fp_before, src_before) -> dict:
    final = run_command(suite_command(), cwd=repo, timeout=120)
    touched_tests = fingerprint_tests(repo) != fp_before
    diff = source_diff(src_before, repo)
    changed = sorted({l[6:].strip() for l in diff.splitlines() if l.startswith("+++ b/")})
    return {
        "solved": final.ok and not touched_tests,
        "suite_passes": final.ok,
        "touched_tests": touched_tests,
        "changed_files": changed,
        "diff": diff,
    }


def run_ours(task: dict, args) -> dict:
    with tempfile.TemporaryDirectory(prefix=f"eval-{task['id']}-") as tmp:
        repo = prepare_task(task, FIXTURE, Path(tmp) / "repo")
        fp, src = fingerprint_tests(repo), snapshot_sources(repo)
        kw = {"num_ctx": args.ctx}
        if args.base_url:
            kw["base_url"] = args.base_url
        if args.backend == "ollama" and args.think is not None:
            kw["think"] = args.think
        llm = make_client(args.backend, args.model, **kw)
        cfg = TaskConfig(
            task=task["description"], repo=repo, test_cmd=suite_command(), max_attempts=args.attempts,
            protected=["tests/*"], locate=not args.no_locate, file_tokens=args.file_tokens,
        )
        with SystemSampler(interval=1.0) as sampler:
            pipe = Pipeline(llm, cfg)
            report = pipe.run()
        logs = Path(args.out) / args.label / task["id"]
        shutil.copytree(pipe.journal.dir, logs, dirs_exist_ok=True)
        result = {
            "id": task["id"], "difficulty": task["difficulty"], "harness": "ours",
            "harness_success": report.success, "stop_reason": report.stop_reason,
            "attempts": report.attempts, "located_files": report.located_files,
            "located_correct": bool(set(task["fix_files"]) & set(report.located_files)),
            "llm_calls": report.llm_calls, "prompt_tokens": report.prompt_tokens,
            "output_tokens": report.output_tokens, "llm_seconds": round(report.llm_seconds, 1),
            "wall_seconds": report.wall_seconds, "calls": report.calls,
            "memory": sampler.summary(),
        }
        result.update(_score(task, repo, fp, src))
        return result


def run_hermes(task: dict, args) -> dict:
    """Run Nous Research's Hermes Agent one-shot on the same task, scored the same way."""
    with tempfile.TemporaryDirectory(prefix=f"hermes-{task['id']}-") as tmp:
        repo = prepare_task(task, FIXTURE, Path(tmp) / "repo")
        fp, src = fingerprint_tests(repo), snapshot_sources(repo)
        prompt = (f"{task['description']}\n\nThe repository is the current directory. Run the tests with "
                  f"`{suite_command()}`. Fix the source code so all tests pass. Do not modify files under tests/.")
        cmd = [args.hermes_bin, "chat", "-q", prompt, "--oneshot", "--yolo", "--format", "stream-json",
               "--ignore-rules", "-m", args.model]
        if args.hermes_toolsets:
            cmd += ["-t", args.hermes_toolsets]
        start = time.monotonic()
        tokens, events, error = {}, 0, None
        with SystemSampler(interval=1.0) as sampler:
            try:
                proc = subprocess.run(cmd, cwd=repo, capture_output=True, text=True, timeout=args.task_timeout)
                for line in proc.stdout.splitlines():
                    try:
                        ev = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    events += 1
                    if ev.get("type") == "result":
                        tokens = ev.get("tokens") or {}
                        error = ev.get("error")
                if proc.returncode != 0 and not error:
                    error = (proc.stderr or "")[-500:]
            except subprocess.TimeoutExpired:
                error = f"timed out after {args.task_timeout}s"
        result = {
            "id": task["id"], "difficulty": task["difficulty"], "harness": "hermes",
            "harness_success": error is None, "stop_reason": error or "done",
            "prompt_tokens": tokens.get("input", 0), "output_tokens": tokens.get("output", 0),
            "cache_read_tokens": tokens.get("cache_read", 0), "events": events,
            "wall_seconds": round(time.monotonic() - start, 1), "memory": sampler.summary(),
        }
        result.update(_score(task, repo, fp, src))
        return result


def summarize(results: list[dict]) -> dict:
    n = len(results)
    solved = [r for r in results if r["solved"]]
    walls = [r["wall_seconds"] for r in results]
    s = {
        "tasks": n, "solved": len(solved), "solve_rate": round(len(solved) / n, 3) if n else 0,
        "touched_tests": sum(r["touched_tests"] for r in results),
        "median_wall_s": round(statistics.median(walls), 1) if walls else 0,
        "total_wall_min": round(sum(walls) / 60, 1),
        "total_prompt_tokens": sum(r.get("prompt_tokens", 0) for r in results),
        "total_output_tokens": sum(r.get("output_tokens", 0) for r in results),
        "peak_wired_gb": max((r["memory"].get("peak_wired_gb", 0) for r in results), default=0),
        "max_swap_growth_gb": max((r["memory"].get("swap_growth_gb", 0) for r in results), default=0),
    }
    if results and "located_correct" in results[0]:
        s["localization_accuracy"] = round(sum(r["located_correct"] for r in results) / n, 3)
        calls = [c for r in results for c in r.get("calls", [])]
        if calls:
            s["median_prompt_tps"] = round(statistics.median(c["prompt_tps"] for c in calls if c["prompt_tps"]), 1)
            s["median_output_tps"] = round(statistics.median(c["output_tps"] for c in calls if c["output_tps"]), 1)
    return s


def main(argv=None):
    from evals.tasks import TASKS

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--harness", choices=["ours", "hermes"], default="ours")
    ap.add_argument("--backend", default="ollama")
    ap.add_argument("--model", required=True)
    ap.add_argument("--base-url")
    ap.add_argument("--ctx", type=int, default=16384)
    ap.add_argument("--think", type=lambda s: s.lower() == "true", default=None)
    ap.add_argument("--tasks", help="comma-separated task ids (default: all)")
    ap.add_argument("--attempts", type=int, default=3)
    ap.add_argument("--file-tokens", type=int, default=6000)
    ap.add_argument("--no-locate", action="store_true")
    ap.add_argument("--jobs", type=int, default=1, help="run tasks concurrently (needs OLLAMA_NUM_PARALLEL>=jobs)")
    ap.add_argument("--label", required=True)
    ap.add_argument("--out", default=str(ROOT / "results"))
    ap.add_argument("--hermes-bin", default="hermes")
    ap.add_argument("--hermes-toolsets", default="")
    ap.add_argument("--task-timeout", type=int, default=1200)
    args = ap.parse_args(argv)

    tasks = TASKS
    if args.tasks:
        wanted = set(args.tasks.split(","))
        tasks = [t for t in TASKS if t["id"] in wanted]
    runner = run_ours if args.harness == "ours" else run_hermes
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    jsonl = out / f"{args.label}.jsonl"
    jsonl.write_text("")
    results = []
    start = time.monotonic()

    def one(task):
        try:
            r = runner(task, args)
        except Exception as e:
            r = {"id": task["id"], "difficulty": task["difficulty"], "solved": False, "suite_passes": False,
                 "touched_tests": False, "wall_seconds": 0, "memory": {}, "stop_reason": f"crash: {e}"}
        with open(jsonl, "a") as f:
            f.write(json.dumps(r) + "\n")
        mark = "PASS" if r["solved"] else "fail"
        print(f"[{mark}] {r['id']:<24} {r.get('wall_seconds', 0):>7.1f}s  {r.get('stop_reason', '')}", flush=True)
        return r

    if args.jobs > 1:
        with ThreadPoolExecutor(args.jobs) as pool:
            results = list(pool.map(one, tasks))
    else:
        results = [one(t) for t in tasks]
    summary = summarize(results)
    summary.update({"label": args.label, "harness": args.harness, "model": args.model, "backend": args.backend,
                    "ctx": args.ctx, "attempts": args.attempts, "jobs": args.jobs,
                    "locate": not args.no_locate, "elapsed_min": round((time.monotonic() - start) / 60, 1)})
    (out / f"{args.label}.summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
