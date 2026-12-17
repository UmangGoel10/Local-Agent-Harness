"""Discard a run (keeps a copy under eval/runs/_invalid/) so night.sh re-runs it.

  python3 eval/tools/invalidate.py <label> <task-id> <rep> "<reason>"
"""
import json
import shutil
import sys
import time
from pathlib import Path

RUNS = Path(__file__).resolve().parents[1] / "runs"
label, task, rep, reason = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
src = RUNS / label / task / f"r{rep}"
if src.exists():
    dst = RUNS / "_invalid" / label / task / f"r{rep}-{time.strftime('%H%M%S')}"
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    (dst / "INVALID.txt").write_text(reason + "\n")
jl = RUNS / f"{label}.jsonl"
if jl.exists():
    keep = [l for l in jl.read_text().splitlines() if l.strip() and not (json.loads(l)["task"] == task and json.loads(l)["rep"] == rep)]
    jl.write_text("".join(l + "\n" for l in keep))
with (RUNS / "_invalid" / "log.txt").open("a") as f:
    f.write(f"{time.strftime('%H:%M')} {label} {task} r{rep}: {reason}\n")
print(f"invalidated {label} {task} r{rep}: {reason}")
