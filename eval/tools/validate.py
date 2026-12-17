"""Prove every task is fair: hidden tests fail on the untouched app and pass on the reference solution.

  python3 eval/tools/validate.py [task-id ...]
"""
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scoring import EVAL, drop_db, load_tasks, prepare_sandbox, score, sh  # noqa: E402
from reference import APPLY  # noqa: E402

want = set(sys.argv[1:])
rows = []
for task in load_tasks()["tasks"]:
    if task.get("readonly") or (want and task["id"] not in want):
        continue
    out = {}
    for mode in ("baseline", "reference"):
        run_dir = EVAL / "runs" / "_validate" / f"{task['id']}-{mode}"
        tag = f"v_{task['id'][:3]}_{mode[:3]}"
        repo = prepare_sandbox(run_dir, f"agent_{tag}")
        try:
            if mode == "reference":
                APPLY[task["id"]](repo)
                if task["id"] == "t06-booking-feature":
                    pass  # schema push happens inside score()
            r = score(repo, task, run_dir, tag)
        finally:
            drop_db(f"agent_{tag}")
            shutil.rmtree(repo, ignore_errors=True)  # scores are kept; the ~600 MB sandbox is not
        out[mode] = r
        (run_dir / "score.json").write_text(json.dumps(r, indent=1, default=str))
    b, ref = out["baseline"], out["reference"]
    ok = (b["hidden_passed"] < b["hidden_total"]) and ref["solved"] and ref.get("lint_errors") == 0
    rows.append((task["id"], b["hidden_passed"], b["hidden_total"], ref["hidden_passed"], ref["hidden_total"],
                 ref["typecheck_ok"], ref.get("lint_errors"), ref.get("mutation_rate", "-"), "OK" if ok else "CHECK"))
    if not ok:
        fails = [t for t in ref.get("hidden_tests", []) if t["status"] != "passed"]
        print(f"!! {task['id']} reference problems: tsc={ref['typecheck_ok']} {ref.get('type_error_sample')} lint={ref.get('lint_errors')} "
              f"hidden_error={ref.get('hidden_error', '')[:300]}")
        for t in fails[:6]:
            print(f"   FAIL {t['name']}: {t['error'][:200]}")
    print(f"{task['id']:28} baseline {b['hidden_passed']}/{b['hidden_total']}  reference {ref['hidden_passed']}/{ref['hidden_total']} "
          f"tsc={ref['typecheck_ok']} lint={ref.get('lint_errors')} mut={ref.get('mutation_rate', '-')} -> {'OK' if ok else 'CHECK'}", flush=True)
