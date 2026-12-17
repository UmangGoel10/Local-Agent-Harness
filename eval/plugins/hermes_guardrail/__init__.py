"""Hermes plugin: the harness-v2 deterministic layer for Hermes Agent, so both harnesses are compared on equal terms.

  pre_tool_call   repeat: the exact call already failed -> blocked with the earlier error
                  terminal: `prisma migrate|studio` blocked (no migrations, interactive); `vitest` -> `vitest run`
  post_tool_call  failed file-tool calls are remembered for the repeat rule; a successful schema.prisma change runs
                  `prisma validate` + `prisma generate` so the client types match (Hermes's own LSP/lint covers syntax)
  pre_verify      the finish gate, the same one the OpenCode runner uses (eval/tools/gates.py): typegen + tsc and
                  eslint fix-on-save, errors sent back at most EVAL_FINISH_GATE times; then the JEV-style judge gate
                  (eval/tools/judge.py) at most EVAL_JUDGE_GATE times; a coding turn with no file changed is sent back
                  EVAL_NUDGES times. Every stop is saved as stopN.patch.
Hooks never raise: Hermes fails pre_tool_call closed, so an error here would block the tool.
Configuration comes from the runner's environment: EVAL_REPO, EVAL_RUN_DIR, EVAL_TOOLS, EVAL_READONLY,
EVAL_FINISH_GATE, EVAL_JUDGE_GATE, EVAL_JUDGE_LOW, EVAL_NUDGES, EVAL_JUDGE_MODEL.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, os.environ.get("EVAL_TOOLS", str(Path(__file__).resolve().parents[2] / "tools")))

FILE_TOOLS = {"read_file", "write_file", "patch", "search_files"}


def _repo() -> Path:
    return Path(os.environ.get("EVAL_REPO") or os.getcwd())


def _run() -> Path:
    return Path(os.environ.get("EVAL_RUN_DIR") or os.getcwd())


def _log(**entry):
    try:
        with (_run() / "guardrail.jsonl").open("a") as f:
            f.write(json.dumps({"t": int(time.time() * 1000), **entry}) + "\n")
    except OSError:
        pass


def _state() -> dict:
    try:
        return json.loads((_run() / "hermes_guardrail.state.json").read_text())
    except (OSError, ValueError):
        return {"failed": {}, "gates": 0, "judged": 0, "nudges": 0}


def _save(st: dict):
    try:
        (_run() / "hermes_guardrail.state.json").write_text(json.dumps(st))
    except OSError:
        pass


def _key(tool: str, args) -> str:
    return tool + ":" + json.dumps(args or {}, sort_keys=True, default=str)


def _root_relative(p: str) -> str | None:
    """"/middleware.ts": a repo path written from the filesystem root -> "middleware.ts" (same rule as the OpenCode
    plugin's rootRelative: only when the absolute path does not exist, is outside the repo, and exists in the repo)."""
    repo = str(_repo())
    if not os.path.isabs(p) or p == repo or p.startswith(repo + os.sep) or os.path.exists(p):
        return None
    s = p.lstrip("/")
    if not s:
        return None
    if os.path.exists(os.path.join(repo, s)):
        return s
    # a NEW file ("/lib/prisma.ts", night_v4 t05): its top folder exists in the repo and not at the filesystem root
    top = s.split("/")[0]
    return s if "/" in s and os.path.exists(os.path.join(repo, top)) and not os.path.exists("/" + top) else None


def _prisma_gate(tool_name: str, args: dict) -> str | None:
    """Same rule as the OpenCode plugin's prismaGate: a schema edit that would not validate is refused before it is
    written. write_file: the new content; patch: an exact old_string -> new_string replacement (a patch Hermes would
    match only fuzzily is left to Hermes)."""
    import shutil
    import tempfile
    from gates import message
    from scoring import node_env, sh
    repo, path = _repo(), str(args.get("path"))
    target = Path(path) if os.path.isabs(path) else repo / path
    before = target.read_text() if target.exists() else ""
    _SCHEMA_PREV[os.path.relpath(str(target), str(repo))] = before  # for the removed-field note after the write
    if tool_name == "write_file":
        after = args.get("content")
    else:
        old, new = args.get("old_string"), args.get("new_string")
        if not isinstance(old, str) or not isinstance(new, str) or not target.exists():
            return None
        text = target.read_text()
        if text.count(old) != 1 and not args.get("replace_all"):
            return None
        after = text.replace(old, new) if args.get("replace_all") else text.replace(old, new, 1)
    if not isinstance(after, str):
        return None
    bin_ = repo / "node_modules" / ".bin" / "prisma"
    if not bin_.exists():
        return None
    d = tempfile.mkdtemp(prefix="guardrail-prisma-")
    try:
        tmp = Path(d) / "schema.prisma"
        tmp.write_text(after)
        env = node_env({"DATABASE_URL": os.environ.get("DATABASE_URL", "postgresql://guardrail@localhost:5432/guardrail")})
        c, out, _t = sh([str(bin_), "validate", "--schema", str(tmp)], cwd=repo, env=env, timeout=60)
        if c == 0:
            return None
        from gates import prisma_pending, prisma_removed
        removed = prisma_removed(before, after)  # removed models/enums are never a half-added relation
        if not removed and prisma_pending(out):  # written; transform_tool_result adds the note (night_v4 t06)
            _log(kind="prisma", pending=True, path=os.path.relpath(str(target), str(repo)))
            return None
        errors = "\n".join(l for l in re.sub(r"\x1b\[[0-9;]*m", "", out).splitlines()
                           if re.search(r"error|-->|\^|│|\d+ \|", l, re.I))
        errors = "\n".join(errors.splitlines()[:12]).replace(str(tmp), os.path.relpath(str(target), str(repo)))
        if removed:
            _log(kind="prisma", refused=True, removed=removed, path=os.path.relpath(str(target), str(repo)))
            return message("prisma_removed", path=os.path.relpath(str(target), str(repo)), names=", ".join(removed),
                           errors=errors)
        return message("prisma_refused", path=os.path.relpath(str(target), str(repo)), errors=errors)
    finally:
        shutil.rmtree(d, ignore_errors=True)


CODE = re.compile(r"\.(ts|tsx|js|jsx|mts|cts|mjs|cjs)$")


def _bracket_repair(args: dict) -> dict | None:
    """Same deterministic bracket repair as the OpenCode plugin (eval/plugins/repair_cli.ts runs guardrail-core.ts):
    an exact patch whose new_string is short of (or has one extra) bracket gets the one unambiguous fix the TypeScript
    parser accepts. Returns the repair, or None."""
    import subprocess
    path = str(args.get("path") or "")
    old, new = args.get("old_string"), args.get("new_string")
    if not CODE.search(path) or not isinstance(old, str) or not isinstance(new, str) or args.get("replace_all"):
        return None
    op = "import-insert" if not old.strip() else "brackets"
    repo = _repo()
    target = Path(path) if os.path.isabs(path) else repo / path
    if not target.exists():
        return None
    cli = Path(__file__).resolve().parent / "repair_cli.ts"
    if not cli.exists():
        cli = Path(os.environ.get("EVAL_TOOLS", "")).parent / "plugins" / "repair_cli.ts"
    req = json.dumps({"op": op, "repo": str(repo), "fileName": os.path.relpath(str(target), str(repo)),
                      "content": target.read_text(), "oldString": old, "newString": new})
    p = subprocess.run(["node", "--experimental-strip-types", "--no-warnings", str(cli)], input=req, capture_output=True,
                       text=True, timeout=30)
    try:
        r = json.loads(p.stdout or "{}")
    except ValueError:
        return None
    return r if r.get("status") == "repaired" else None


def _import_paths(args: dict, field: str) -> dict | None:
    """Same import-path step as the OpenCode plugin (repair_cli.ts op "import-paths" runs guardrail-core's fixImports and
    unresolvedImports): an import of a project file at the wrong path is re-pointed (one matching file only), and an
    import that still does not resolve gets a note on the tool result. Returns the modified field, or None."""
    import subprocess
    path, text = str(args.get("path") or ""), args.get(field)
    if not CODE.search(path) or not isinstance(text, str):
        return None
    repo = _repo()
    target = Path(path) if os.path.isabs(path) else repo / path
    rel = os.path.relpath(str(target), str(repo))
    old = args.get("old_string") if field == "new_string" else (target.read_text() if target.is_file() else "")
    cli = Path(__file__).resolve().parent / "repair_cli.ts"
    if not cli.exists():
        cli = Path(os.environ.get("EVAL_TOOLS", "")).parent / "plugins" / "repair_cli.ts"
    req = json.dumps({"op": "import-paths", "repo": str(repo), "fileName": rel, "content": "", "oldString": "",
                      "newString": "", "text": text, "oldText": old if isinstance(old, str) else ""})
    p = subprocess.run(["node", "--experimental-strip-types", "--no-warnings", str(cli)], input=req, capture_output=True,
                       text=True, timeout=30)
    try:
        r = json.loads(p.stdout or "{}")
    except ValueError:
        return None
    if r.get("status") != "ok":
        return None
    from gates import message
    notes = []
    if r.get("changes"):
        _log(kind="import-fix", path=rel, changes=r["changes"])
        notes.append(message("import_fixed", changes=", ".join(f"'{c['from']}' -> '{c['to']}'" for c in r["changes"])))
    if r.get("unresolved"):
        _log(kind="import-unresolved", path=rel, specs=r["unresolved"])
        notes.append(message("import_unresolved", path=rel, specs=", ".join(f"'{x}'" for x in r["unresolved"])))
    if notes:
        _NOTES[path] = "\n\n".join(([_NOTES[path]] if _NOTES.get(path) else []) + notes)
    return {field: r["text"]} if r.get("changes") else None


def _pre_tool_call(tool_name: str = "", args=None, **_):
    try:
        args = args if isinstance(args, dict) else {}
        if tool_name == "patch":
            fix = _bracket_repair(args)
            if fix and "oldString" in fix:  # imports with an empty old_string, anchored after the last import
                _log(kind="import-insert", path=str(args.get("path")))
                mod = {"old_string": fix["oldString"], "new_string": fix["newString"]}
                return {"action": "modify", "args": {**mod, **(_import_paths({**args, **mod}, "new_string") or {})}}
            if fix:
                _log(kind="bracket-repair", added=fix.get("added"), removed=fix.get("removed"), where=fix.get("where"),
                     path=str(args.get("path")))
                mod = {"new_string": fix["newString"]}
                return {"action": "modify", "args": {**mod, **(_import_paths({**args, **mod}, "new_string") or {})}}
        field = {"patch": "new_string", "write_file": "content"}.get(tool_name)
        if tool_name in FILE_TOOLS and isinstance(args.get("path"), str):
            fixed = _root_relative(args["path"])
            if fixed:
                _log(kind="path", tool=tool_name, frm=args["path"], to=fixed)
                mod = {"path": fixed}
                return {"action": "modify", "args": {**mod, **((_import_paths({**args, **mod}, field) or {}) if field else {})}}
        imp = _import_paths(args, field) if field else None
        if tool_name == "terminal" and isinstance(args.get("command"), str):
            from gates import shell_decision  # shared rules: eval/plugins/policy.json
            cmd = args["command"]
            d = shell_decision(cmd)
            if d and d[0] == "refuse":
                _log(kind="shell", refused=True, command=cmd[:120])
                return {"action": "block", "message": d[1]}
            if d and d[0] == "rewrite":
                _log(kind="shell-rewrite", frm=cmd[:120], to=d[1][:120])
                return {"action": "modify", "args": {"command": d[1]}}
        if tool_name in ("write_file", "patch") and str(args.get("path") or "").endswith(".prisma"):
            refusal = _prisma_gate(tool_name, args)
            if refusal:
                st = _state()
                st["failed"][_key(tool_name, args)] = refusal[:600]
                _save(st)
                _log(kind="prisma", refused=True, path=str(args.get("path")))
                return {"action": "block", "message": refusal}
        if tool_name in FILE_TOOLS:
            prior = _state()["failed"].get(_key(tool_name, args))
            if prior:
                _log(kind="repeat", refused=True, tool=tool_name)
                from gates import message
                return {"action": "block", "message": message("repeat", tool=tool_name, prior=prior)}
        if imp:
            return {"action": "modify", "args": imp}
    except Exception as ex:  # never block a tool because of the guardrail itself
        _log(kind="hook-error", hook="pre_tool_call", error=repr(ex)[:200])
    return None


_SCHEMA_PREV: dict = {}  # schema path -> content before the current write (post_tool_call's removed-field note)
_NOTES: dict = {}  # tool_call_id (or path) -> harness note appended to that tool's result by _transform_tool_result


def _transform_tool_result(tool_name: str = "", args=None, result=None, tool_call_id=None, **_):
    """The schema notes OpenCode's plugin appends to a schema write's result (valid and regenerated, or pending)."""
    try:
        args = args if isinstance(args, dict) else {}
        by_id = _NOTES.pop(tool_call_id, None) if tool_call_id else None
        by_path = _NOTES.pop(str(args.get("path") or ""), None)  # both keys go, so no stale note is left behind
        note = by_id or by_path
        if note and isinstance(result, str):
            return result + "\n\n" + note
    except Exception as ex:
        _log(kind="hook-error", hook="transform_tool_result", error=repr(ex)[:200])
    return None


def _post_tool_call(tool_name: str = "", args=None, result="", tool_call_id=None, **_):
    try:
        args = args if isinstance(args, dict) else {}
        if tool_name not in FILE_TOOLS:
            return
        try:
            data = json.loads(result) if isinstance(result, str) else (result or {})
        except ValueError:
            data = {}
        err = data.get("error") if isinstance(data, dict) else None
        st = _state()
        if tool_name == "read_file" and not err and args.get("path"):
            rel = os.path.relpath(os.path.join(str(_repo()), str(args["path"])), str(_repo())) if not os.path.isabs(str(args["path"])) else os.path.relpath(str(args["path"]), str(_repo()))
            st.setdefault("read", [])
            if rel not in st["read"]:
                st["read"].append(rel)
        if err:
            st["failed"][_key(tool_name, args)] = str(err)[:600]
        elif tool_name in ("write_file", "patch"):
            st["failed"] = {}  # something changed: earlier failures may now succeed
            path = str(args.get("path") or "")
            if path.endswith(".prisma"):
                from scoring import node_env, sh
                bin_ = _repo() / "node_modules" / ".bin" / "prisma"
                env = node_env({"DATABASE_URL": os.environ.get("DATABASE_URL", "postgresql://guardrail@localhost:5432/guardrail")})
                c, _o, _t = sh([str(bin_), "validate", "--schema", "prisma/schema.prisma"], cwd=_repo(), env=env, timeout=60)
                g = sh([str(bin_), "generate"], cwd=_repo(), env=env, timeout=120)[0] if c == 0 else None
                from gates import message, prisma_pending
                keys = [k for k in (tool_call_id, path) if k]  # transform_tool_result looks up either
                note = None
                if c == 0 and g == 0:
                    note = message("prisma_valid")
                elif c != 0 and prisma_pending(_o):
                    errs = "\n".join(l for l in re.sub(r"\x1b\[[0-9;]*m", "", _o).splitlines()
                                     if re.search(r"error|-->", l, re.I) and not re.search(r"Error code|Validation Error Count|validate wasm", l))
                    note = message("prisma_pending", path="prisma/schema.prisma", errors="\n".join(errs.splitlines()[:12]))
                from gates import committed_fields_removed, field_users
                rel = os.path.relpath(path, str(_repo())) if os.path.isabs(path) else path
                prev = _SCHEMA_PREV.pop(rel, None)
                removed = (committed_fields_removed(_repo(), rel, prev, (_repo() / rel).read_text())
                           if prev is not None and (_repo() / rel).exists() else [])
                users = field_users(_repo(), removed) if removed else []
                if users:  # same note as the OpenCode plugin's fieldNote (night_v4 t06)
                    _log(kind="prisma-field-removed", removed=removed, users=users, path=rel)
                    note = (note + "\n\n" if note else "") + message("prisma_field_removed", fields=", ".join(removed), path=rel,
                                                                    them="them" if len(removed) > 1 else "it", files=", ".join(users))
                for k in keys if note else []:
                    _NOTES[k] = note
                _log(kind="prisma", valid=c == 0, generated=g == 0, pending=c != 0 and prisma_pending(_o))
        _save(st)
    except Exception as ex:
        _log(kind="hook-error", hook="post_tool_call", error=repr(ex)[:200])


def _pre_verify(final_response: str = "", model: str = "", **_):
    try:
        if os.environ.get("EVAL_READONLY") == "1":
            return None
        from gates import fix_imports, format_tsc, gate_lint, gate_prisma, gate_typecheck, message
        from scoring import sh
        repo, run = _repo(), _run()
        st = _state()
        _, status, _ = sh("git status --porcelain --untracked-files=all", cwd=repo)
        touched = [l[3:].strip().strip('"') for l in status.splitlines() if l.strip()]
        changed = [t for t in touched if t not in (".env",) and not t.endswith(".tsbuildinfo")]
        if not changed:
            if st["nudges"] < int(os.environ.get("EVAL_NUDGES", "0")):
                st["nudges"] += 1
                _save(st)
                _log(kind="nudge")
                return {"action": "continue", "message": message("nudge")}
            return None
        sh("git add -A -N", cwd=repo)
        n = len(list(run.glob("stop*.patch"))) + 1
        (run / f"stop{n}.patch").write_text(sh("git diff HEAD --binary", cwd=repo)[1])
        if st["gates"] < int(os.environ.get("EVAL_FINISH_GATE", "0")):
            lint = gate_lint(repo, touched) + gate_prisma(repo)
            errs = gate_typecheck(repo, run)
            fixed = fix_imports(repo, errs)
            if fixed:
                errs = gate_typecheck(repo, run)
            _log(kind="finish-gate", errors=len(errs), lint_errors=len(lint), import_fixes=len(fixed))
            errs = errs + lint
            if errs:
                st["gates"] += 1
                _save(st)
                return {"action": "continue", "message": message("finish_gate", count=len(errs), errors=format_tsc(errs, repo, touched))}
        # same time guard as the OpenCode runner: no send-back with under 120 s left
        deadline = float(os.environ.get("EVAL_DEADLINE", "0") or 0)
        if st["judged"] < int(os.environ.get("EVAL_JUDGE_GATE", "0")) and (not deadline or deadline - time.time() > 120):
            import judge
            _, diff, _ = sh("git diff HEAD", cwd=repo)
            task = os.environ.get("EVAL_TASK_TEXT", "")
            low_th = float(os.environ.get("EVAL_JUDGE_LOW", "0.2"))
            v = judge.review(os.environ.get("EVAL_JUDGE_MODEL") or model, task, diff, only_below=low_th)
            per = sorted(v.get("per_requirement", []), key=lambda x: x["p"])
            low = []
            if v["p_overall"] < float(os.environ.get("EVAL_JUDGE_LOW", "0.2")):
                low = [x["requirement"] for x in per if x["p"] < 0.5][:3] or [x["requirement"] for x in per[:1]] or ["the task as a whole"]
            _log(kind="judge", p_overall=round(v["p_overall"], 3), p_req=[round(x["p"], 3) for x in per], sent_back=bool(low))
            st["judged"] += 1
            _save(st)
            if low:
                hinted = [f for f in os.environ.get("EVAL_HINT_FILES", "").split(",") if f]
                todo = [f for f in hinted if f not in set(st.get("read", [])) | set(touched)]
                files_note = message("judge_files", files=", ".join(todo)) if 0 < len(todo) <= 8 else ""
                return {"action": "continue", "message": message("judge", requirements="\n".join(f"- {x}" for x in low),
                                                                 files_note=files_note)}
    except Exception as ex:
        _log(kind="hook-error", hook="pre_verify", error=repr(ex)[:300])
    return None


def register(ctx) -> None:
    ctx.register_hook("pre_tool_call", _pre_tool_call)
    ctx.register_hook("post_tool_call", _post_tool_call)
    ctx.register_hook("transform_tool_result", _transform_tool_result)
    ctx.register_hook("pre_verify", _pre_verify)
