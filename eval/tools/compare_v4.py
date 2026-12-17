"""The comparison after the night_v4 run: harness vs harness on the same model, and model vs model on OpenCode.

  python3 eval/tools/compare_v4.py [prefix]        (default n2)  -> prints markdown, writes eval/runs/<prefix>_comparison.md

Coding tasks (t01-t10) are scored by hidden tests (pass rate; "solved" = all pass and the typecheck is clean).
QA tasks (t11, t12) have no automatic score; they are graded blind against their rubric separately.
"""
from __future__ import annotations

import json
import math
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

RUNS = Path(__file__).resolve().parents[1] / "runs"
TASKS = {t["id"]: t for t in json.loads((RUNS.parent / "tasks" / "tasks.json").read_text())["tasks"]}
NAMES = {"oc-q9b": "OpenCode + Qwen3.5 9B", "h-q9b": "Hermes + Qwen3.5 9B", "oc-qwen3-14b": "OpenCode + Qwen3 14B",
         "h-qwen3-14b": "Hermes + Qwen3 14B"}  # Qwen2.5-Coder 14B dropped 2026-12-02 00:58 (runs in eval/runs/_dropped)


def load(prefix: str) -> dict:
    runs = defaultdict(dict)  # setup -> {(task, rep): result}
    for f in RUNS.glob(f"{prefix}-*/t*/r*/result.json"):
        r = json.loads(f.read_text())
        runs[r["label"][len(prefix) + 1:]][(r["task"], int(r["rep"]))] = r
    return runs


def sign_test(wins: int, losses: int) -> float:
    """Two-sided exact sign test p-value (ties dropped)."""
    n = wins + losses
    if n == 0:
        return 1.0
    k = min(wins, losses)
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n)


def fmt_s(x):
    return f"{x / 60:.1f} min"


def noop_notices(r: dict) -> int:
    """Harness "already applied" refusals: the model re-sent an edit the harness had already made (O8), not a model error."""
    gl = RUNS / r["label"] / r["task"] / f"r{r['rep']}" / "guardrail.jsonl"
    return sum('"already_applied"' in line for line in gl.read_text().splitlines()) if gl.exists() else 0


def headline(runs: dict) -> list[str]:
    out = ["| Setup | Coding runs | Solved | Mean hidden-test pass | Typecheck clean | Median time | Timeouts | False \"done\" | Tool errors / call (excl. 'already applied') | Median prompt tokens (input + cache read) |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    for setup in [s for s in NAMES if s in runs] + [s for s in runs if s not in NAMES]:
        rs = [r for (t, _), r in runs[setup].items() if not TASKS[t].get("readonly")]
        if not rs:
            continue
        calls = sum(r.get("tool_calls") or 0 for r in rs)
        toks = [((r.get("tokens") or {}).get("input") or 0) + ((r.get("tokens") or {}).get("cache_read") or 0) for r in rs]
        out.append(f"| {NAMES.get(setup, setup)} | {len(rs)} | {sum(bool(r.get('solved')) for r in rs)} | "
                   f"{st.mean(r.get('hidden_rate') or 0 for r in rs):.0%} | {sum(bool(r.get('typecheck_ok')) for r in rs)}/{len(rs)} | "
                   f"{fmt_s(st.median(r['wall_seconds'] for r in rs))} | {sum(bool(r.get('timed_out')) for r in rs)} | "
                   f"{sum(bool(r.get('false_success_claim')) for r in rs)} | "
                   f"{(sum(max(0, (r.get('tool_errors') or 0) - noop_notices(r)) for r in rs) / calls if calls else 0):.0%} | {st.median(toks):,.0f} |")
    return out


def head_to_head(runs: dict, a: str, b: str) -> list[str]:
    pairs = [(k, runs[a][k], runs[b][k]) for k in sorted(runs[a]) if k in runs[b] and not TASKS[k[0]].get("readonly")]
    if not pairs:
        return [f"(no paired runs for {a} vs {b})"]
    wins = sum(1 for _, x, y in pairs if (x.get("hidden_rate") or 0) > (y.get("hidden_rate") or 0) + 1e-9)
    losses = sum(1 for _, x, y in pairs if (y.get("hidden_rate") or 0) > (x.get("hidden_rate") or 0) + 1e-9)
    ties = len(pairs) - wins - losses
    diff = st.mean((x.get("hidden_rate") or 0) - (y.get("hidden_rate") or 0) for _, x, y in pairs)
    out = [f"**{NAMES.get(a, a)}** vs **{NAMES.get(b, b)}**: {len(pairs)} paired coding runs (same task, same round). "
           f"Better: {wins}, worse: {losses}, tied: {ties}. Mean difference in hidden-test pass rate: {diff:+.0%}. "
           f"Solved: {sum(bool(x.get('solved')) for _, x, _ in pairs)} vs {sum(bool(y.get('solved')) for _, _, y in pairs)}. "
           f"Sign test p = {sign_test(wins, losses):.2f}" + (" (not a reliable difference)" if sign_test(wins, losses) > 0.05 else ""), "",
           f"| Task | Round | {a} pass | {b} pass | {a} time | {b} time |", "|---|---|---|---|---|---|"]
    for (t, rep), x, y in pairs:
        mark = lambda r: f"{r.get('hidden_passed')}/{r.get('hidden_total')}" + (" ✓" if r.get("solved") else "") + (" ⏱" if r.get("timed_out") else "")
        out.append(f"| {t} | {rep} | {mark(x)} | {mark(y)} | {fmt_s(x['wall_seconds'])} | {fmt_s(y['wall_seconds'])} |")
    return out


def models(runs: dict, setups: list[str]) -> list[str]:
    setups = [s for s in setups if s in runs]
    out = ["| Task | " + " | ".join(NAMES[s] for s in setups) + " |", "|---|" + "---|" * len(setups)]
    for t in sorted(TASKS):
        if TASKS[t].get("readonly"):
            continue
        cells = []
        for s in setups:
            r = runs[s].get((t, 1))
            cells.append("—" if not r else f"{r.get('hidden_passed')}/{r.get('hidden_total')}" + (" ✓" if r.get("solved") else "") + (" ⏱" if r.get("timed_out") else ""))
        out.append(f"| {t} ({TASKS[t]['difficulty']}) | " + " | ".join(cells) + " |")
    return out


def mechanics(runs: dict) -> list[str]:
    out = ["| Setup | Finish gate found errors | Judge sent back | Soft deadline | Guardrail interventions | Min free memory |", "|---|---|---|---|---|---|"]
    for setup in [s for s in NAMES if s in runs]:
        rs = list(runs[setup].values())
        fg = jb = sd = 0
        gr = defaultdict(int)
        for r in rs:
            for g in r.get("gate_log") or []:
                fg += 1 if isinstance(g.get("gate"), int) and (g.get("errors") or g.get("lint_errors")) else 0
                jb += 1 if g.get("sent_back") else 0
            sd += 1 if r.get("soft_deadline_hit") else 0
            gl = RUNS / r["label"] / r["task"] / f"r{r['rep']}" / "guardrail.jsonl"
            if gl.exists():
                for line in gl.read_text().splitlines():
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    k = e.get("kind", "?")
                    if k == "finish-gate" and (e.get("errors") or e.get("lint_errors")):
                        fg += 1
                    elif k == "judge" and e.get("sent_back"):
                        jb += 1
                    elif k not in ("finish-gate", "judge"):
                        gr[k] += 1
        mem = [((r.get("memory") or {}).get("mem_free_min_pct")) for r in rs if (r.get("memory") or {}).get("mem_free_min_pct") is not None]
        out.append(f"| {NAMES[setup]} | {fg} | {jb} | {sd} | {dict(gr) or '-'} | {min(mem) if mem else '?'}% |")
    return out


def main():
    prefix = sys.argv[1] if len(sys.argv) > 1 else "n2"
    runs = load(prefix)
    md = [f"# Night v4 comparison ({prefix})", "",
          "Coding tasks t01-t10 are scored by hidden tests the agent never sees. Solved = every hidden test passes and the "
          "typecheck is clean. QA tasks t11-t12 are graded separately against their rubric.", "",
          "## All setups", *headline(runs), "",
          "## Harness: OpenCode vs Hermes on the same model (Qwen3.5 9B), every round", *head_to_head(runs, "oc-q9b", "h-q9b"), "",
          "## Models on OpenCode (round 1)", *models(runs, ["oc-q9b", "oc-qwen3-14b"]), "",
          "## What the harness did", *mechanics(runs), ""]
    text = "\n".join(md)
    (RUNS / f"{prefix}_comparison.md").write_text(text)
    print(text)


if __name__ == "__main__":
    main()
