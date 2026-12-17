"""Everything needed to explain one task's runs: outcome, failing hidden tests (with their errors), the full tool
timeline with every error, guardrail interventions, gates and judge, final answer, harness warnings, memory.

  python3 eval/tools/triage.py <task> [prefix=n2] [--rep N] [--setup oc-q9b] [--full]

Used at every review stop of night_v4_step.sh; findings go to docs/night-v4-observations.md.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

RUNS = Path(__file__).resolve().parents[1] / "runs"
BENIGN = re.compile(r"Nous|No messaging platforms|nous_auth|hermes auth|Title generation failed|structured output is unavailable"
                    r"|Auxiliary|resolve_provider_client")


def short(x, n=110):
    s = x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)
    s = re.sub(r"/Users/umanggoel/agent-eval/sandboxes/[^/]+/repo/", "", s)
    return (s[:n] + "…") if len(s) > n else s


def oc_timeline(run_dir: Path, full: bool):
    t0, out = None, []
    for line in (run_dir / "events.jsonl").read_text(errors="replace").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        p, ts = e.get("part") or {}, e.get("timestamp")
        if ts and t0 is None:
            t0 = ts
        at = f"{(ts - t0) / 1000:6.0f}s" if ts and t0 else "      "
        if p.get("type") == "tool":
            st = p.get("state") or {}
            ok = st.get("status") == "completed"
            res = st.get("output") if ok else (st.get("error") or st.get("output") or "")
            if ok and not full:
                out.append(f"{at} {p.get('tool'):6s} ok   {short(st.get('input'), 90)}")
            else:
                out.append(f"{at} {p.get('tool'):6s} {'ok ' if ok else 'ERR'}  {short(st.get('input'), 90)}\n{'':14s}-> {short(res, 300 if not ok else 160)}")
        elif p.get("type") == "text" and p.get("text", "").strip():
            out.append(f"{at} TEXT  {short(p['text'], 200 if not full else 1200)}")
    return out


def hermes_timeline(run_dir: Path, full: bool):
    t0, out, names = None, [], {}
    src = run_dir / "events_db.jsonl"  # Hermes's session DB: complete, unlike its stream on resumed turns (V3)
    for line in (src if src.exists() else run_dir / "events.jsonl").read_text(errors="replace").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        ts = e.get("timestamp")
        if ts and t0 is None:
            t0 = ts
        at = f"{(ts - t0) / 1000:6.0f}s" if ts and t0 else "      "
        if e.get("type") == "tool_use":
            names[e.get("tool_call_id")] = (at, e.get("name"), e.get("input"))
        elif e.get("type") == "tool_result":
            at0, name, inp = names.get(e.get("tool_call_id"), (at, e.get("name"), {}))
            o = str(e.get("output", ""))
            try:  # Hermes may append <diagnostics> after the JSON
                d = json.JSONDecoder().raw_decode(o.lstrip())[0]
                err = (d.get("error") or (f"exit {d.get('exit_code')}: {d.get('output', '')}" if d.get("exit_code") not in (None, 0) else None)) if isinstance(d, dict) else None
            except ValueError:
                err = o if re.match(r"\s*error", o[:40], re.I) else None
            if err or full:
                out.append(f"{at0} {name:10s} {'ERR' if err else 'ok '}  {short(inp, 90)}\n{'':14s}-> {short(err or o, 300)}")
            else:
                out.append(f"{at0} {name:10s} ok   {short(inp, 90)}")
        elif e.get("type") == "result":
            out.append(f"{at} RESULT {short(e.get('text') or '', 300)} error={e.get('error')}")
    return out


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("task")
    ap.add_argument("prefix", nargs="?", default="n2")
    ap.add_argument("--rep", default="1")
    ap.add_argument("--setup", default=None)
    ap.add_argument("--full", action="store_true")
    o = ap.parse_args()
    task, prefix, rep, only, full = o.task, o.prefix, o.rep, o.setup, o.full
    task_dir = next((d for d in RUNS.glob(f"{prefix}-*/{task}*")), None)
    task_id = task_dir.name if task_dir else task
    for run_dir in sorted(RUNS.glob(f"{prefix}-*/{task_id}/r{rep}")):
        label = run_dir.parts[-3]
        if only and not label.endswith(only):
            continue
        rf = run_dir / "result.json"
        print("=" * 110)
        if not rf.exists():
            print(f"{label}: no result.json (running, aborted or superseded)", *(p.name for p in run_dir.iterdir()))
            continue
        r = json.loads(rf.read_text())
        print(f"{label} {task_id} r{rep}: hidden {r.get('hidden_passed')}/{r.get('hidden_total')} solved={r.get('solved')} "
              f"typecheck={r.get('typecheck_ok')} type_errors={r.get('type_errors')} lint={r.get('lint_errors')} "
              f"wall={r['wall_seconds']}s timeout={r['timed_out']} steps={r.get('steps')} tool_errors={r.get('tool_errors')} "
              f"files={r.get('files_changed')} out_of_scope={r.get('out_of_scope')} free_min={(r.get('memory') or {}).get('mem_free_min_pct')}%")
        fails = [t for t in r.get("hidden_tests") or [] if t.get("status") != "passed"]
        for t in fails:
            print(f"   FAIL {t['name']}\n        {short(t.get('error', ''), 260)}")
        if r.get("type_error_sample"):
            print("   type errors:", short(r["type_error_sample"], 400))
        if r.get("gate_log"):
            print("   gates:", short(r["gate_log"], 600))
        g = run_dir / "guardrail.jsonl"
        if g.exists():
            for line in g.read_text().splitlines():
                print("   guardrail:", short(line, 240))
        print("   --- timeline")
        tl = oc_timeline(run_dir, full) if r.get("harness") == "opencode" else hermes_timeline(run_dir, full)
        print("\n".join("   " + x for x in tl))
        print("   --- final answer:", short(r.get("final_text") or "", 500 if not full else 4000))
        print(f"   claims_success={r.get('claims_success')} false_claim={r.get('false_success_claim')} fixture_contaminated={r.get('fixture_contaminated')} scoring_error={r.get('scoring_error')}")
        warn = []
        err_txt = (run_dir / "stderr.txt").read_text(errors="replace") if (run_dir / "stderr.txt").exists() else ""
        warn += [l for l in err_txt.splitlines() if re.search(r"error|Error|ERR|exception|Traceback", l) and not BENIGN.search(l)][:8]
        hl = run_dir / "hermes_home" / "logs" / "errors.log"
        if hl.exists():
            warn += [l for l in hl.read_text(errors="replace").splitlines() if not BENIGN.search(l)][:8]
        for w in warn:
            print("   harness warning:", short(w, 240))


if __name__ == "__main__":
    main()
