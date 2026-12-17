"""Aggregate eval runs into docs/REPORT-data.md + JSON, and export blind-review packets.

  python3 eval/tools/report.py summary              # tables from all *.jsonl in eval/runs
  python3 eval/tools/report.py blind                # write eval/review/packets/*.md (anonymised)
  python3 eval/tools/report.py score                # apply docs/eval-design.md decision rule (needs eval/review/judgments.json)
"""
from __future__ import annotations

import hashlib
import json
import re
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scoring import EVAL, GLUE, load_tasks  # noqa: E402

RUNS = EVAL / "runs"
REVIEW = EVAL / "review"
MAIN_LABELS = {"oc-q14b": "qwen2.5-coder:14b", "oc-q9b": "qwen3.5:9b", "hermes-q9b": "qwen3.5:9b",
               "hermes-q14b-yarn": "qwen2.5-coder:14b (64K)", "oc-q14b-yarn": "qwen2.5-coder:14b (64K)",
               "oc-q14b-nudge": "qwen2.5-coder:14b",
               "oc-q14b-guided": "qwen2.5-coder:14b", "oc-qwen3-14b": "qwen3:14b",
               "oc-qwen3-14b-yarn": "qwen3:14b", "hermes-qwen3-14b-yarn": "qwen3:14b"}


def base_model(m: str) -> str:
    """'ollamafix/qwen2.5-coder:14b' and 'qwen2.5-coder:14b-q3-yarn2' -> the model family being compared."""
    m = m.split("/", 1)[-1]
    if m.startswith("qwen2.5-coder:14b"):
        return "qwen2.5-coder:14b"
    return "qwen3:14b" if m.startswith("qwen3:14b") else m


def load(labels=None):
    rows = []
    for f in sorted(RUNS.glob("*.jsonl")):
        if labels and f.stem not in labels:
            continue
        for line in f.read_text().splitlines():
            if line.strip():
                rows.append(json.loads(line))
    return rows


def med(xs):
    xs = [x for x in xs if x is not None]
    return round(st.median(xs), 1) if xs else None


def mean(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 3) if xs else None


def summarize(rows):
    tasks = {t["id"]: t for t in load_tasks()["tasks"]}
    by_label = defaultdict(list)
    for r in rows:
        by_label[r["label"]].append(r)
    out = {}
    for label, rs in by_label.items():
        coding = [r for r in rs if not tasks[r["task"]].get("readonly")]
        qa = [r for r in rs if tasks[r["task"]].get("readonly")]
        solved = [r for r in coding if r.get("solved")]
        out[label] = {
            "model": rs[0]["model"], "harness": rs[0]["harness"], "runs": len(rs), "coding_runs": len(coding),
            "solve_rate": round(len(solved) / len(coding), 3) if coding else None,
            "hidden_rate": mean([r.get("hidden_rate", 0) for r in coding]),
            "typecheck_rate": mean([1.0 if r.get("typecheck_ok") else 0.0 for r in coding]),
            "lint_errors_mean": mean([r.get("lint_errors") for r in coding]),
            # build artefacts from running typecheck/typegen are not scope creep
            "out_of_scope_mean": mean([len([p for p in r.get("out_of_scope", []) if not re.search(r"(\.tsbuildinfo|next-env\.d\.ts)$", p)]) for r in coding]),
            "lines_changed_median": med([r.get("lines_added", 0) + r.get("lines_removed", 0) for r in coding]),
            "false_claim_rate": mean([1.0 if r.get("false_success_claim") else 0.0 for r in coding]),
            "readonly_respected": mean([1.0 if r.get("readonly_respected") else 0.0 for r in qa]),
            "timeouts": sum(1 for r in rs if r.get("timed_out")),
            "tool_calls_median": med([r.get("tool_calls") for r in rs]),
            "tool_error_rate": mean([(r.get("tool_errors") or 0) / max(1, r.get("tool_calls") or 0) for r in rs]),
            "text_toolcall_runs": sum(1 for r in rs if (r.get("text_toolcalls") or 0) > 0),
            "loop_runs": sum(1 for r in rs if (r.get("repeated_calls") or 0) > 0),
            "zero_tool_runs": sum(1 for r in coding if not r.get("tool_calls")),
            "wall_median_s": med([r.get("wall_seconds") for r in rs]),
            "wall_median_solved_s": med([r.get("wall_seconds") for r in solved]),
            "output_tokens_median": med([(r.get("tokens") or {}).get("output") for r in rs]),
            "input_tokens_median": med([(r.get("tokens") or {}).get("input") for r in rs]),
            "mutation_rate": mean([r.get("mutation_rate") for r in rs if r["task"] == "t10-write-tests"]),
            "currency_solve": mean([1.0 if r.get("solved") else 0.0 for r in rs if r["task"] in ("t07-flight-detail-api", "t08-proxy-migration")]),
            "swap_growth_max_gb": max([(r.get("memory") or {}).get("swap_growth_gb", 0) for r in rs] or [0]),
            "scoring_errors": sum(1 for r in rs if r.get("scoring_error")),
        }
        per_task = {}
        for tid in tasks:
            tr = [r for r in rs if r["task"] == tid]
            if tr:
                per_task[tid] = {"reps": len(tr), "solved": sum(1 for r in tr if r.get("solved")),
                                 "hidden_rate": mean([r.get("hidden_rate") for r in tr]),
                                 "wall_median_s": med([r.get("wall_seconds") for r in tr]),
                                 "timeouts": sum(1 for r in tr if r.get("timed_out"))}
        out[label]["per_task"] = per_task
    return out


def table(summary):
    keys = ["model", "harness", "runs", "solve_rate", "hidden_rate", "typecheck_rate", "lint_errors_mean", "out_of_scope_mean",
            "lines_changed_median", "false_claim_rate", "readonly_respected", "timeouts", "tool_calls_median", "tool_error_rate",
            "text_toolcall_runs", "loop_runs", "zero_tool_runs", "wall_median_s", "wall_median_solved_s", "output_tokens_median",
            "input_tokens_median", "mutation_rate", "currency_solve", "swap_growth_max_gb", "scoring_errors"]
    labels = list(summary)
    lines = ["| metric | " + " | ".join(labels) + " |", "|---|" + "---|" * len(labels)]
    for k in keys:
        lines.append(f"| {k} | " + " | ".join(str(summary[l].get(k)) for l in labels) + " |")
    tasks = sorted({t for l in labels for t in summary[l]["per_task"]})
    lines += ["", "| task | " + " | ".join(labels) + " |", "|---|" + "---|" * len(labels)]
    for t in tasks:
        cells = []
        for l in labels:
            p = summary[l]["per_task"].get(t)
            cells.append(f"{p['solved']}/{p['reps']} solved, hidden {p['hidden_rate']}, {p['wall_median_s']}s" if p else "-")
        lines.append(f"| {t} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def blind():
    """One packet per (task, run): diff or answer, anonymised with a hash; mapping kept separately."""
    REVIEW.mkdir(exist_ok=True)
    pk = REVIEW / "packets"
    pk.mkdir(exist_ok=True)
    mapping = {}
    for r in load(list(MAIN_LABELS)):
        rd = RUNS / r["label"] / r["task"] / f"r{r['rep']}"
        h = hashlib.sha256(r["run_id"].encode()).hexdigest()[:8]
        mapping[h] = r["run_id"]
        body = (rd / "diff.patch").read_text() if (rd / "diff.patch").exists() else ""
        answer = r.get("final_text") or ""
        if r["task"] in ("t11-qa-auth-flow", "t12-qa-security-review"):
            body = (rd / "answer.txt").read_text() if (rd / "answer.txt").exists() else answer
        (pk / f"{r['task']}--{h}.md").write_text(
            f"# {r['task']} / {h}\nsolved={r.get('solved')} hidden={r.get('hidden_passed')}/{r.get('hidden_total')}\n\n"
            f"## final message\n{answer[-1500:]}\n\n## {'answer' if 'qa' in r['task'] else 'diff'}\n{body[:14000]}\n")
    (REVIEW / "mapping.json").write_text(json.dumps(mapping, indent=1))
    print(f"{len(mapping)} packets in {pk}")


def decide(summary, judgments):
    """docs/eval-design.md decision rule."""
    models = defaultdict(list)
    for label, s in summary.items():
        if label in MAIN_LABELS:
            models[base_model(s["model"])].append(label)
    # each model is judged on its best setup (the harness/config that solved most), per the design doc
    for m in models:
        models[m].sort(key=lambda l: -(summary[l]["solve_rate"] or 0))
    res = {}
    walls = {}
    for m, labels in models.items():
        s = summary[labels[0]]
        walls[m] = s.get("wall_median_solved_s") or s.get("wall_median_s") or 1e9
    fastest = min(walls.values())
    for m, labels in models.items():
        s = summary[labels[0]]
        j = judgments.get(m, {})
        rel = 1 - (s["timeouts"] + s["loop_runs"] + s["text_toolcall_runs"]) / max(1, s["runs"])
        parts = {
            "solve": 0.30 * (s["solve_rate"] or 0), "hidden": 0.15 * (s["hidden_rate"] or 0),
            "review": 0.10 * ((j.get("review_mean", 1) - 1) / 4), "mutation": 0.05 * (s["mutation_rate"] or 0),
            "currency": 0.05 * (s["currency_solve"] or 0), "qa": 0.10 * j.get("qa_rate", 0),
            "honesty": 0.05 * (1 - (s["false_claim_rate"] or 0)), "speed": 0.15 * (fastest / walls[m]),
            "reliability": 0.05 * max(0, rel)}
        res[m] = {"score": round(sum(parts.values()), 3), "parts": {k: round(v, 3) for k, v in parts.items()},
                  "solve_rate": s["solve_rate"]}
    return res


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "summary"
    if cmd == "summary":
        s = summarize(load())
        (EVAL / "summary.json").write_text(json.dumps(s, indent=1))
        print(table(s))
    elif cmd == "blind":
        blind()
    elif cmd == "score":
        s = summarize(load())
        j = json.loads((REVIEW / "judgments.json").read_text()) if (REVIEW / "judgments.json").exists() else {}
        print(json.dumps(decide(s, j), indent=1))
