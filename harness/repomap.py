"""Repository map: a compact, ranked outline of files and their symbols.

A 14B model can't read the whole repo, and on an M3 Pro every 1K prompt tokens
costs ~5-7 s, so the map is ranked (traceback locations first, then files whose
names or symbols match the task's words) and cut to a token budget.
"""

from __future__ import annotations

import ast
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .context import estimate_tokens

SOURCE_EXTS = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".go", ".rs", ".java", ".kt", ".rb",
    ".php", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".swift", ".scala", ".lua", ".sh",
}
SKIP_DIRS = {
    ".git", ".venv", "venv", "env", "node_modules", "__pycache__", "dist", "build", "target",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox", ".idea", ".vscode", ".harness",
}
MAX_FILE_BYTES = 300_000
STOPWORDS = set("""
a an the and or but if then else when while of to in on at by for with from into onto as is are was were be been
being it its this that these those there here should would could can cannot must not no yes do does did doesn't
dont don't has have had get gets got make makes made use uses used using fix fixes fixed bug bugs wrong right
please also some any all each every only just than too very more most less few many much like same other such
instead returns return value values give gives given work works working way new want need needs
def class self cls import none true false assert lambda async await pass elif except raise yield with global
function const let var func pub struct impl test tests error errors failed failure line lines file files
""".split())

_JS_PATTERNS = [
    re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*(\w+)\s*\(([^)]*)\)", re.M),
    re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+(\w+)", re.M),
    re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s*)?\(?([^)=]*)\)?\s*=>", re.M),
    re.compile(r"^\s*(?:export\s+)?(?:interface|type|enum)\s+(\w+)", re.M),
]
_GENERIC_PATTERNS = [
    re.compile(r"^\s*(?:pub\s+)?(?:async\s+)?fn\s+(\w+)\s*\(([^)]*)\)", re.M),  # rust
    re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?(\w+)\s*\(([^)]*)\)", re.M),  # go
    re.compile(r"^\s*(?:def|class|module)\s+(\w+)", re.M),  # ruby/python fallback
    re.compile(r"^\s*(?:public|private|protected|static|\s)*[\w<>\[\]]+\s+(\w+)\s*\(([^)]*)\)\s*\{", re.M),  # c-like
    re.compile(r"^\s*(?:public\s+|final\s+|abstract\s+)*(?:class|interface|struct)\s+(\w+)", re.M),
]


@dataclass
class RepoMap:
    text: str
    ranked_files: list[str]
    symbols: dict[str, list[str]]


def list_files(root: Path | str) -> list[str]:
    root = Path(root)
    files: list[str] = []
    if (root / ".git").exists():
        try:
            out = subprocess.run(
                ["git", "ls-files", "-co", "--exclude-standard"], cwd=root,
                capture_output=True, text=True, timeout=30, check=True,
            ).stdout.splitlines()
            files = [f for f in out if not any(part in SKIP_DIRS for part in Path(f).parts)]
        except (subprocess.SubprocessError, OSError):
            files = []
    if not files:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
            for name in sorted(filenames):
                files.append(Path(dirpath, name).relative_to(root).as_posix())
    keep = []
    for f in files:
        p = root / f
        if p.suffix in SOURCE_EXTS and p.is_file() and p.stat().st_size <= MAX_FILE_BYTES:
            keep.append(f)
    return sorted(keep)


def _arg_names(args: ast.arguments) -> str:
    names = [a.arg for a in args.posonlyargs + args.args if a.arg not in ("self", "cls")]
    if args.vararg:
        names.append("*" + args.vararg.arg)
    names += [a.arg for a in args.kwonlyargs]
    if args.kwarg:
        names.append("**" + args.kwarg.arg)
    return ", ".join(names)


def extract_symbols(path: str, text: str) -> list[str]:
    if path.endswith(".py"):
        try:
            tree = ast.parse(text)
        except SyntaxError:
            tree = None
        if tree is not None:
            out = []
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    out.append(f"def {node.name}({_arg_names(node.args)})")
                elif isinstance(node, ast.ClassDef):
                    methods = [
                        f"{n.name}({_arg_names(n.args)})" for n in node.body
                        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and not (n.name.startswith("__") and n.name != "__init__")
                    ]
                    out.append(f"class {node.name}: " + ", ".join(methods) if methods else f"class {node.name}")
                elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                    name = node.targets[0].id
                    if name.isupper():
                        out.append(f"{name} = ...")
            return out
    patterns = _JS_PATTERNS if Path(path).suffix in {".js", ".jsx", ".ts", ".tsx", ".mjs"} else _GENERIC_PATTERNS
    seen, out = set(), []
    for rx in patterns:
        for m in rx.finditer(text):
            name = m.group(1)
            if name in seen or name in {"if", "for", "while", "switch", "return", "catch"}:
                continue
            seen.add(name)
            args = m.group(2).strip() if m.lastindex and m.lastindex >= 2 and m.group(2) else ""
            out.append(f"{name}({' '.join(args.split())})" if args or "(" in m.group(0) else name)
    return out


def _split_identifier(word: str) -> list[str]:
    parts = []
    for chunk in re.split(r"[_\-.]+", word):
        parts += re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+", chunk)
    return [p.lower() for p in parts]


def task_terms(text: str) -> set[str]:
    terms: set[str] = set()
    for word in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text):
        whole = word.lower()
        if len(whole) >= 3 and whole not in STOPWORDS:
            terms.add(whole)
        for part in _split_identifier(word):
            if len(part) >= 3 and part not in STOPWORDS:
                terms.add(part)
    return terms


def _symbol_words(symbols: list[str]) -> set[str]:
    words: set[str] = set()
    for s in symbols:
        for ident in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", s):
            words.add(ident.lower())
            words.update(_split_identifier(ident))
    return words


def build_repo_map(
    root: Path | str, task_text: str, locations: list[tuple[str, int]] = (), max_tokens: int = 1500,
) -> RepoMap:
    root = Path(root)
    files = list_files(root)
    symbols: dict[str, list[str]] = {}
    for f in files:
        try:
            symbols[f] = extract_symbols(f, (root / f).read_text(errors="replace"))
        except OSError:
            symbols[f] = []
    terms = task_terms(task_text)
    loc_counts: dict[str, int] = {}
    for path, _ in locations:
        loc_counts[path] = loc_counts.get(path, 0) + 1

    def score(f: str) -> float:
        path_words = set(_split_identifier(Path(f).stem)) | {Path(f).stem.lower()}
        s = 100.0 * loc_counts.get(f, 0)
        s += 5.0 * len(terms & path_words)
        s += 3.0 * len(terms & _symbol_words(symbols[f]))
        if "test" in f.lower():
            s *= 0.5  # tests explain the bug; the fix usually lives in source
        return s

    ranked = sorted(files, key=lambda f: (-score(f), f))
    lines: list[str] = []
    used = 0
    footer_reserve = 15
    shown = 0
    for f in ranked:
        block = [f] + [f"  {s}" for s in symbols[f]]
        cost = estimate_tokens("\n".join(block) + "\n")
        if used + cost > max_tokens - footer_reserve:
            cost = estimate_tokens(f + "\n")
            if used + cost > max_tokens - footer_reserve:
                break
            block = [f]
        lines += block
        used += cost
        shown += 1
    if shown < len(ranked):
        lines.append(f"... {len(ranked) - shown} more files not shown")
    return RepoMap("\n".join(lines), ranked, symbols)
