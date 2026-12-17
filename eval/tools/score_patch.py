"""Score a saved patch (e.g. stop1.patch: the repo when the agent first stopped) as if the run had ended there.
  python3 eval/tools/score_patch.py <run_dir> <patch-name>      -> prints hidden passed/total, typecheck, solved
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from scoring import drop_db, load_tasks, prepare_sandbox, score, sh  # noqa: E402

run_dir, name = Path(sys.argv[1]).resolve(), sys.argv[2]
task_id = run_dir.parts[-2]
task = next(t for t in load_tasks()["tasks"] if t["id"] == task_id)
tmp = Path(tempfile.mkdtemp(prefix="scorepatch-", dir="/Users/umanggoel/agent-eval/sandboxes"))
tag = f"sp_{abs(hash((str(run_dir), name))) % 10**8}"
try:
    work = tmp / "run"
    repo = prepare_sandbox(work, f"agent_{tag}", tmp / "repo")
    code, out, _ = sh(["git", "apply", "--binary", str(run_dir / name)], cwd=repo)
    if code != 0:
        raise SystemExit(f"git apply failed: {out[-400:]}")
    r = score(repo, task, work, tag)
    print(json.dumps({k: r.get(k) for k in ("hidden_passed", "hidden_total", "typecheck_ok", "type_errors", "solved")}))
finally:
    drop_db(f"agent_{tag}")
    shutil.rmtree(tmp, ignore_errors=True)
