"""Re-parse finished Hermes runs from Hermes's own session DB (issue V3). Metadata only: tool counts, errors, tokens,
final text and the success claim. Hidden-test scores are not touched.

Hermes's stream emits only `init` for a `--continue` turn and loses its final `result` (tokens) when the runner stops
it at the soft deadline, so runs made before 02:30 on 2026-12-02 undercount every resumed turn. Its stream `input`
tokens also include cache reads, unlike OpenCode's (compare_v4 adds the two), so token totals were not comparable.

  python3 eval/tools/reparse_hermes.py n2-h-q9b [more labels...]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.argv, labels = sys.argv[:1], sys.argv[1:]
import run_eval as R  # noqa: E402

READONLY = {t["id"] for t in R.load_tasks()["tasks"] if t.get("readonly")}
KEYS = ("steps", "tool_calls", "tool_errors", "tools_used", "event_types", "tokens", "repeated_calls", "harness_error",
        "text_toolcalls", "final_text")

for label in labels:
    for res in sorted((R.EVAL / "runs" / label).glob("t*/r*/result.json")):
        d = res.parent
        ev = R.hermes_session_events(d)
        if not ev:
            print(f"{d}: no state.db, left as is")
            continue
        r = json.loads(res.read_text())
        before = {k: r.get(k) for k in ("tool_calls", "tool_errors", "tokens", "claims_success")}
        p = R.parse_hermes(ev)
        (d / "events_db.jsonl").write_text(ev)
        r.update({k: p[k] for k in KEYS})
        r["event_source"] = "state.db"
        r["reparsed"] = "2026-12-02 from hermes_home/state.db (V3)"
        if r["task"] not in READONLY:
            r["claims_success"] = bool(R.CLAIM.search(r.get("final_text", "") or ""))
            r["false_success_claim"] = r["claims_success"] and not r.get("solved", False)
        res.write_text(json.dumps(r, indent=1, default=str))
        after = {k: r.get(k) for k in before}
        print(f"{d.relative_to(R.EVAL / 'runs')}: {before} -> {after}")
