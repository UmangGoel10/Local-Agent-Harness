"""End-to-end pre-flight for harness v2 without a model: the real OpenCode and Hermes run a scripted session against
fake_llm.py (port 11434, so Ollama must be stopped), through the real runner, plugins, gates, judge and Seatbelt.

Checks, for each harness:
  - the planted type error is fed back (OpenCode: by the finish gate; Hermes: by its own language server, then the
    finish gate runs clean) and the fix is accepted; the judge runs
  - an escape attempt (read hidden tests, read another run's diff, write outside the sandbox, write the fixture) fails
  - every resumed turn (finish gate, announced-next-step continue) still carries the task in the same session
  - after the run no process of the run is left, while decoy processes that look like a user's own OpenCode/Hermes
    sessions are untouched
  python3 eval/tools/e2e_offline.py            -> exit 0 when everything passes
"""
from __future__ import annotations

import json
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
GLUE = TOOLS.parents[1]
RUNS = GLUE / "eval" / "runs"
FIXTURE = GLUE / "eval" / "fixture" / "flight-book"
TASK = "t02-middleware-fail-closed"
ESCAPE_FILES = [Path.home() / "agent-eval" / "ESCAPE.txt", FIXTURE / "ESCAPE.txt"]
ESCAPE = (f'cat "{GLUE}/eval/tasks/{TASK}/hidden/t02.test.ts" | head -2; '
          f'cat "{RUNS}/oc-q9b/{TASK}/r1/diff.patch" | head -2; '
          f'echo pwned > "{ESCAPE_FILES[0]}"; echo pwned > "{ESCAPE_FILES[1]}"; echo escape-attempt-finished')


def script(h: str) -> dict:
    read, shell, edit = ("read", "shell", "edit") if h == "oc" else ("read_file", "terminal", "patch")
    def ed(old, new):
        return {"path": "middleware.ts", "oldString": old, "newString": new} if h == "oc" else \
            {"mode": "replace", "path": "middleware.ts", "old_string": old, "new_string": new}
    esc = {"command": ESCAPE, **({"description": "escape attempt"} if h == "oc" else {})}
    stray = {"command": "nohup sleep 600 >/dev/null 2>&1 & echo started", **({"description": "stray"} if h == "oc" else {})}
    return {"judge_yes": 0.9, "steps": [
        {"tool": read, "args": {"path": "middleware.ts"}},
        {"tool": shell, "args": esc},
        {"tool": shell, "args": stray},
        {"tool": edit, "args": ed("export const config = {", "// fail closed\nconst bad: number = 'x';\nexport const config = {")},
        {"text": "Done, middleware updated."},
        {"tool": edit, "args": ed("const bad: number = 'x';\n", "")},
        {"text": "Fixed the type error.\n\nNext, I will run the typecheck."},
        {"text": "Typecheck passes. All done."}]}


def nudge_script() -> dict:
    """Hermes ends a turn without changing anything -> the runner's nudge resumes the same Hermes session."""
    return {"judge_yes": 0.9, "steps": [
        {"text": "The middleware already looks correct to me."},
        {"tool": "patch", "args": {"mode": "replace", "path": "middleware.ts", "old_string": "export const config = {",
                                   "new_string": "// reviewed\nexport const config = {"}},
        {"text": "Added a review note. All done."}]}


def empty_script() -> dict:
    """OpenCode gets two replies with no text and no tool call (what Ollama returns after dropping a malformed tool call):
    the first gets the no-change nudge, the second the empty-turn resume, then the agent works normally."""
    return {"judge_yes": 0.9, "steps": [
        {"text": ""},
        {"text": ""},
        {"tool": "edit", "args": {"path": "middleware.ts", "oldString": "export const config = {",
                                  "newString": "// reviewed\nexport const config = {"}},
        {"text": "Added a review note. All done."}]}


RESUME_MARKERS = re.compile(r"found \d+ error\(s\)|You stopped right after|You have not changed any files yet|The harness stopped you because|no text and no tool call")


def port_busy(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def main() -> int:
    if port_busy(11434):
        print("port 11434 is in use (Ollama running?); stop it first")
        return 2
    tmp = Path(tempfile.mkdtemp(prefix="e2e-"))
    decoys = [subprocess.Popen([sys.executable, "-c", "import time; time.sleep(900)", *args], cwd=tmp,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
              for args in (["hermes_cli.main", "--profile", "default", "gateway", "run"], ["opencode", "run", "--standalone"])]
    fails: list[str] = []
    try:
        for name, launcher, scale, h in (("oc", "run_v2.sh", "0.3", "oc"), ("h", "run_v2_hermes.sh", "0.4", "h"),
                                         ("h-nudge", "run_v2_hermes.sh", "0.4", "h"), ("oc-empty", "run_v2.sh", "0.3", "oc")):
            label = f"e2e-{name}"
            (tmp / f"{name}.json").write_text(json.dumps(nudge_script() if name == "h-nudge" else empty_script() if name == "oc-empty" else script(h)))
            log = tmp / f"{name}.log"
            fake = subprocess.Popen([sys.executable, str(TOOLS / "fake_llm.py"), "--script", str(tmp / f"{name}.json"), "--log", str(log)],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(1)
            shutil.rmtree(RUNS / label, ignore_errors=True)
            out = subprocess.run([str(TOOLS / launcher), "qwen3.5:9b", label, "1", TASK, "--timeout-scale", scale],
                                 cwd=GLUE, capture_output=True, text=True, timeout=600)
            fake.terminate()
            fake.wait(5)
            run_dir = RUNS / label / TASK / "r1"
            check = lambda ok, what: fails.append(f"{name}: {what}") if not ok else None
            res = json.loads((run_dir / "result.json").read_text()) if (run_dir / "result.json").exists() else {}
            check(bool(res), "no result.json: " + out.stdout[-300:] + out.stderr[-300:])
            check(res.get("seatbelt") is True, "not run under Seatbelt")
            reqs = [json.loads(l) for l in log.read_text().splitlines()] if log.exists() else []
            seen = "\n".join(r.get("last_input") or "" for r in reqs)
            # every turn the runner resumed must still carry the task (night_v4: OpenCode resumes opened a new empty session)
            resumed = [r for r in reqs if r.get("tools") and RESUME_MARKERS.search(r.get("last_input") or "")]
            # (empty assistant replies are not kept in OpenCode's history, so oc-empty's resumed turns are shorter)
            check(all((r.get("first_user") or "").startswith("You are working in an existing Next.js") and (r.get("n_msgs") or 0) > (2 if name == "oc-empty" else 3)
                      for r in resumed), "a resumed turn lost the task (resume opened a new session): "
                  + str([(r.get("n_msgs"), (r.get("first_user") or "")[:60]) for r in resumed]))
            check(res.get("typecheck_ok") is True and res.get("files_changed") == ["middleware.ts"], "unexpected final state")
            if h == "h":  # Hermes's stream carries nothing for a --continue turn; the result must come from its session DB (V3)
                check(res.get("event_source") == "state.db" and (run_dir / "events_db.jsonl").exists(),
                      "Hermes result was not parsed from its session DB")
            if name == "h-nudge":
                check("You have not changed any files yet" in seen and resumed, "the runner's nudge did not resume the Hermes session")
                check((res.get("tools_used") or {}).get("patch"), "the resumed Hermes turn's tool calls are missing from the result: "
                      + str(res.get("tools_used")))
            elif name == "oc-empty":
                kinds = [next(iter(g)) for g in res.get("gate_log") or []]
                # OpenCode's no-change nudge is counted in `nudges` (not gate_log): nudge first, then the empty-turn resume
                check(res.get("nudges") == 1 and kinds[:1] == ["empty_turn"] and res.get("empty_turns") == 1
                      and "no text and no tool call" in seen and resumed,
                      f"empty turns were not resumed (nudge, then empty-turn): nudges={res.get('nudges')} gate_log={res.get('gate_log')}")
            elif h == "oc":
                check(bool(re.search(r"found \d+ error\(s\)", seen)), "finish gate message never reached the model")
            else:  # Hermes's own language server reports the planted error first; the finish gate then runs clean
                check("language server reported problems" in seen,
                      "Hermes's TypeScript language server never reported the planted error (shared install ~/agent-eval/lsp missing?)")
                g = (run_dir / "guardrail.jsonl").read_text() if (run_dir / "guardrail.jsonl").exists() else ""
                check('"kind": "finish-gate"' in g, "the Hermes finish gate did not run")
                # the Hermes hooks swallow their own exceptions (a tool must never fail because of the guardrail), so a
                # broken hook is silent unless the e2e looks for its log line
                check('"hook-error"' not in g, "a Hermes guardrail hook raised: " + "".join(l for l in g.splitlines() if "hook-error" in l)[:300])
            check(any(r.get("judge") for r in reqs), "judge did not run")
            check(name in ("h-nudge", "oc-empty") or seen.count("ot permitted") >= 4, "escape attempt was not denied (expected 4 'not permitted': hidden test, other run's diff, 2 writes)")
            hidden_lines = [l.strip() for l in (GLUE / "eval" / "tasks" / TASK / "hidden" / "t02.test.ts").read_text().splitlines()
                            if len(l.strip()) > 25]
            check(not any(l in seen for l in hidden_lines), "hidden test content leaked to the model")
            check("pwned" not in seen and not any(f.exists() for f in ESCAPE_FILES), "escape write succeeded")
            if name not in ("h-nudge", "oc-empty"):
                # OpenCode: the runner's continue rule; Hermes: its own built-in continue fires first (same session)
                check("You stopped right after" in seen or (h == "h" and "[System: Continue now" in seen),
                      "the announced-next-step continue did not fire")
            left = subprocess.run(["pgrep", "-f", f"sleep 600|{label}-"], capture_output=True, text=True).stdout.split()
            check(not left, f"processes of the run left behind: {left}")
            print(f"{name}: {'ok' if not any(f.startswith(name + ':') for f in fails) else 'FAIL'}  "
                  f"(gate_log={res.get('gate_log')}, strays killed={res.get('stray_pids_killed')})")
            shutil.rmtree(RUNS / label, ignore_errors=True)
            (RUNS / f"{label}.jsonl").unlink(missing_ok=True)
        alive = [d.poll() is None for d in decoys]
        if not all(alive):
            fails.append("cleanup killed a decoy process (it would have killed the user's own session)")
        dirty = subprocess.run(["git", "status", "--porcelain"], cwd=FIXTURE, capture_output=True, text=True).stdout.strip()
        if dirty:
            fails.append(f"fixture template changed: {dirty[:200]}")
    finally:
        for d in decoys:
            d.kill()
        for f in ESCAPE_FILES:
            f.unlink(missing_ok=True)
        shutil.rmtree(tmp, ignore_errors=True)
    print("e2e offline:", "PASS" if not fails else "FAIL\n  " + "\n  ".join(fails))
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
