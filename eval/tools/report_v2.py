"""Per-run view of harness v2: outcome, tool errors by type, every guardrail intervention, finish gates.
  python3 eval/tools/report_v2.py [label-prefix ...]     (default: v2-)
"""
from __future__ import annotations

import collections
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from analyze_agents import opencode_calls  # noqa: E402

RUNS = Path(__file__).resolve().parents[1] / "runs"
prefixes = sys.argv[1:] or ["v2-"]


def err_kind(e: str) -> str:
    for pat, k in [("not found in .*you have not read", "autoread"), ("Could not find oldString", "oldString miss"),
                   ("identical", "identical"), ("matches \\d+ places|Found \\d+ matches", "ambiguous"),
                   ("Change refused", "syntax refused"), ("already exists and you have not read", "overwrite refused"),
                   ("You already made exactly", "repeat refused"), ("twice in a row", "loop refused"),
                   ("File not found", "file not found"), ("already applied", "already applied"),
                   ("Permission denied", "permission"), ("Invalid arguments", "bad arguments")]:
        if re.search(pat, e):
            return k
    return "other: " + e[:50].replace("\n", " ")


BASELINE = {"v2-q9b": "oc-q9b", "v2-qwen3-14b": "oc-qwen3-14b", "v2h-q9b": "hermes-q9b"}


def v1(label: str, task: str):
    b = BASELINE.get(label)
    f = RUNS / b / task / "r1" / "result.json" if b else None
    if not f or not f.exists():
        return None
    r = json.loads(f.read_text())
    t = r.get("tokens") or {}
    return (f"v1 {b}: solved={r.get('solved')} hidden={r.get('hidden_passed')}/{r.get('hidden_total')} "
            f"tsc={r.get('typecheck_ok')} calls={r.get('tool_calls')} errors={r.get('tool_errors')} wall={r.get('wall_seconds')}s "
            f"tokens_in={t.get('input', 0) + t.get('cache_read', 0)}")


totals = collections.Counter()
for res in sorted(RUNS.glob("*/t*/r*/result.json")):
    label = res.parts[-4]
    if not any(label.startswith(p) for p in prefixes):
        continue
    r = json.loads(res.read_text())
    calls = opencode_calls((res.parent / "events.jsonl").read_text()) if (res.parent / "events.jsonl").exists() else []
    errs = collections.Counter(err_kind(e) for _, _, s, e in calls if s == "error")
    g = res.parent / "guardrail.jsonl"
    gl = collections.Counter(json.loads(l)["kind"] for l in g.read_text().splitlines()) if g.exists() else {}
    totals.update({"runs": 1, "solved": int(bool(r.get("solved"))), "calls": len(calls), "errors": sum(errs.values()),
                   "gates": r.get("finish_gates", 0), "seconds": r.get("wall_seconds", 0)})
    print(f"{label}/{r['task']}/r{r.get('rep')}: solved={r.get('solved')} hidden={r.get('hidden_passed')}/{r.get('hidden_total')} "
          f"tsc={r.get('typecheck_ok')} calls={len(calls)} errors={sum(errs.values())} gates={r.get('finish_gates')} "
          f"{r.get('gate_log', [])} wall={r.get('wall_seconds')}s timeout={r.get('timed_out')}")
    t = r.get("tokens") or {}
    print(f"    tokens_in={t.get('input', 0) + t.get('cache_read', 0)} out={t.get('output')}")
    base = v1(label, r["task"])
    if base:
        print("    " + base)
    if errs:
        print("    errors:", dict(errs))
    if gl:
        print("    guardrail:", dict(gl))
    failed = [t["name"] for t in r.get("hidden_tests", []) if t.get("status") != "passed"]
    if failed:
        print("    failing hidden tests:", failed[:6])
    if r.get("type_error_sample"):
        print("    type errors:", r["type_error_sample"][:3])
if totals["runs"]:
    t = totals
    print(f"\nTOTAL runs={t['runs']} solved={t['solved']} tool-error rate={t['errors'] / max(1, t['calls']):.0%} "
          f"finish gates={t['gates']} mean wall={t['seconds'] / t['runs']:.0f}s")
