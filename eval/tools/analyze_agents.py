"""Behavioural diagnosis across runs: how each setup actually worked the task (from events, not scores)."""
import collections
import json
import re
import statistics as st
from pathlib import Path

RUNS = Path(__file__).resolve().parents[1] / "runs"
LABELS = ["oc-q9b", "hermes-q9b", "oc-q14b", "oc-q14b-nudge", "oc-q14b-yarn", "hermes-q14b-yarn"]
READ_TOOLS = {"read", "read_file", "glob", "grep", "search_files"}
EDIT_TOOLS = {"edit", "write", "patch"}


def opencode_calls(events):
    calls = []
    for line in events.splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        p = e.get("part") or {}
        if p.get("type") == "tool":
            st_ = p.get("state") or {}
            if st_.get("status") in ("completed", "error"):
                calls.append((p.get("tool"), st_.get("input") or {}, st_.get("status"), str(st_.get("error") or "")))
    return calls


def hermes_calls(events):
    calls, pending = [], {}
    for line in events.splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if e.get("type") == "tool_use":
            pending[e.get("tool_call_id")] = (e.get("name"), e.get("input") or {})
        elif e.get("type") == "tool_result":
            name, inp = pending.pop(e.get("tool_call_id"), (e.get("name"), {}))
            out = str(e.get("output", ""))
            err = bool(re.match(r'\s*\{?"?error|.*"error":\s*"', out[:200]))
            calls.append((name, inp, "error" if err else "completed", out[:200] if err else ""))
    return calls


def norm(tool):
    return {"read_file": "read", "search_files": "grep", "patch": "edit", "write_file": "write", "terminal": "shell"}.get(tool, tool)


def ending(text):
    t = (text or "").strip().lower()
    if not t:
        return "no final text"
    if re.search(r"\?\s*$|please (provide|let me know|share|clarify)|could you", t):
        return "asks user"
    if re.search(r"\b(i will|i'll|let me|here's (a|the) plan|steps i will|next,? i)\b", t[:400]) and not re.search(r"\b(updated|changed|modified|fixed|added|implemented)\b", t):
        return "plan only"
    if re.search(r"\b(updated|changed|modified|fixed|added|implemented|created|refactored|migrated)\b", t):
        return "claims change"
    return "other"


rows = collections.defaultdict(list)
for label in LABELS:
    for res in sorted((RUNS / label).glob("*/r*/result.json")):
        r = json.loads(res.read_text())
        ev = (res.parent / "events.jsonl").read_text() if (res.parent / "events.jsonl").exists() else ""
        calls = hermes_calls(ev) if r["harness"] == "hermes" else opencode_calls(ev)
        names = [norm(c[0]) for c in calls]
        first_edit = next((i for i, n in enumerate(names) if n in EDIT_TOOLS), None)
        read_files = {str(c[1].get("path") or c[1].get("filePath") or "") for c in calls if norm(c[0]) == "read"}
        edited = [str(c[1].get("path") or c[1].get("filePath") or "") for c in calls if norm(c[0]) in EDIT_TOOLS]
        blind_edits = sum(1 for p in edited if p and not any(p.endswith(x.split("/")[-1]) for x in read_files if x))
        errs = [c[3] for c in calls if c[2] == "error"]
        cats = collections.Counter()
        for e in errs:
            el = e.lower()
            cats["oldString not found" if "could not find oldstring" in el or "not found in" in el and "oldstring" in el else
                 "file not found" if "not found" in el or "no such file" in el else
                 "identical edit" if "identical" in el else "other"] += 1
        rows[label].append({
            "task": r["task"], "hidden": r.get("hidden_rate", 0), "solved": r.get("solved"), "tools": len(calls),
            "reads_before_first_edit": sum(1 for n in names[:first_edit] if n in READ_TOOLS) if first_edit is not None else None,
            "edits": len(edited), "blind_edits": blind_edits, "errors": len(errs), "err_cats": cats,
            "files_changed": [f for f in r.get("files_changed", []) if not f.endswith(".tsbuildinfo")],
            "ending": ending(r.get("final_text")), "nudges": r.get("nudges", 0), "timed_out": r.get("timed_out"),
            "steps": r.get("steps"), "input_tokens": (r.get("tokens") or {}).get("input"),
        })

print(f"{'setup':18} {'runs':>4} {'tools/run':>9} {'err%':>5} {'0-tool':>6} {'no-edit':>7} {'blind-edit%':>11} {'reads<edit':>10}  endings")
for label in LABELS:
    rs = [x for x in rows[label] if not x["task"].startswith(("t11", "t12"))]
    if not rs:
        continue
    tools = [x["tools"] for x in rs]
    err = sum(x["errors"] for x in rs) / max(1, sum(tools))
    edits = sum(x["edits"] for x in rs)
    blind = sum(x["blind_edits"] for x in rs) / max(1, edits)
    rbe = [x["reads_before_first_edit"] for x in rs if x["reads_before_first_edit"] is not None]
    ends = collections.Counter(x["ending"] for x in rs)
    print(f"{label:18} {len(rs):>4} {st.median(tools):>9} {err:>5.0%} {sum(1 for t in tools if t == 0):>6} "
          f"{sum(1 for x in rs if not x['files_changed']):>7} {blind:>11.0%} {st.median(rbe) if rbe else '-':>10}  {dict(ends)}")
print()
for label in LABELS:
    c = collections.Counter()
    for x in rows[label]:
        c.update(x["err_cats"])
    print(f"{label:18} tool error types: {dict(c)}")
repairs = (RUNS / "toolfix.log").read_text().splitlines() if (RUNS / "toolfix.log").exists() else []
print(f"\nrepair proxy: {len(repairs)} replies repaired (14B wrote tool calls as text)")
