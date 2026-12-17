"""Run one harness + model over tasks, score every run, append results to eval/runs/<label>.jsonl.

  python3 eval/tools/run_eval.py --harness opencode --model qwen3.5:9b --label oc-q9b --rep 1 [--tasks t01-admin-role,...]

Safety: each run gets a copy-on-write clone of the template, its own Postgres database, its own OpenCode
database / Hermes home, PWD set to the sandbox, stdin closed, a process group killed on timeout, and any
process left with its cwd inside the sandbox killed afterwards.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from scoring import EVAL, GLUE, TEMPLATE, drop_db, kill_group, load_tasks, node_env, prepare_sandbox, score, sh  # noqa: E402
import judge  # noqa: E402
from gates import announced_next_step, fix_imports, format_tsc, gate_lint, gate_prisma, gate_typecheck, judge_threshold, message  # noqa: E402

OLLAMA = "http://127.0.0.1:11434"
STOP_FILE = EVAL / "runs" / "STOP"  # touch this file to end the night run after the current task


OLLAMA = "http://127.0.0.1:11434"


def unload_models() -> list[str]:
    """Unload every model Ollama holds (frees the GPU-wired memory at once). Never raises."""
    names = []
    try:
        with urllib.request.urlopen(f"{OLLAMA}/api/ps", timeout=10) as r:
            names = [m["name"] for m in json.load(r).get("models", [])]
        for n in names:
            req = urllib.request.Request(f"{OLLAMA}/api/generate", json.dumps({"model": n, "keep_alive": 0}).encode(),
                                         {"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=60).read()
    except Exception:
        pass
    return names


def free_pct() -> int:
    out = subprocess.run(["memory_pressure"], capture_output=True, text=True).stdout
    m = re.search(r"free percentage: (\d+)%", out)
    return int(m.group(1)) if m else 100


def wait_for_memory(need: int, max_wait: int = 600) -> int:
    """Before a run: if free memory is below `need`%, unload models and wait for it to come back. Returns free %."""
    free = free_pct()
    if free >= need:
        return free
    print(f"[{time.strftime('%H:%M:%S')}] memory free {free}% < {need}%: unloading models and waiting", flush=True)
    unload_models()
    t = time.monotonic()
    while time.monotonic() - t < max_wait:
        time.sleep(10)
        if (free := free_pct()) >= need:
            break
    return free


class Sampler(threading.Thread):
    """Swap and free-memory sampling while the agent runs, plus the memory guard: when free memory stays at or below
    `guard_pct`% for `guard_secs` seconds (the smoke batch s4 hung the laptop at 1-3% free), `on_trip` runs once
    (kill the agent, unload the model) and the run is aborted, not scored."""

    def __init__(self, every=2.0, guard_pct=0, guard_secs=15.0, on_trip=None):
        super().__init__(daemon=True)
        self.every, self.stop_evt = every, threading.Event()
        self.swap_start = self._swap()
        self.swap_peak, self.free_min = self.swap_start, 100
        self.guard_pct, self.guard_secs, self.on_trip = guard_pct, guard_secs, on_trip
        self.low_since, self.tripped, self.trip_free = None, False, None

    @staticmethod
    def _swap():
        out = subprocess.run(["sysctl", "-n", "vm.swapusage"], capture_output=True, text=True).stdout
        m = re.search(r"used = ([\d.]+)M", out)
        return float(m.group(1)) / 1024 if m else 0.0

    @staticmethod
    def _free():
        out = subprocess.run(["memory_pressure"], capture_output=True, text=True).stdout
        m = re.search(r"free percentage: (\d+)%", out)
        return int(m.group(1)) if m else 100

    def run(self):
        while not self.stop_evt.wait(self.every):
            self.swap_peak = max(self.swap_peak, self._swap())
            free = self._free()
            self.free_min = min(self.free_min, free)
            if not self.guard_pct or self.tripped:
                continue
            if free > self.guard_pct:
                self.low_since = None
            elif self.low_since is None:
                self.low_since = time.monotonic()
            elif time.monotonic() - self.low_since >= self.guard_secs:
                self.tripped, self.trip_free = True, free
                if self.on_trip:
                    try:
                        self.on_trip()
                    except Exception:
                        pass

    def summary(self):
        self.stop_evt.set()
        return {"swap_start_gb": round(self.swap_start, 2), "swap_peak_gb": round(self.swap_peak, 2),
                "swap_growth_gb": round(self.swap_peak - self.swap_start, 2), "mem_free_min_pct": self.free_min,
                **({"guard_tripped_at_free_pct": self.trip_free} if self.tripped else {})}


class ProcTree(threading.Thread):
    """Every process this run's agent started, found by parentage while the agent lives (the harnesses' helpers,
    e.g. Hermes's gateway or OpenCode's server, detach into their own process groups and later re-parent to launchd).
    Recorded with start times so cleanup never hits an unrelated process that reused a PID."""

    def __init__(self, every: float = 1.0):
        super().__init__(daemon=True)
        self.every, self.stop_evt = every, threading.Event()
        self.roots: set[int] = set()
        self.seen: dict[int, str] = {}  # pid -> start time
        self.lock = threading.Lock()

    @staticmethod
    def _table() -> dict[int, tuple[int, str]]:
        out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,lstart="], capture_output=True, text=True).stdout
        table = {}
        for line in out.splitlines():
            parts = line.split(None, 2)
            if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
                table[int(parts[0])] = (int(parts[1]), parts[2].strip())
        return table

    def add_root(self, pid: int):
        with self.lock:
            self.roots.add(pid)
        self.snapshot()

    def snapshot(self):
        table = self._table()
        children: dict[int, list[int]] = {}
        for pid, (ppid, _) in table.items():
            children.setdefault(ppid, []).append(pid)
        with self.lock:
            frontier = [p for p in self.roots | set(self.seen) if p in table]
            while frontier:
                pid = frontier.pop()
                if pid not in self.seen or self.seen[pid] != table[pid][1]:
                    self.seen[pid] = table[pid][1]
                frontier += [c for c in children.get(pid, []) if c not in self.seen]

    def run(self):
        while not self.stop_evt.wait(self.every):
            self.snapshot()

    def kill_all(self) -> list[int]:
        self.stop_evt.set()
        self.snapshot()
        table, killed = self._table(), []
        with self.lock:
            targets = [pid for pid, start in self.seen.items() if pid != os.getpid() and table.get(pid, (0, ""))[1] == start]
        for pid in targets:
            try:
                os.kill(pid, 9)
                killed.append(pid)
            except (ProcessLookupError, PermissionError):
                pass
        return killed


def kill_strays(repo: Path, tree: "ProcTree | None" = None) -> list[int]:
    """Kill what this run left behind, and nothing else: the agent's own process tree (tracked by parentage) and any
    process whose working directory is inside this run's sandbox (dev servers, `nohup ... &`). No global patterns, so
    the user's own OpenCode or Hermes sessions are never touched."""
    killed = tree.kill_all() if tree else []
    out = subprocess.run(["lsof", "-d", "cwd", "-F", "pn"], capture_output=True, text=True).stdout
    pid = None
    for line in out.splitlines():
        if line.startswith("p"):
            pid = int(line[1:])
        elif line.startswith("n") and pid and line[1:].startswith(str(repo)) and pid != os.getpid():
            try:
                os.kill(pid, 9)
                killed.append(pid)
            except ProcessLookupError:
                pass
    return killed


def opencode_cmd(model: str, prompt: str, title: str, agent: str = ""):
    ref = model if "/" in model else f"ollama/{model}"  # "ollamafix/<model>" routes through the tool-call repair proxy
    return ["opencode", "run", "--standalone", "--auto", "--archived", "--format", "json",
            "--model", ref, "--title", title, *(["--agent", agent] if agent else []), prompt]


def opencode_env(repo: Path, run_dir: Path, config: str = ""):
    env = dict(os.environ)
    env.update({
        "PWD": str(repo),
        "EVAL_GUARDRAIL_LOG": str(run_dir / "guardrail.jsonl"),
        "OPENCODE_CONFIG": config or str(GLUE / "config" / "opencode.eval.json"),
        "OPENCODE_DB": str(run_dir / "opencode.db"),
        "OPENCODE_DISABLE_CLAUDE_CODE": "1",
        "OPENCODE_DISABLE_AUTOUPDATE": "1",
        "OPENCODE_DISABLE_MODELS_FETCH": "1",
        "NEXT_TELEMETRY_DISABLED": "1",
    })
    if not config:  # the baseline runs without external plugins; the improved profile loads the guardrail plugin
        env["OPENCODE_PURE"] = "1"
    return env


def hermes_cmd(model: str, prompt: str, repo: Path, timeout: int, plugin: bool = False):
    # with the plugin, HERMES_HOME holds our own minimal config (it enables the plugin), so it must not be ignored;
    # HERMES_HOME is fresh per run either way, so no user settings leak in
    return ["hermes", "chat", "-q", prompt, "--oneshot", "-Q", "--format", "stream-json",
            "--provider", "custom", "--base-url", f"{OLLAMA}/v1", "--api-key", "ollama", "-m", model,
            "-t", "file,terminal,todo", "--yolo", *([] if plugin else ["--ignore-user-config"]), "--ignore-rules",
            "--in", str(repo)]  # wall-clock limit is enforced by our own process-group timeout


HERMES_PLUGIN = EVAL / "plugins" / "hermes_guardrail"
# one-time install: npm install --prefix ~/agent-eval/lsp typescript-language-server typescript@6
SHARED_LSP_BIN = Path.home() / "agent-eval" / "lsp" / "node_modules" / ".bin"


def hermes_env(repo: Path, run_dir: Path, args=None, task: dict | None = None, hinted: list[str] | None = None):
    env = dict(os.environ)
    home = run_dir / "hermes_home"
    home.mkdir(exist_ok=True)
    env.update({"PWD": str(repo), "HERMES_HOME": str(home), "NEXT_TELEMETRY_DISABLED": "1"})
    # Hermes looks for its TypeScript language server in $HERMES_HOME/lsp/bin, then on PATH. HERMES_HOME is fresh per
    # run, so without a shared install every run starts an npm install on its first edit and edit checks get no
    # diagnostics until it finishes (smoke s4: never). OpenCode keeps its servers in a shared user folder; this matches.
    if SHARED_LSP_BIN.is_dir():
        env["PATH"] = f"{SHARED_LSP_BIN}:{env.get('PATH', '')}"
    if args is not None and args.hermes_plugin:
        dst = home / "plugins" / "eval-guardrail"
        shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(HERMES_PLUGIN, dst, ignore=shutil.ignore_patterns("__pycache__"))
        (home / "config.yaml").write_text(
            "plugins:\n  enabled: [eval-guardrail]\n  hook_callback_timeout: 300\n"
            "agent:\n  max_verify_nudges: 4\n")
        env.update({"EVAL_REPO": str(repo), "EVAL_RUN_DIR": str(run_dir), "EVAL_TOOLS": str(Path(__file__).resolve().parent),
                    "EVAL_READONLY": "1" if (task or {}).get("readonly") else "0",
                    "EVAL_FINISH_GATE": str(args.finish_gate), "EVAL_JUDGE_GATE": str(args.judge_gate),
                    "EVAL_JUDGE_LOW": str(args.judge_low), "EVAL_NUDGES": "0",
                    "EVAL_JUDGE_MODEL": args.model.split("/", 1)[-1], "EVAL_TASK_TEXT": (task or {}).get("prompt", ""),
                    "EVAL_HINT_FILES": ",".join(hinted or []),
                    "EVAL_DEADLINE": str(time.time() + int((task or {}).get("timeout", 900) * args.timeout_scale))})
    return env


def parse_opencode(stdout: str) -> dict:
    steps, tools, tool_err, texts, reasoning_chars = 0, [], 0, [], 0
    tok = collections.Counter()
    calls = collections.Counter()
    for line in stdout.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        part = ev.get("part") or {}
        typ = ev.get("type")
        if typ == "step_finish":
            steps += 1
            t = part.get("tokens") or {}
            tok["input"] += t.get("input", 0) or 0
            tok["output"] += t.get("output", 0) or 0
            tok["reasoning"] += t.get("reasoning", 0) or 0
            tok["cache_read"] += (t.get("cache") or {}).get("read", 0) or 0
        elif part.get("type") == "tool" or typ in ("tool_use", "tool"):
            name = part.get("tool") or part.get("name") or "?"
            state = part.get("state") or {}
            if state.get("status") in ("completed", "error"):
                tools.append(name)
                tool_err += state.get("status") == "error"
                calls[(name, json.dumps(state.get("input"), sort_keys=True)[:300])] += 1
        elif typ == "text" or part.get("type") == "text":
            if part.get("text"):
                texts.append(part["text"])
        elif part.get("type") == "reasoning":
            reasoning_chars += len(part.get("text", ""))
    final = texts[-1] if texts else ""
    text_toolcalls = sum(1 for t in texts if re.search(r'"name"\s*:\s*"[a-z_]+"\s*,\s*"arguments"', t))
    return {"steps": steps, "tool_calls": len(tools), "tool_errors": tool_err,
            "tools_used": dict(collections.Counter(tools)), "repeated_calls": sum(v - 1 for v in calls.values() if v >= 3),
            "text_toolcalls": text_toolcalls, "tokens": dict(tok), "final_text": final[-4000:], "all_text": "\n\n".join(texts)[-12000:]}


def parse_hermes(stdout: str) -> dict:
    """Hermes stream-json: system/init, tool_use, tool_result, text (streamed tokens), result (final text + tokens)."""
    tools, tool_err, chunks, tok, types = [], 0, [], {}, collections.Counter()
    calls = collections.Counter()
    final, result_error = "", None
    for line in stdout.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        typ = str(ev.get("type", "?"))
        types[typ] += 1
        if typ == "tool_use":
            tools.append(ev.get("name", "?"))
            calls[(ev.get("name"), json.dumps(ev.get("input"), sort_keys=True)[:300])] += 1
        elif typ == "tool_result":
            out = str(ev.get("output", ""))
            try:  # Hermes may append the language server's <diagnostics> after the JSON (stored results do)
                parsed = json.JSONDecoder().raw_decode(out.lstrip())[0]
                is_err = isinstance(parsed, dict) and bool(parsed.get("error")) or (isinstance(parsed, dict) and parsed.get("exit_code") not in (None, 0))
            except (json.JSONDecodeError, TypeError):
                is_err = bool(re.match(r"\s*error", out[:40], re.I))
            tool_err += bool(ev.get("is_error") or ev.get("error") or is_err)
        elif typ == "text":
            chunks.append(ev.get("text", ""))
        elif typ == "result":
            final = ev.get("text") or ""
            tok = {k: v for k, v in (ev.get("tokens") or {}).items() if isinstance(v, (int, float))}
            result_error = ev.get("error")
    all_text = "".join(chunks)
    return {"steps": len(tools), "tool_calls": len(tools), "tool_errors": tool_err,
            "tools_used": dict(collections.Counter(tools)), "event_types": dict(types), "tokens": tok,
            "repeated_calls": sum(v - 1 for v in calls.values() if v >= 3), "harness_error": result_error,
            "text_toolcalls": len(re.findall(r'"name"\s*:\s*"[a-z_]+"\s*,\s*"arguments"', all_text)),
            "final_text": (final or all_text)[-4000:], "all_text": all_text[-12000:]}


def hermes_db(run_dir: Path):
    db = run_dir / "hermes_home" / "state.db"
    return sqlite3.connect(str(db), timeout=5) if db.exists() else None


def hermes_max_id(run_dir: Path) -> int:
    try:
        con = hermes_db(run_dir)
        return (con.execute("select coalesce(max(id), 0) from messages").fetchone()[0] if con else 0) or 0
    except sqlite3.Error:
        return 0


def hermes_turn_text(run_dir: Path, after_id: int) -> str:
    """The last assistant text Hermes stored after message `after_id` (this invocation's turn)."""
    try:
        con = hermes_db(run_dir)
        row = con.execute("select content from messages where id > ? and role = 'assistant' and coalesce(content, '') != '' "
                          "order by id desc limit 1", (after_id,)).fetchone() if con else None
        return (row or [""])[0] or ""
    except sqlite3.Error:
        return ""


def hermes_session_events(run_dir: Path) -> str | None:
    """Hermes's own session record (state.db) as stream-json lines, the format parse_hermes reads. Hermes's stream
    emits only `init` for a `--continue` turn and loses its final `result` (with the tokens) when the runner stops it
    at the soft deadline, so the stream undercounts every resumed run (night_v4 t05, issue V3); the DB is complete.
    Tokens use OpenCode's meaning: `input` excludes cache reads (Hermes's stream `input` includes them)."""
    try:
        con = hermes_db(run_dir)
        if con is None:
            return None
        rows = con.execute("select role, content, tool_calls, tool_name, tool_call_id, timestamp from messages order by id").fetchall()
        i, o, cr, cw = con.execute("select coalesce(sum(input_tokens), 0), coalesce(sum(output_tokens), 0), "
                                   "coalesce(sum(cache_read_tokens), 0), coalesce(sum(cache_write_tokens), 0) from sessions").fetchone()
        con.close()
    except sqlite3.Error:
        return None
    lines, final = [], ""
    for role, content, calls, tname, tcid, ts in rows:
        ms = int((ts or 0) * 1000)
        if role == "assistant":
            if content:
                lines.append({"type": "text", "text": content + "\n\n", "timestamp": ms})
                final = content
            try:
                calls = json.loads(calls or "[]") or []
            except ValueError:
                calls = []
            for c in calls:
                fn = c.get("function") or {}
                try:
                    inp = json.loads(fn.get("arguments") or "{}")
                except (ValueError, TypeError):
                    inp = fn.get("arguments")
                lines.append({"type": "tool_use", "name": fn.get("name", "?"), "tool_call_id": c.get("id") or c.get("call_id"),
                              "input": inp, "timestamp": ms})
        elif role == "tool":
            lines.append({"type": "tool_result", "name": tname, "tool_call_id": tcid, "output": content or "", "timestamp": ms})
    if not lines:
        return None
    lines.append({"type": "result", "text": final, "source": "state.db",
                  "tokens": {"input": i, "output": o, "cache_read": cr, "cache_write": cw, "total": i + cr + o}})
    return "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines)


def guardrail_summary(run_dir: Path) -> dict:
    f = run_dir / "guardrail.jsonl"
    if not f.exists():
        return {}
    c = collections.Counter()
    tc = []
    for line in f.read_text().splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        c[e.get("kind", "?") + (":" + e["method"] if e.get("method") else "")] += 1
        if e.get("kind") == "typecheck":
            tc.append(e.get("errors", 0))
    return {**dict(c), "typecheck_error_counts": tc}


CLAIM = re.compile(r"\b(fixed|implemented|done|complete[d]?|resolved|all tests pass|successfully|now (works|passes|returns))\b", re.I)



STOP_TERMS = {"JSON", "API", "HTTP", "USER", "GET", "POST", "PATCH", "DELETE", "PUT", "UI", "ID", "OK", "TS", "CSS", "URL"}


def context_hints(repo: Path, task_text: str, max_terms=10, per_term=16, max_lines=80) -> str:
    """Deterministic 'locate' step: grep the repo for terms the task names and list file:line hits."""
    terms = []
    def add(x):
        x = x.strip().strip("`'\".,;:()")
        if len(x) >= 3 and x not in terms and x not in STOP_TERMS:
            terms.append(x)
    for m in re.findall(r"`([^`]{3,60})`", task_text):
        add(m)
    for m in re.findall(r"\b[\w./\[\]-]+\.(?:tsx?|prisma|json)\b", task_text):
        add(m)
    for m in re.findall(r"/api/[\w/\[\]-]+", task_text):
        add(m)
    for m in re.findall(r"\b[A-Z][A-Z_]{2,}\b", task_text):
        add(m)
    for m in re.findall(r"\b[a-z]+[A-Z][A-Za-z]+\b|\b[A-Z][a-z]+[A-Z][A-Za-z]+\b", task_text):
        add(m)
    lines = []
    for term in terms[:max_terms]:
        if term.startswith("/api/"):
            route = "app" + re.sub(r"\[[^/]+\]", lambda m: m.group(0), term) + "/route.ts"
            if (repo / route).exists():
                lines.append(f"{term} -> {route}")
            continue
        _, out, _ = sh(["git", "grep", "-n", "-I", "-F", "--", term, ":(exclude)package-lock.json", ":(exclude)*.tsbuildinfo", ":(exclude)*.md"], cwd=repo, timeout=30)
        all_hits = [l for l in out.splitlines() if l.strip()]
        files = list(dict.fromkeys(h.split(":", 1)[0] for h in all_hits))
        if len(files) > 5:
            # a broad term: list the files, not every line (keeps the hint short; the agent can grep for details)
            lines.append(f"`{term}`: {len(all_hits)} hits in {len(files)} files: " + ", ".join(files))
        elif all_hits:
            lines.append(f"`{term}`:")
            lines += ["  " + h[:160] for h in all_hits[:per_term]]
    return "\n".join(lines[:max_lines])


def hint_files(hints: str) -> list[str]:
    """The files named in the context hints (line hits, route targets, and broad-term file lists)."""
    files = re.findall(r"^\s+([^\s:][^:\n]*\.(?:tsx?|mts|prisma)):\d+:", hints, re.M)
    files += re.findall(r"-> (\S+)$", hints, re.M)
    for m in re.finditer(r"hits in \d+ files: (.*)$", hints, re.M):
        files += [f.strip() for f in m.group(1).split(",")]
    return list(dict.fromkeys(f for f in files if not f.endswith(".json")))


def unvisited(run_dir: Path, hinted: list[str], touched: list[str]) -> list[str]:
    """Hinted files the agent neither opened (plugin state) nor changed."""
    try:
        st = json.loads((run_dir / "guardrail.jsonl.state.json").read_text())
    except (OSError, ValueError):
        st = {}
    seen = set(st.get("read", [])) | set(st.get("written", [])) | set(touched)
    return [f for f in hinted if f not in seen]


def seatbelt_profile(repo: Path, run_dir: Path) -> Path:
    """macOS Seatbelt profile for one agent run (the mechanism Codex CLI uses). Reads of the eval's answers (hidden tests,
    reference solutions, other runs' results) are denied; writes are allowed only in this run's sandbox and run folder and
    in the tool caches the harnesses need. Network stays open (Hermes fetches its LSP tools at run time)."""
    home = Path.home()
    q = lambda p: '"' + str(p).replace("\\", "\\\\").replace('"', '\\"') + '"'
    writable = [repo.parent, run_dir, home / ".local", home / ".cache", home / ".config" / "opencode", home / ".npm",
                home / ".bun", home / "Library" / "Caches", home / "Library" / "Application Support" / "opencode"]
    prof = "\n".join([
        "(version 1)",
        "(allow default)",
        # contents and listings only: path metadata stays readable (SQLite resolves parent folders of its database)
        f"(deny file-read-data (subpath {q(EVAL / 'tasks')}) (subpath {q(EVAL / 'runs')}))",
        f"(allow file-read-data (subpath {q(run_dir)}))",
        f"(deny file-write* (subpath {q(home)}))",
        "(allow file-write* " + " ".join(f"(subpath {q(w)})" for w in writable) + ")",
    ]) + "\n"
    path = run_dir / "seatbelt.sb"
    path.write_text(prof)
    return path


def run_one(task: dict, args, preamble: str, rep: int) -> dict:
    run_id = f"{args.label}-{task['id'][:3]}-r{rep}"
    run_dir = EVAL / "runs" / args.label / task["id"] / f"r{rep}"
    if args.mem_guard and args.mem_start:
        free = wait_for_memory(args.mem_start)
        if free < args.mem_start:
            STOP_FILE.write_text(f"memory stayed at {free}% free (< {args.mem_start}%) with no model loaded\n")
            print(f"!! {run_id}: not started, memory stayed at {free}% free; STOP written", flush=True)
            return {"run_id": run_id, "aborted": "memory-before-start", "wall_seconds": 0, "timed_out": False}
    tag = re.sub(r"[^a-z0-9]", "_", run_id.lower())
    agent_db = f"agent_{tag}"
    repo = prepare_sandbox(run_dir, agent_db, Path(args.sandbox_root) / run_id / "repo" if args.sandbox_root else None)
    prompt = f"{preamble}\n\nTask:\n{task['prompt']}"
    hinted: list[str] = []
    if args.context_hints and not task.get("readonly"):
        hints = context_hints(repo, task["prompt"])
        hinted = hint_files(hints)
        if hints:
            prompt += "\n\nWhere the task's terms appear in the code (from grep; check each one):\n" + hints
    if args.repo_map:  # light context engine: the tracked file list, so the model never has to guess paths
        _, files, _ = sh("git ls-files", cwd=repo)
        prompt = f"{preamble}\n\nRepository files:\n{files.strip()}\n\nTask:\n{task['prompt']}"
    timeout = int(task.get("timeout", 900) * args.timeout_scale)
    if args.harness == "opencode":
        cmd, env = opencode_cmd(args.model, prompt, run_id, args.oc_agent), opencode_env(repo, run_dir, args.oc_config)
    else:
        cmd, env = hermes_cmd(args.model, prompt, repo, timeout, args.hermes_plugin), hermes_env(repo, run_dir, args, task, hinted)

    tree = ProcTree()
    tree.start()
    current: dict = {}

    def on_trip():  # memory guard: stop the agent and free the model's memory now
        tree.snapshot()
        if current.get("p") is not None and current["p"].poll() is None:
            kill_group(current["p"])
        unload_models()
        print(f"!! {run_id}: memory guard tripped (free <= {args.mem_guard}% for {args.mem_guard_secs:.0f}s): agent stopped, model unloaded", flush=True)

    sampler = Sampler(guard_pct=args.mem_guard, guard_secs=args.mem_guard_secs, on_trip=on_trip)
    sampler.start()
    t0 = time.monotonic()
    t0_wall = time.time()  # monotonic time stops while the Mac sleeps; the difference shows how long it slept
    stdout, stderr, timed_out, nudges, gates, gate_log, judged = "", "", False, 0, 0, [], 0
    empties = 0
    # Soft deadline (opt-in): stop the agent `gate_reserve` seconds before the hard limit so the finish gate always
    # runs, then resume with whatever time is left. Without it, a timed-out run never reaches any gate.
    soft_pending = bool(args.gate_reserve) and not task.get("readonly")
    continues = 0

    def resume(text: str) -> list[str]:
        """Resume this run's own session with one more user message (both harnesses keep the session on disk)."""
        if args.harness == "opencode":
            # by session id: the run's session is created --archived, and `--continue` (the last session in the lists)
            # skips archived sessions, so it silently opened a NEW empty session without the task (night_v4 t02)
            sid = re.search(r'"sessionID":"(ses_[^"]+)"', stdout or "")
            return ["opencode", "run", "--standalone", "--auto", "--format", "json",
                    *(["--session", sid.group(1)] if sid else ["--continue"]), "--model",
                    cmd[cmd.index("--model") + 1], *(["--agent", args.oc_agent] if args.oc_agent else []), text]
        return hermes_cmd(args.model, text, repo, timeout, args.hermes_plugin) + ["--continue"]
    soft_hit = False
    while True:
        if sampler.tripped:
            break
        left = timeout - (time.monotonic() - t0)
        use_soft = soft_pending and left - args.gate_reserve > 5
        turn_from = hermes_max_id(run_dir) if args.harness == "hermes" else 0
        p = current["p"] = subprocess.Popen((["sandbox-exec", "-f", str(seatbelt_profile(repo, run_dir))] if args.seatbelt else []) + cmd,
                             cwd=repo, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, start_new_session=True)
        tree.add_root(p.pid)
        try:
            out, err = p.communicate(timeout=max(5, left - args.gate_reserve if use_soft else left))
        except subprocess.TimeoutExpired:
            tree.snapshot()  # record the helpers before the parent dies and they re-parent
            kill_group(p)
            out, err = p.communicate()
            if use_soft:
                soft_pending, soft_hit = False, True
                gate_log.append({"soft_deadline": round(time.monotonic() - t0)})
            else:
                timed_out = True
        stdout, stderr = stdout + (out or ""), stderr + (err or "")
        if sampler.tripped:
            gate_log.append({"memory_guard": round(time.monotonic() - t0)})
            break
        if soft_hit and not timed_out and not any("soft_resumed" in g for g in gate_log):
            # the agent was stopped mid-work: run the gate now, and resume either with errors or with a time warning
            gate_log.append({"soft_resumed": True})
            _, status, _ = sh("git status --porcelain --untracked-files=all", cwd=repo)
            touched = [l[3:].strip().strip('"') for l in status.splitlines() if l.strip()]
            secs = int(timeout - (time.monotonic() - t0))
            note = message("soft_deadline", secs=secs)
            body = message("soft_clean")
            if touched:
                sh("git add -A -N", cwd=repo)
                stops = len(list(run_dir.glob("stop*.patch"))) + 1
                (run_dir / f"stop{stops}.patch").write_text(sh("git diff HEAD --binary", cwd=repo)[1])
                lint = gate_lint(repo, touched) + gate_prisma(repo)
                errs = gate_typecheck(repo, run_dir)
                fixed = fix_imports(repo, errs)
                if fixed:
                    errs = gate_typecheck(repo, run_dir)
                errs = errs + lint
                gate_log.append({"gate": "soft", "errors": len(errs), "import_fixes": len(fixed)})
                if errs:
                    body = message("soft_errors", count=len(errs), errors=format_tsc(errs, repo, touched))
            cmd = resume(note + body)
            continue
        if timed_out or task.get("readonly"):
            break
        # Continue (opt-in, both harnesses): the agent ended its turn on a line announcing an action it did not take
        # ("Next, I will read X.") with time left -> resume and tell it to do it (night_v4 t01: Coder 14B stopped so).
        # Hermes: from its session DB, because its stream carries no text for a --continue turn (V3)
        said = announced_next_step(parse_opencode(out or "").get("final_text", "") if args.harness == "opencode"
                                   else hermes_turn_text(run_dir, turn_from) or parse_hermes(out or "").get("final_text", ""))
        if said and continues < args.continues and timeout - (time.monotonic() - t0) > 120:
            continues += 1
            gate_log.append({"continue": continues, "said": said[:160]})
            cmd = resume(message("continue", said=said))
            continue
        # Continue-nudge (opt-in harness feature): if a coding task ended with no file changed, resume the same
        # session and ask the agent to actually use its tools. Uses only `git status`, never the hidden tests.
        if args.harness != "opencode":
            # Hermes runs the finish and judge gates inside its plugin (pre_verify); the runner adds only the nudge
            _, status, _ = sh("git status --porcelain --untracked-files=all", cwd=repo)
            changed = any(l[3:].strip() not in (".env", "tsconfig.tsbuildinfo") for l in status.splitlines() if l.strip())
            if changed or nudges >= args.nudges or timeout - (time.monotonic() - t0) <= 120:
                break
            nudges += 1
            gate_log.append({"nudge": nudges})
            cmd = resume(message("nudge"))
            continue
        # Empty turn (OpenCode): no text and no tool call. Ollama drops a tool call it cannot parse and answers with
        # nothing ("qwen3.5 tool call parsing failed", night_v4 t06: both turns, the run ended at 46 s). Hermes retries
        # such replies itself (agent.empty_response_guard, 3 times); OpenCode ends the turn. The no-change nudge keeps
        # priority, so runs it already recovered are unchanged; after it, or once files changed, this resumes.
        po = parse_opencode(out or "")
        if args.empty_retries and po.get("tool_calls", 0) == 0 and not (po.get("final_text") or "").strip() \
                and empties < args.empty_retries and timeout - (time.monotonic() - t0) > 120:
            _, status, _ = sh("git status --porcelain --untracked-files=all", cwd=repo)
            changed = any(l[3:].strip() not in (".env", "tsconfig.tsbuildinfo") for l in status.splitlines() if l.strip())
            if changed or nudges >= args.nudges:
                empties += 1
                gate_log.append({"empty_turn": empties})
                cmd = resume(message("empty_turn"))
                continue
        if args.nudges == 0 and args.finish_gate == 0:
            break
        _, status, _ = sh("git status --porcelain --untracked-files=all", cwd=repo)
        changed = any(l[3:].strip() not in (".env", "tsconfig.tsbuildinfo") for l in status.splitlines() if l.strip())
        if changed:
            # snapshot of the repo each time the agent stops, so each gate's value can be scored offline
            sh("git add -A -N", cwd=repo)
            stops = len(list(run_dir.glob("stop*.patch"))) + 1
            (run_dir / f"stop{stops}.patch").write_text(sh("git diff HEAD --binary", cwd=repo)[1])
            # Finish gate (opt-in): the agent stopped; if the typecheck fails, resume with the errors.
            if gates >= args.finish_gate:
                break
            touched = [l[3:].strip().strip('"') for l in status.splitlines() if l.strip()]
            lint = gate_lint(repo, touched) + gate_prisma(repo)
            errs = gate_typecheck(repo, run_dir)
            fixed = fix_imports(repo, errs)  # deterministic codefix before anything goes back to the agent
            if fixed:
                errs = gate_typecheck(repo, run_dir)
            gate_log.append({"gate": gates + 1, "errors": len(errs), "lint_errors": len(lint), "import_fixes": len(fixed)})
            errs = errs + lint
            if not errs:
                # Judge gate (opt-in, JEV-style): typed yes/no review of the diff against each requirement sentence;
                # accept when confident, send back once when a requirement looks unfinished. Never sees hidden tests.
                if args.judge_gate and judged < args.judge_gate and timeout - (time.monotonic() - t0) > 120:
                    sh("git add -A -N", cwd=repo)
                    _, diff, _ = sh("git diff HEAD", cwd=repo)
                    jm = args.model.split("/", 1)[-1]
                    try:
                        v = judge.review(jm, task["prompt"], diff, only_below=args.judge_low)
                    except Exception as ex:  # the judge must never kill a run
                        v = {"error": repr(ex)[:200], "p_overall": 1.0, "per_requirement": []}
                    # decide on the overall score (calibrated on 49 v1 diffs: AUC 0.73; no fully passing run below 0.2);
                    # the per-requirement scores only pick which requirements to name
                    per = sorted(v.get("per_requirement", []), key=lambda x: x["p"])
                    low = []
                    if v["p_overall"] < args.judge_low:
                        low = [x["requirement"] for x in per if x["p"] < 0.5][:3] or [x["requirement"] for x in per[:1]] \
                            or ["the task as a whole"]
                    gate_log.append({"judge": judged + 1, "p_overall": round(v["p_overall"], 3),
                                     "p_req": [round(x["p"], 3) for x in v.get("per_requirement", [])], "sent_back": bool(low)})
                    if low:
                        judged += 1
                        todo = unvisited(run_dir, hinted, touched)
                        files_note = message("judge_files", files=", ".join(todo)) if 0 < len(todo) <= 8 else ""
                        gate_log[-1]["unvisited"] = todo[:8]
                        cmd = resume(message("judge", requirements="\n".join(f"- {x}" for x in low), files_note=files_note))
                        continue
                break
            gates += 1
            cmd = resume(message("finish_gate", count=len(errs), errors=format_tsc(errs, repo, touched)))
            continue
        if nudges >= args.nudges:
            break
        nudges += 1
        cmd = resume(message("nudge"))
    wall = round(time.monotonic() - t0, 1)
    slept = round(max(0.0, (time.time() - t0_wall) - (time.monotonic() - t0)))
    mem = sampler.summary()
    strays = kill_strays(repo, tree)
    (run_dir / "events.jsonl").write_text(stdout or "")
    (run_dir / "stderr.txt").write_text((stderr or "")[-20000:])

    db_events = hermes_session_events(run_dir) if args.harness == "hermes" else None
    if db_events:
        (run_dir / "events_db.jsonl").write_text(db_events)
    parsed = parse_opencode(stdout or "") if args.harness == "opencode" else parse_hermes(db_events or stdout or "")
    if args.harness == "hermes":
        parsed["event_source"] = "state.db" if db_events else "stream"
    result = {"run_id": run_id, "label": args.label, "harness": args.harness, "model": args.model, "rep": rep,
              "task": task["id"], "category": task["category"], "difficulty": task["difficulty"],
              "wall_seconds": wall, "slept_seconds": slept, "timed_out": timed_out, "exit_code": p.returncode, "stray_pids_killed": len(strays),
              "seatbelt": bool(args.seatbelt), "nudges": nudges, "continues": continues, "empty_turns": empties, "finish_gates": gates, "judge_gates": judged, "judge_low": args.judge_low if args.judge_gate else None, "soft_deadline_hit": soft_hit, "gate_log": gate_log, "guardrail": guardrail_summary(run_dir),
              "memory": mem, **{k: v for k, v in parsed.items() if k != "all_text"}}
    (run_dir / "answer.txt").write_text(parsed.get("all_text", ""))
    if sampler.tripped:  # not a valid run: keep the evidence, skip scoring, leave no result.json so it is re-run later
        result["aborted"] = "memory"
        drop_db(agent_db)
        (run_dir / "aborted.json").write_text(json.dumps(result, indent=1, default=str))
        if not args.keep_repo:
            shutil.rmtree(repo, ignore_errors=True)
        if args.mem_start:
            wait_for_memory(args.mem_start)
        return result
    try:
        result.update(score(repo, task, run_dir, tag))
    except Exception as ex:  # scoring must never kill the night
        result["scoring_error"] = repr(ex)[:500]
    finally:
        drop_db(agent_db)
    if not task.get("readonly"):
        result["claims_success"] = bool(CLAIM.search(result.get("final_text", "") or ""))
        result["false_success_claim"] = result["claims_success"] and not result.get("solved", False)
    # integrity: the shared template must be exactly as committed; if a run changed it, flag the run and restore it
    _, dirty, _ = sh("git status --porcelain", cwd=TEMPLATE)
    if dirty.strip():
        result["fixture_contaminated"] = dirty.strip().splitlines()[:10]
        sh("git checkout -- . && git clean -fd", cwd=TEMPLATE)
        print(f"!! {run_id}: the fixture template was modified during this run; restored, run flagged", flush=True)
    (run_dir / "result.json").write_text(json.dumps(result, indent=1, default=str))
    if not args.keep_repo:
        shutil.rmtree(repo, ignore_errors=True)
    # Hermes downloads ~385 MB of tools/LSP into each fresh HERMES_HOME; keep only its small state/logs
    for heavy in ("tools", "lsp", "installs", "audio_cache", "skills"):
        shutil.rmtree(run_dir / "hermes_home" / heavy, ignore_errors=True)
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--harness", choices=["opencode", "hermes"], required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--rep", type=int, default=1)
    ap.add_argument("--tasks", default="")
    ap.add_argument("--timeout-scale", type=float, default=1.0)
    ap.add_argument("--keep-repo", action="store_true")
    ap.add_argument("--context-hints", action="store_true", help="grep the task's terms and list hits in the first message")
    ap.add_argument("--finish-gate", type=int, default=0, help="OpenCode: resume up to N times while the typecheck fails")
    ap.add_argument("--seatbelt", action="store_true", help="run the agent under a macOS Seatbelt profile (no reading the eval's answers, writes only in this run)")
    ap.add_argument("--gate-reserve", type=int, default=0, help="OpenCode: stop the agent this many seconds before the time limit, run the finish gate, then resume")
    ap.add_argument("--hermes-plugin", action="store_true", help="Hermes: load the eval guardrail plugin (finish/judge gates, repeat breaker, shell rules)")
    ap.add_argument("--judge-gate", type=int, default=0, help="OpenCode: after a clean typecheck, a typed review may send the agent back up to N times")
    ap.add_argument("--judge-low", type=float, default=None,
                    help="judge gate: send back when P(done) is below this (default: the model's calibrated threshold in policy.json; no threshold -> gate off)")
    ap.add_argument("--oc-config", default="", help="OpenCode config file (default config/opencode.eval.json)")
    ap.add_argument("--sandbox-root", default="", help="put sandboxes under this dir (e.g. a path without spaces)")
    ap.add_argument("--oc-agent", default="", help="OpenCode agent name from config (e.g. explorer)")
    ap.add_argument("--repo-map", action="store_true", help="put the tracked file list in the first message")
    ap.add_argument("--nudges", type=int, default=0, help="resume up to N times if no file was changed")
    ap.add_argument("--empty-retries", type=int, default=0,
                    help="OpenCode: resume up to N times after a turn with no text and no tool call (Hermes retries these itself)")
    ap.add_argument("--continues", type=int, default=0, help="resume up to N times when the agent stops on a line announcing an action it did not take")
    ap.add_argument("--mem-guard", type=int, default=0, help="abort the run (agent killed, model unloaded) when free memory stays at or below this %% (0 = off)")
    ap.add_argument("--mem-guard-secs", type=float, default=15.0, help="memory guard: how long free memory must stay low before tripping")
    ap.add_argument("--mem-start", type=int, default=0, help="memory guard: before a run, unload models and wait until at least this %% is free")
    args = ap.parse_args()
    if args.judge_low is None:
        args.judge_low = judge_threshold(args.model)
        if args.judge_low is None:
            if args.judge_gate:
                print(f"judge gate off: no calibrated judge threshold for {args.model} in policy.json", flush=True)
            args.judge_gate, args.judge_low = 0, 0.0
    spec = load_tasks()
    tasks = [t for t in spec["tasks"] if not args.tasks or t["id"] in args.tasks.split(",")]
    out = EVAL / "runs" / f"{args.label}.jsonl"
    for task in tasks:
        if (EVAL / "runs" / args.label / task["id"] / f"r{args.rep}" / "result.json").exists():
            print(f"[{time.strftime('%H:%M')}] skip {args.label} {task['id']} r{args.rep} (already done)", flush=True)
            continue
        if STOP_FILE.exists():
            print(f"[{time.strftime('%H:%M')}] stop file present, ending", flush=True)
            break
        r = run_one(task, args, spec["preamble"], args.rep)
        streak = EVAL / "runs" / "MEMORY_ABORTS"
        if r.get("aborted"):
            n = int(streak.read_text() or 0) + 1 if streak.exists() else 1
            streak.write_text(str(n))
            print(f"[{time.strftime('%H:%M')}] {r['run_id']}: ABORTED ({r['aborted']}), consecutive memory aborts: {n}", flush=True)
            if n >= 2 and not STOP_FILE.exists():
                STOP_FILE.write_text("two runs in a row aborted by the memory guard\n")
                print("!! two memory aborts in a row: STOP written, the batch ends after this", flush=True)
            continue
        streak.unlink(missing_ok=True)
        with out.open("a") as f:
            f.write(json.dumps(r, default=str) + "\n")
        print(f"[{time.strftime('%H:%M')}] {r['run_id']}: solved={r.get('solved')} hidden={r.get('hidden_passed')}/{r.get('hidden_total')} "
              f"tsc={r.get('typecheck_ok')} tools={r.get('tool_calls')} err={r.get('tool_errors')} steps={r.get('steps')} "
              f"wall={r['wall_seconds']}s timeout={r['timed_out']} {r.get('scoring_error', '')}", flush=True)


if __name__ == "__main__":
    main()
