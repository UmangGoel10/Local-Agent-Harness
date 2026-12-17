"""Does the typed judge know a finished diff from an unfinished one? Offline check on recorded v1 runs.
For every scored coding run: the judge sees only the task text and the agent's diff (never the hidden tests), and we
compare its P(yes) with the hidden-test outcome. Prints AUC and the accept/escalate table for a few thresholds.
  python3 eval/tools/calibrate_judge.py [model] [--limit N]
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import judge  # noqa: E402

RUNS = Path(__file__).resolve().parents[1] / "runs"
TASKS = {t["id"]: t for t in json.loads((RUNS.parent / "tasks" / "tasks.json").read_text())["tasks"]}
model = next((a for a in sys.argv[1:] if not a.startswith("--") and not a.isdigit()), "qwen3.5:9b")
limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 10**6
out_path = RUNS / f"judge-calibration-{model.replace(':', '_')}.jsonl"
done = {json.loads(l)["run"] for l in out_path.read_text().splitlines()} if out_path.exists() else set()


def auc(pos, neg):
    if not pos or not neg:
        return float("nan")
    return sum((p > n) + 0.5 * (p == n) for p in pos for n in neg) / (len(pos) * len(neg))


rows = []
for res in sorted(RUNS.glob("*/t*/r*/result.json")):
    if "_invalid" in res.parts or res.parts[-4].startswith(("singleshot", "diag")):
        continue
    r = json.loads(res.read_text())
    task = TASKS.get(r.get("task"))
    if not task or task.get("readonly") or "hidden_total" not in r:
        continue
    run = str(res.parent.relative_to(RUNS))
    diff = (res.parent / "diff.patch").read_text() if (res.parent / "diff.patch").exists() else ""
    label = {"run": run, "task": task["id"], "solved": bool(r.get("solved")), "hidden_rate": r.get("hidden_rate", 0),
             "typecheck_ok": r.get("typecheck_ok")}
    if run in done:
        rows.append(json.loads(next(l for l in out_path.read_text().splitlines() if json.loads(l)["run"] == run)))
        continue
    if len(rows) >= limit:
        break
    t0 = time.monotonic()
    if not diff.strip():
        j = {"p_overall": 0.0, "p_min_req": 0.0, "per_requirement": [], "empty_diff": True}
    else:
        j = judge.review(model, task["prompt"], diff, per_requirement="--overall-only" not in sys.argv)
    row = {**label, **j, "seconds": round(time.monotonic() - t0, 1)}
    rows.append(row)
    with out_path.open("a") as f:
        f.write(json.dumps(row) + "\n")
    print(f"{run:55s} solved={row['solved']!s:5} hidden={row['hidden_rate']:.2f} p={row['p_overall']:.2f} "
          f"pmin={row['p_min_req']:.2f} {row['seconds']}s", flush=True)

nonempty = [x for x in rows if not x.get("empty_diff")]
print(f"\n{len(rows)} runs ({len(nonempty)} with a diff), judge={model}")
for key in ("p_overall", "p_min_req"):
    pos = [x[key] for x in nonempty if x["solved"]]
    neg = [x[key] for x in nonempty if not x["solved"]]
    full = [x[key] for x in nonempty if x["hidden_rate"] >= 0.999]
    part = [x[key] for x in nonempty if x["hidden_rate"] < 0.999]
    print(f"{key}: AUC solved-vs-not {auc(pos, neg):.3f} (n+={len(pos)}), AUC all-hidden-pass-vs-not {auc(full, part):.3f} (n+={len(full)})")
    if key == "p_min_req" and "--overall-only" in sys.argv:
        continue
    for lo, hi in ((0.3, 0.7), (0.5, 0.5), (0.2, 0.8)):
        acc = [x for x in nonempty if x[key] >= hi]
        esc = [x for x in nonempty if x[key] < lo]
        print(f"   accept p>={hi}: {len(acc)} runs, {sum(x['hidden_rate'] >= 0.999 for x in acc)} fully passing | "
              f"escalate p<{lo}: {len(esc)} runs, {sum(x['hidden_rate'] >= 0.999 for x in esc)} fully passing (wrongly sent back)")
