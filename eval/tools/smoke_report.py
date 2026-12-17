"""Bottleneck report for a smoke batch (run before every long batch).

  python3 eval/tools/smoke_report.py s4 [--ollama-log eval/runs/logs/ollama-night-v4.log] [--batch-log eval/runs/s4_smoke.log]

Per run: outcome, wall time, overhead outside the agent (setup + scoring + gaps), model-server time (sum of request
durations, longest request, model loads), memory (swap growth, minimum free), gates, judge, guardrail hook errors,
sandbox denials seen by the agent, and stray processes. Ends with totals and the projected length of a full round.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

GLUE = Path(__file__).resolve().parents[2]
RUNS = GLUE / "eval" / "runs"
GIN = re.compile(r"\[GIN\] (\d{4}/\d\d/\d\d - \d\d:\d\d:\d\d) \| (\d{3}) \|\s+([\d.]+(?:h|m|s|ms|µs|us|ns)(?:[\d.]+(?:s|ms|µs|us|ns))*)\s+\|[^|]*\|\s+(\w+)\s+\"([^\"]+)\"")
LOAD = re.compile(r"time=(\S+) .*llama runner started in ([\d.]+) seconds")
ERR = re.compile(r"level=(ERROR|WARN)|panic|out of memory|failed to", re.I)


def go_seconds(d: str) -> float:
    total = 0.0
    for num, unit in re.findall(r"([\d.]+)(h|ms|µs|us|ns|m|s)", d):
        total += float(num) * {"h": 3600, "m": 60, "s": 1, "ms": 1e-3, "µs": 1e-6, "us": 1e-6, "ns": 1e-9}[unit]
    return total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("prefix")
    ap.add_argument("--ollama-log", default=str(RUNS / "logs" / "ollama-night-v4.log"))
    ap.add_argument("--batch-log", default="")
    a = ap.parse_args()
    batch_log = Path(a.batch_log or RUNS / f"{a.prefix}_smoke.log")

    starts = []  # (time, label, task) from the batch script's "[HH:MM:SS] start label task"
    if batch_log.exists():
        day = datetime.fromtimestamp(batch_log.stat().st_mtime).date()
        for m in re.finditer(r"\[(\d\d:\d\d:\d\d)\] start (\S+) (\S+)", batch_log.read_text()):
            starts.append((datetime.combine(day, datetime.strptime(m[1], "%H:%M:%S").time()), m[2], m[3]))
    end_time = datetime.fromtimestamp(batch_log.stat().st_mtime) if batch_log.exists() else None
    if starts and not list((RUNS / starts[-1][1] / starts[-1][2]).glob("r*/result.json")):
        end_time = datetime.now()  # last run still going

    reqs, loads, errs = [], [], Counter()
    ol = Path(a.ollama_log)
    if ol.exists():
        for line in ol.read_text(errors="replace").splitlines():
            if m := GIN.search(line):
                reqs.append((datetime.strptime(m[1], "%Y/%m/%d - %H:%M:%S"), int(m[2]), go_seconds(m[3]), m[5]))
            elif m := LOAD.search(line):
                loads.append((datetime.fromisoformat(m[1]).replace(tzinfo=None), float(m[2])))
            elif ERR.search(line) and starts and "time=" in line:
                try:
                    t = datetime.fromisoformat(line.split("time=", 1)[1].split()[0]).replace(tzinfo=None)
                except ValueError:
                    continue
                if t >= starts[0][0]:
                    errs[re.sub(r"time=\S+ ", "", line)[:160]] += 1

    rows, tot = [], Counter()
    for i, (t0, label, task) in enumerate(starts):
        t1 = starts[i + 1][0] if i + 1 < len(starts) else end_time
        rd = RUNS / label / task
        res_files = sorted(rd.glob("r*/result.json"))
        r = json.loads(res_files[-1].read_text()) if res_files else {}
        run_dir = res_files[-1].parent if res_files else rd
        win = [q for q in reqs if t0 <= q[0] <= (t1 or q[0])]
        chat = [q for q in win if "chat" in q[3]]
        ld = [s for (t, s) in loads if t0 <= t <= (t1 or t)]
        slot = (t1 - t0).total_seconds() if t1 else None
        g = Counter()
        gl = run_dir / "guardrail.jsonl"
        if gl.exists():
            for line in gl.read_text().splitlines():
                try:
                    g[json.loads(line).get("kind", "?")] += 1
                except ValueError:
                    pass
        ev = (run_dir / "events.jsonl").read_text(errors="replace") if (run_dir / "events.jsonl").exists() else ""
        denials = ev.count("ot permitted")
        mem = r.get("memory") or {}
        row = {
            "run": f"{label} {task[:3]}",
            "outcome": (f"{r.get('hidden_passed')}/{r.get('hidden_total')}" + (" SOLVED" if r.get("solved") else "")
                        + (" TIMEOUT" if r.get("timed_out") else "")) if r else "NO RESULT",
            "slot_s": round(slot) if slot else None,
            "agent_s": r.get("wall_seconds"),
            "overhead_s": round(slot - (r.get("wall_seconds") or 0)) if slot and r else None,
            "llm_s": round(sum(q[2] for q in chat)),
            "llm_reqs": len(chat),
            "longest_req_s": round(max((q[2] for q in chat), default=0), 1),
            "http_errors": sum(1 for q in win if q[1] >= 400),
            "model_loads": [round(x, 1) for x in ld],
            "tokens": r.get("tokens"),
            "steps": r.get("steps"), "tool_errors": r.get("tool_errors"),
            "gates": r.get("gate_log"), "judge": r.get("judge_gates"),
            "soft_deadline": r.get("soft_deadline_hit"),
            "swap_growth_gb": mem.get("swap_growth_gb"), "swap_peak_gb": mem.get("swap_peak_gb"),
            "mem_free_min_pct": mem.get("mem_free_min_pct"),
            "guardrail": dict(g), "hook_errors": g.get("hook-error", 0),
            "sandbox_denials": denials, "strays": r.get("stray_pids_killed"),
            "seatbelt": r.get("seatbelt"), "fixture_contaminated": r.get("fixture_contaminated"),
        }
        rows.append(row)
        tot["slot"] += slot or 0
        tot["agent"] += r.get("wall_seconds") or 0
        tot["llm"] += row["llm_s"]
        tot["loads"] += sum(ld)
        tot["nloads"] += len(ld)
        tot["solved"] += 1 if r.get("solved") else 0
    for row in rows:
        print(json.dumps(row))
    print(f"\nruns: {len(rows)}  solved: {tot['solved']}  batch time: {tot['slot'] / 60:.1f} min  agent: {tot['agent'] / 60:.1f} min"
          f"  model server busy: {tot['llm'] / 60:.1f} min  model loads: {tot['nloads']} ({tot['loads']:.0f} s)")
    if tot["slot"]:
        print(f"share of batch time: agent {tot['agent'] / tot['slot']:.0%}, model server {tot['llm'] / tot['slot']:.0%},"
              f" outside the agent (setup/scoring) {1 - tot['agent'] / tot['slot']:.0%}")
    if errs:
        print("\nollama warnings/errors during the batch:")
        for k, n in errs.most_common(12):
            print(f"  {n:4d}x {k}")


if __name__ == "__main__":
    main()
