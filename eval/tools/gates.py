"""Finish-gate checks shared by both harnesses (OpenCode runner loop and the Hermes pre_verify plugin):
the same `next typegen` + `tsc` that scoring uses, eslint fix-on-save, and compact error formatting. Stdlib only."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scoring import node_env, sh  # noqa: E402


TSC_LINE = re.compile(r"^(.+?)\((\d+),(\d+)\): error (TS\d+): (.*)$")


def gate_typecheck(repo: Path, run_dir: Path) -> list[dict]:
    """The same check scoring uses (next typegen, then tsc), with tsc's build info kept outside the repo."""
    env = node_env()
    sh([str(repo / "node_modules" / ".bin" / "next"), "typegen"], cwd=repo, env=env, timeout=120)
    _, out, _ = sh([str(repo / "node_modules" / ".bin" / "tsc"), "--noEmit", "--pretty", "false", "--incremental",
                    "--tsBuildInfoFile", str(run_dir / "gate.tsbuildinfo")], cwd=repo, env=env, timeout=180)
    errs = []
    for line in out.splitlines():
        m = TSC_LINE.match(line.strip())
        if not m:
            continue
        f, ln, col, code, msg = m.group(1), int(m.group(2)), int(m.group(3)), m.group(4), m.group(5)
        if f.startswith(".next/"):
            # Next's generated validator: name the route file whose exports do not match, not the generated file
            r = re.search(r'import\("([^"]+)"\)', msg)
            if r:
                target = os.path.relpath(r.group(1), repo)
                f = next((target + ext for ext in (".ts", ".tsx") if (repo / (target + ext)).exists()), target)
                ln, col = 1, 1
                msg = ("this file's exports do not match the types Next.js 16 expects (for example, params must be a Promise). "
                       + msg.replace(r.group(0), f'import("{target}")')[:300])
        errs.append({"file": f, "line": ln, "col": col, "code": code, "message": msg})
    return errs


UNUSED_RULES = {"@typescript-eslint/no-unused-vars", "no-unused-vars"}


def announced_next_step(text: str) -> str | None:
    """The agent's last line announces an action it did not take ("Next, I will read X.") -> that line, else None."""
    raw = [l.strip() for l in (text or "").strip().splitlines() if l.strip(" *_#>`-\t")]
    for line in reversed(raw[-3:]):  # the closing lines: an announcement may be followed by its own step heading/bullet
        bare = line.strip(" *_#>`-\t")
        if re.search(policy()["continue_pattern"], bare, re.I) or re.search(policy()["continue_step_pattern"], line.strip(" *_>`-\t"), re.I):
            return bare[:200]
    return None


def gate_lint(repo: Path, touched: list[str]) -> list[dict]:
    """eslint --fix on the files the agent changed (fix-on-save), then the errors it cannot fix."""
    files = [f for f in touched if re.search(r"\.(tsx?|jsx?|mjs)$", f) and (repo / f).exists() and not f.startswith("__eval__")]
    if not files:
        return []
    _, out, _ = sh([str(repo / "node_modules" / ".bin" / "eslint"), "--fix", "-f", "json", *files], cwd=repo, env=node_env(), timeout=180)
    try:
        data = json.loads(out[out.index("["):])
    except ValueError:
        return []
    errs = []
    for f in data:
        rel = os.path.relpath(f.get("filePath", ""), repo)
        for m in f.get("messages", []):
            # errors, plus unused variables/imports: the fixture has no lint warnings at all, so an unused name in a
            # touched file was left by the agent's own edit (night_v4 t01: `isAdmin` defined, never used, check wrong)
            if m.get("severity") == 2 or m.get("ruleId") in UNUSED_RULES:
                errs.append({"file": rel, "line": m.get("line") or 1, "col": m.get("column") or 1,
                             "code": m.get("ruleId") or "eslint", "message": m.get("message", "")[:200]})
    return errs


def format_tsc(errs: list[dict], repo: Path, touched: list[str], max_n: int = 8) -> str:
    """Errors grouped by file, files the agent changed first, each with its source line."""
    order = sorted(errs, key=lambda e: e["file"] not in touched)
    shown, parts = order[:max_n], []
    for f in dict.fromkeys(e["file"] for e in shown):
        try:
            src = (repo / f).read_text().splitlines()
        except OSError:
            src = []
        parts.append(f"{f}:")
        for e in (x for x in shown if x["file"] == f):
            mapped = e["message"].startswith("this file's exports")
            code_line = src[e["line"] - 1].strip() if 0 < e["line"] <= len(src) and not mapped else ""
            parts.append(f"  line {e['line']}: {e['code']} {e['message']}" + (f"\n    {e['line']}: {code_line}" if code_line else ""))
    if len(errs) > len(shown):
        parts.append(f"... and {len(errs) - len(shown)} more")
    return "\n".join(parts)


EXTS = ["", ".ts", ".tsx", ".js", ".jsx", ".mts", "/index.ts", "/index.tsx", "/index.js"]


def _resolves(repo: Path, rel: str) -> bool:
    return any((repo / (rel + e)).is_file() for e in EXTS)


def fix_imports(repo: Path, errs: list[dict]) -> list[dict]:
    """Deterministic codefix for TS2307 'Cannot find module X' where X clearly means a project file: a bare project
    path ('lib/prisma') or a wrong-depth relative path -> the '@/' alias path. Rewrites the import in place."""
    _, tracked, _ = sh("git ls-files --cached --others --exclude-standard", cwd=repo)
    files = [f for f in tracked.splitlines() if f]
    fixes = []
    for e in errs:
        m = re.match(r"Cannot find module '([^']+)'", e.get("message", "")) if e.get("code") == "TS2307" else None
        if not m:
            continue
        spec, src = m.group(1), repo / e["file"]
        if not src.is_file():
            continue
        target = None
        if not spec.startswith((".", "@", "/")):
            if not (repo / "node_modules" / spec.split("/")[0]).exists() and _resolves(repo, spec):
                target = spec
        if target is None:
            rest = re.sub(r"^(@/|(\.\.?/)+)", "", spec)
            hits = {re.sub(r"(/index)?\.(tsx?|jsx?|mts)$", "", f) for f in files
                    if rest and any(f == rest + x or f.endswith("/" + rest + x) for x in EXTS)}
            target = hits.pop() if len(hits) == 1 else None
        if target is None:
            continue
        text = src.read_text()
        new = re.sub(r"""(\bfrom\s+|\bimport\s*\(\s*|\brequire\s*\(\s*)(['"])""" + re.escape(spec) + r"\2",
                     lambda mm: f"{mm.group(1)}{mm.group(2)}@/{target}{mm.group(2)}", text)
        if new != text:
            src.write_text(new)
            fixes.append({"file": e["file"], "from": spec, "to": "@/" + target})
    return fixes + add_missing_imports(repo, errs)


IMPORTFIX_CLI = Path(__file__).resolve().parents[1] / "plugins" / "importfix_cli.ts"


def add_missing_imports(repo: Path, errs: list[dict]) -> list[dict]:
    """TS2304/TS2552 'Cannot find name X': the one import TypeScript's language service offers (the editor quick-fix),
    applied only when it offers exactly one; two candidate modules -> nothing (BAML's ambiguity rule). Import lines
    only: the CLI re-parses and refuses any fix that changes another statement. (night_v4 t05: `prisma` used without
    an import; the 9B ran out of time fixing it.)"""
    import subprocess
    want = [e for e in errs if e.get("code") in ("TS2304", "TS2552") and not str(e.get("file", "")).startswith(".next/")]
    if not want or not IMPORTFIX_CLI.exists():
        return []
    try:
        p = subprocess.run(["node", "--experimental-strip-types", "--no-warnings", str(IMPORTFIX_CLI)],
                           input=json.dumps({"repo": str(repo), "errors": want}), capture_output=True, text=True,
                           timeout=120, env=node_env())
        r = json.loads(p.stdout or "{}")
    except (subprocess.SubprocessError, ValueError, OSError):
        return []
    return [{"file": f["file"], "name": f["name"], "to": f["description"]} for f in r.get("fixes", [])]


# ---------------------------------------------------------------- shared policy (eval/plugins/policy.json)

POLICY_PATH = Path(__file__).resolve().parents[1] / "plugins" / "policy.json"
_POLICY: dict | None = None


def policy() -> dict:
    global _POLICY
    if _POLICY is None:
        _POLICY = json.loads(POLICY_PATH.read_text())
    return _POLICY


def prisma_errors(out: str) -> list[tuple[str, int]]:
    """(message, line) for each `error:` in `prisma validate` output."""
    lines = re.sub(r"\x1b\[[0-9;]*m", "", out or "").splitlines()
    res = []
    for i, line in enumerate(lines):
        m = re.match(r"\s*error:\s*(.*)", line)
        if m:
            at = [int(x.group(1)) for x in (re.search(r"-->\s+\S*?:(\d+)\s*$", y) for y in lines[i + 1:i + 3]) if x]
            res.append((m.group(1).strip(), at[0] if at else 1))
    return res


def prisma_pending(out: str) -> bool:
    """Every validation error is a dangling reference that a later edit completes (a half-added relation: a type not
    defined yet, or a relation whose opposite field is not there yet). Such a schema is written, not refused, because
    Prisma needs both sides of a relation and a model editing one place at a time can never get there (night_v4 t06)."""
    errs, pats = prisma_errors(out), policy().get("prisma_pending", [])
    return bool(errs) and all(any(p in m for p in pats) for m, _ in errs)


_PRISMA_MODEL = re.compile(r"^[ \t]*model[ \t]+(\w+)[ \t]*\{([^}]*)\}", re.M)
_PRISMA_FIELD = re.compile(r"^[ \t]+([A-Za-z_]\w*)[ \t]+[A-Za-z]", re.M)


def committed_fields_removed(repo: Path, rel: str, before: str, after: str) -> list[str]:
    """prisma_fields_removed limited to fields of the committed schema (git HEAD): existing code cannot use a field
    this session added (night_v4 t06: oc-q9b added and then removed Airline.bookings)."""
    c, head, _ = sh(["git", "show", f"HEAD:{rel}"], cwd=repo)  # stderr is merged into the output: use it only on success
    committed = set(prisma_fields_removed(head if c == 0 else "", after))
    return [f for f in prisma_fields_removed(before, after) if f in committed]


def prisma_fields_removed(before: str, after: str) -> list[str]:
    """Fields ("Flight.durationMins") of models in both schemas, present before and gone after (night_v4 t06: Qwen3
    replaced `basePrice`, then `durationMins`, while meaning to add `capacity`; every step validated). Same rule as
    guardrail-core.ts prismaFieldsRemoved."""
    models = lambda t: {n: set(_PRISMA_FIELD.findall(body)) for n, body in _PRISMA_MODEL.findall(t or "")}  # noqa: E731
    a = models(after)
    return sorted(f"{n}.{f}" for n, fs in models(before).items() if n in a for f in fs if f not in a[n])


def field_users(repo: Path, removed: list[str], limit: int = 5) -> list[str]:
    """Project code files (git-tracked or new, outside prisma/) that still use a removed field's name."""
    names = sorted({r.split(".", 1)[1] for r in removed})
    if not names:
        return []
    _, out, _ = sh("git ls-files --cached --others --exclude-standard", cwd=repo)
    alt = "|".join(map(re.escape, names))
    # a use is property-shaped (`.field`, `field:`, shorthand `{ field, }`), never the bare word: night_v4 t06 matched
    # "/bookings" URLs. Same pattern as the OpenCode plugin's fieldNote.
    rx = re.compile(r"\.(" + alt + r")\b|\b(" + alt + r")\s*:|[{,]\s*(" + alt + r")\s*[,}]")
    users = []
    for f in out.split():
        if re.search(r"\.(ts|tsx|js|jsx)$", f) and not f.startswith(("prisma/", "node_modules/", "__eval__/")):
            try:
                if rx.search((repo / f).read_text()):
                    users.append(f)
            except OSError:
                pass
    return users[:limit]


_PRISMA_BLOCK = re.compile(r"^[ \t]*(model|enum|type|view)[ \t]+(\w+)[ \t]*\{", re.M)


def prisma_removed(before: str, after: str) -> list[str]:
    """Blocks ("model User", "enum Role", ...) declared in `before` and gone from `after`. A schema that loses blocks
    and does not validate is NOT a half-added relation: its dangling references are the models it deleted (night_v4
    t06: Qwen3 wrote a 34-line file with only `model Booking` over the 151-line schema, and the pending rule let it
    through). Same rule as guardrail-core.ts prismaRemoved."""
    have = lambda t: {f"{k} {n}" for k, n in _PRISMA_BLOCK.findall(t or "")}  # noqa: E731
    return sorted(have(before) - have(after))


def gate_prisma(repo: Path) -> list[dict]:
    """Finish gate: a changed prisma/schema.prisma that does not validate (a half-added relation left unfinished)."""
    schema = repo / "prisma" / "schema.prisma"
    bin_ = repo / "node_modules" / ".bin" / "prisma"
    if not schema.exists() or not bin_.exists() or sh("git diff --quiet HEAD -- prisma/schema.prisma", cwd=repo)[0] == 0:
        return []
    env = node_env({"DATABASE_URL": os.environ.get("DATABASE_URL", "postgresql://guardrail@localhost:5432/guardrail")})
    c, out, _ = sh([str(bin_), "validate", "--schema", "prisma/schema.prisma"], cwd=repo, env=env, timeout=60)
    if c == 0:
        return []
    return [{"file": "prisma/schema.prisma", "line": ln, "col": 1, "code": "P1012", "message": m}
            for m, ln in prisma_errors(out)] or [{"file": "prisma/schema.prisma", "line": 1, "col": 1, "code": "P1012",
                                                  "message": "prisma validate failed"}]


def message(name: str, **values) -> str:
    """A model-facing message from the shared policy, so both harnesses say exactly the same thing."""
    return policy()["messages"][name].format(**values)


def judge_threshold(model: str):
    """Calibrated send-back threshold for a judge model (policy.json judge.thresholds), or None when the model's judge
    has not been calibrated or did not separate finished from unfinished diffs (then the judge gate stays off)."""
    return policy().get("judge", {}).get("thresholds", {}).get(model.split("/", 1)[-1])


def shell_decision(command: str):
    """('refuse', message) | ('rewrite', new_command) | None, from the shared shell rules."""
    for rule in policy()["shell"]:
        if not re.search(rule["match"], command) or (rule.get("unless") and re.search(rule["unless"], command)):
            continue
        if rule["action"] == "refuse":
            return "refuse", rule["message"]
        if rule["action"] == "rewrite":
            return "rewrite", re.sub(rule["pattern"], rule["replacement"], command, count=1)
    return None
