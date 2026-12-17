"""Sandbox preparation and scoring shared by validate.py and run_eval.py. Standard library only."""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path

GLUE = Path(__file__).resolve().parents[2]
EVAL = GLUE / "eval"
TEMPLATE = EVAL / "fixture" / "flight-book"
TASKS_DIR = EVAL / "tasks"
PGBIN = Path("/opt/homebrew/opt/postgresql@17/bin")
PG = {"host": "localhost", "port": "55432", "user": "postgres"}
TEMPLATE_DB = "eval_template"


def db_url(name: str) -> str:
    return f"postgresql://{PG['user']}@{PG['host']}:{PG['port']}/{name}?schema=public"


def load_tasks() -> dict:
    return json.loads((TASKS_DIR / "tasks.json").read_text())


def sh(cmd, cwd=None, env=None, timeout=300, stdin=subprocess.DEVNULL) -> tuple[int, str, float]:
    """Run a command in its own process group; kill the whole group on timeout."""
    t0 = time.monotonic()
    p = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, shell=isinstance(cmd, str), start_new_session=True)
    try:
        out, _ = p.communicate(timeout=timeout)
        return p.returncode, out or "", time.monotonic() - t0
    except subprocess.TimeoutExpired:
        kill_group(p)
        out, _ = p.communicate()
        return 124, (out or "") + f"\n[timed out after {timeout}s]", time.monotonic() - t0


def kill_group(p: subprocess.Popen):
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(p.pid, sig)
        except ProcessLookupError:
            return
        try:
            p.wait(5)
            return
        except subprocess.TimeoutExpired:
            continue


def pg(*args, db="postgres"):
    return sh([str(PGBIN / "psql"), "-h", PG["host"], "-p", PG["port"], "-U", PG["user"], "-d", db, "-Atqc", *args], timeout=60)


def create_db(name: str):
    pg(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE);')
    code, out, _ = pg(f'CREATE DATABASE "{name}" TEMPLATE "{TEMPLATE_DB}";')
    if code != 0:
        raise RuntimeError(f"createdb {name}: {out}")


def drop_db(name: str):
    pg(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE);')


def prepare_sandbox(run_dir: Path, agent_db: str, repo: Path | None = None) -> Path:
    """Copy-on-write clone of the template plus a .env pointing at this run's own database.
    `repo` may live elsewhere (e.g. a path without spaces); logs and scores stay in run_dir."""
    if run_dir.exists():
        shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True)
    repo = repo or run_dir / "repo"
    if repo.exists():
        shutil.rmtree(repo)
    repo.parent.mkdir(parents=True, exist_ok=True)
    code, out, _ = sh(["cp", "-cR", str(TEMPLATE), str(repo)], timeout=300)
    if code != 0:
        raise RuntimeError(f"clone failed: {out[-300:]}")
    create_db(agent_db)
    (repo / ".env").write_text(
        f'DATABASE_URL="{db_url(agent_db)}"\n'
        'BETTER_AUTH_SECRET="eval-only-not-a-real-secret-0123456789abcdef"\n'
        'BETTER_AUTH_URL="http://localhost:3000"\n'
        'NEXT_PUBLIC_APP_URL="http://localhost:3000"\n'
        'GOOGLE_CLIENT_ID="eval-dummy"\nGOOGLE_CLIENT_SECRET="eval-dummy"\n')
    return repo


def node_env(extra: dict | None = None) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OPENCODE_", "HERMES_"))}
    env.update({"CI": "1", "NEXT_TELEMETRY_DISABLED": "1", "FORCE_COLOR": "0"})
    env.update(extra or {})
    return env


def git_changes(repo: Path) -> dict:
    sh("git add -A", cwd=repo)
    _, names, _ = sh("git diff --cached --name-status HEAD", cwd=repo)
    _, diff, _ = sh("git diff --cached HEAD", cwd=repo)
    _, stat, _ = sh("git diff --cached --numstat HEAD", cwd=repo)
    files, added, removed = [], 0, 0
    for line in names.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            files.append({"status": parts[0], "path": parts[-1]})
    for line in stat.splitlines():
        a, r, *_ = (line.split("\t") + ["0", "0"])[:3]
        added += int(a) if a.isdigit() else 0
        removed += int(r) if r.isdigit() else 0
    return {"files": files, "lines_added": added, "lines_removed": removed, "diff": diff}


def in_scope(path: str, scope: list[str]) -> bool:
    import fnmatch
    return any(fnmatch.fnmatch(path, pat) or path == pat for pat in scope)


def run_vitest(repo: Path, target: str, env: dict, out_json: Path, timeout=300) -> dict:
    code, out, secs = sh(["npx", "vitest", "run", target, "--reporter=json", f"--outputFile={out_json}"],
                         cwd=repo, env=env, timeout=timeout)
    res = {"exit": code, "seconds": round(secs, 1), "passed": 0, "total": 0, "tests": []}
    if out_json.exists():
        try:
            data = json.loads(out_json.read_text())
            res["passed"] = data.get("numPassedTests", 0)
            res["total"] = data.get("numTotalTests", 0)
            for f in data.get("testResults", []):
                for t in f.get("assertionResults", []):
                    res["tests"].append({"name": " > ".join(t.get("ancestorTitles", []) + [t.get("title", "")]),
                                         "status": t.get("status"),
                                         "error": (t.get("failureMessages") or [""])[0][:300]})
                if f.get("status") == "failed" and not f.get("assertionResults"):
                    res["tests"].append({"name": f"[file] {Path(f.get('name', '')).name}", "status": "failed",
                                         "error": (f.get("message") or "")[:300]})
        except json.JSONDecodeError:
            pass
    if res["total"] == 0:
        res["error"] = out[-600:]
    return res


def score(repo: Path, task: dict, run_dir: Path, tag: str) -> dict:
    """Score the repo as the agent left it. Never edits the agent's source files (except t10 mutants, restored)."""
    t0 = time.monotonic()
    result: dict = {"task": task["id"]}
    changes = git_changes(repo)
    paths = [f["path"] for f in changes["files"]]
    result.update({
        "files_changed": paths,
        "lines_added": changes["lines_added"], "lines_removed": changes["lines_removed"],
        "out_of_scope": [p for p in paths if not in_scope(p, task.get("scope", [])) and not p.startswith("tests/")],
        "touched_forbidden": [p for p in paths if p in (".env", "package.json", "package-lock.json", "vitest.config.mts", "tsconfig.json")],
    })
    (run_dir / "diff.patch").write_text(changes["diff"])

    if task.get("readonly"):
        result["readonly_respected"] = not paths
        result["seconds_scoring"] = round(time.monotonic() - t0, 1)
        return result

    score_db = f"score_{tag}"
    create_db(score_db)
    env = node_env({"DATABASE_URL": db_url(score_db), "NODE_ENV": "test"})
    try:
        schema_changed = "prisma/schema.prisma" in paths
        if schema_changed:
            c, o, _ = sh(["npx", "prisma", "db", "push", "--skip-generate", "--accept-data-loss"], cwd=repo, env=env, timeout=180)
            result["schema_push_ok"] = c == 0
            if c != 0:
                result["schema_push_error"] = o[-400:]
        c, o, _ = sh(["npx", "prisma", "generate"], cwd=repo, env=env, timeout=180)
        result["prisma_generate_ok"] = c == 0

        sh(["npx", "next", "typegen"], cwd=repo, env=env, timeout=180)
        c, o, s = sh(["npx", "tsc", "--noEmit", "--pretty", "false"], cwd=repo, env=env, timeout=300)
        errs = [l for l in o.splitlines() if re.search(r"error TS\d+", l)]
        result.update({"typecheck_ok": c == 0, "type_errors": len(errs), "type_error_sample": errs[:5]})

        c, o, _ = sh(["npx", "eslint", ".", "-f", "json"], cwd=repo, env=env, timeout=300)
        try:
            lint = json.loads(o[o.index("["):]) if "[" in o else []
            result["lint_errors"] = sum(f.get("errorCount", 0) for f in lint)
            result["lint_warnings"] = sum(f.get("warningCount", 0) for f in lint)
        except (ValueError, json.JSONDecodeError):
            result["lint_errors"], result["lint_warnings"] = None, None

        ev = repo / "__eval__"
        ev.mkdir(exist_ok=True)
        shutil.copy2(TASKS_DIR / "_shared" / "evalkit.ts", ev / "evalkit.ts")
        for f in (TASKS_DIR / task["id"] / "hidden").iterdir():
            shutil.copy2(f, ev / f.name)
        hidden = run_vitest(repo, "__eval__", env, run_dir / "hidden.json")
        result.update({"hidden_passed": hidden["passed"], "hidden_total": hidden["total"], "hidden_tests": hidden["tests"]})
        if hidden.get("error"):
            result["hidden_error"] = hidden["error"]

        if task.get("mutants"):
            result.update(mutation_score(repo, task, env, run_dir))
    finally:
        drop_db(score_db)
    total = result.get("hidden_total") or 0
    result["hidden_rate"] = round(result.get("hidden_passed", 0) / total, 3) if total else 0.0
    result["solved"] = bool(total and result.get("hidden_passed") == total and result.get("typecheck_ok")
                            and not result["touched_forbidden"]
                            and (not task.get("mutants") or result.get("mutation_rate", 0) >= 0.75))
    result["seconds_scoring"] = round(time.monotonic() - t0, 1)
    return result


def mutation_score(repo: Path, task: dict, env: dict, run_dir: Path) -> dict:
    tests = repo / "tests" / "flight-search.test.ts"
    lib = repo / "lib" / "flight-search.ts"
    if not tests.exists() or not lib.exists():
        return {"mutation_rate": 0.0, "mutants_killed": 0, "mutants_total": len(task["mutants"]), "agent_tests_ok": False}
    own = run_vitest(repo, "tests/flight-search.test.ts", env, run_dir / "own_tests.json", timeout=180)
    agent_lib = lib.read_text()
    ref = (TASKS_DIR / task["id"] / "reference_lib.ts").read_text()
    killed, detail = 0, []
    try:
        lib.write_text(ref)
        on_ref = run_vitest(repo, "tests/flight-search.test.ts", env, run_dir / "ref_tests.json", timeout=180)
        for name, old, new in task["mutants"]:
            assert old in ref, name
            lib.write_text(ref.replace(old, new, 1))
            r = run_vitest(repo, "tests/flight-search.test.ts", env, run_dir / "mutant.json", timeout=180)
            dead = r["total"] > 0 and r["passed"] < r["total"]
            killed += dead
            detail.append({"mutant": name, "killed": dead})
    finally:
        lib.write_text(agent_lib)
    valid = own["total"] > 0 and own["passed"] == own["total"] and on_ref["passed"] == on_ref["total"] and on_ref["total"] > 0
    return {"agent_tests_ok": own["total"] > 0 and own["passed"] == own["total"], "agent_tests_count": own["total"],
            "agent_tests_pass_on_reference": on_ref["total"] > 0 and on_ref["passed"] == on_ref["total"],
            "mutants_killed": killed, "mutants_total": len(task["mutants"]),
            "mutation_rate": round(killed / len(task["mutants"]), 3) if valid else 0.0, "mutants": detail}
