"""SEARCH/REPLACE edit blocks: parse them out of model text and apply them to files.

Code is exchanged as plain text, never inside JSON: models write noticeably worse
code when it has to be escaped into JSON strings. Applying is tolerant of the
mistakes small models make most (trailing whitespace, a uniformly wrong indent
level) and strict about everything else (ambiguous or missing matches, paths
outside the repo, protected paths), returning a reason the model can act on.
"""

from __future__ import annotations

import difflib
import fnmatch
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

SEARCH_RE = re.compile(r"^\s*(?:<{3,9}|`{3}|~{3})\s*SEARCH\s*$")  # small models fuse the fence and marker
DIVIDER_RE = re.compile(r"^\s*={5,9}\s*$")
REPLACE_RE = re.compile(r"^\s*(?:>{3,9}|`{3})\s*REPLACE\s*$")
FENCE_RE = re.compile(r"^\s*(```|~~~)")
PATH_RE = re.compile(r"^[\w.\-/]+$")


@dataclass(frozen=True)
class EditBlock:
    path: str
    search: str
    replace: str


@dataclass
class FailedEdit:
    block: EditBlock
    reason: str


@dataclass
class ApplyResult:
    new_contents: dict[str, str] = field(default_factory=dict)
    originals: dict[str, str | None] = field(default_factory=dict)
    failed: list[FailedEdit] = field(default_factory=list)
    diff: str = ""

    @property
    def changed_paths(self) -> list[str]:
        return sorted(self.new_contents)


def _clean_path(line: str) -> str | None:
    s = line.strip()
    for prefix in ("File:", "file:", "Path:", "path:", "Filename:", "filename:"):
        if s.startswith(prefix):
            s = s[len(prefix):]
    s = s.strip().strip("`*#:\"' ").strip()
    if s and PATH_RE.match(s) and ("." in s or "/" in s):
        return os.path.normpath(s).replace(os.sep, "/")
    return None


def parse_blocks(text: str) -> list[EditBlock]:
    """Extract every SEARCH/REPLACE block. Raises ValueError on a malformed block."""
    lines = text.splitlines(keepends=True)
    blocks: list[EditBlock] = []
    candidate: str | None = None
    last_path: str | None = None
    i = 0
    while i < len(lines):
        line = lines[i]
        if SEARCH_RE.match(line):
            path = candidate or last_path
            if path is None:
                raise ValueError("an edit block is missing its file path (put the path on the line before the block)")
            search, replace = [], []
            i += 1
            while i < len(lines) and not DIVIDER_RE.match(lines[i]):
                search.append(lines[i])
                i += 1
            if i >= len(lines):
                raise ValueError(f"edit block for {path} has SEARCH but no ======= divider or >>>>>>> REPLACE end")
            i += 1
            while i < len(lines) and not REPLACE_RE.match(lines[i]):
                replace.append(lines[i])
                i += 1
            if i >= len(lines):
                raise ValueError(f"edit block for {path} is missing its >>>>>>> REPLACE end marker")
            blocks.append(EditBlock(path, _ensure_nl("".join(search)), _ensure_nl("".join(replace))))
            last_path = path
            candidate = None
        elif line.strip() and not FENCE_RE.match(line):
            candidate = _clean_path(line)
        i += 1
    return blocks


def parse_whole_files(text: str) -> list[tuple[str, str]]:
    """(path, code) for every fenced code block whose preceding line names a file.

    Used as a fallback when a reply has no SEARCH/REPLACE blocks: small models often
    answer with the whole corrected file instead.
    """
    out: list[tuple[str, str]] = []
    lines = text.splitlines(keepends=True)
    candidate = None
    i = 0
    while i < len(lines):
        line = lines[i]
        if FENCE_RE.match(line):
            body = []
            i += 1
            while i < len(lines) and not FENCE_RE.match(lines[i]):
                body.append(lines[i])
                i += 1
            if candidate:
                out.append((candidate, "".join(body)))
            candidate = None
        elif line.strip():
            candidate = _clean_path(line)
        i += 1
    return out


def _ensure_nl(s: str) -> str:
    return s if not s or s.endswith("\n") else s + "\n"


def _resolve(root: Path, rel: str) -> Path | None:
    root = root.resolve()
    target = (root / rel).resolve()
    if target != root and root not in target.parents:
        return None
    return target


def _leading(s: str) -> str:
    return s[: len(s) - len(s.lstrip())]


def _find_line_window(content_lines, search_lines, key):
    n = len(search_lines)
    wanted = [key(l) for l in search_lines]
    return [
        i for i in range(len(content_lines) - n + 1)
        if [key(l) for l in content_lines[i:i + n]] == wanted
    ]


def _replace_once(content: str, search: str, replace: str, path: str) -> tuple[str | None, str]:
    count = content.count(search)
    if count == 1:
        return content.replace(search, replace, 1), ""
    if count > 1:
        return None, f"SEARCH text matches {count} places in {path}; include more surrounding lines so it matches exactly one"

    c_lines = content.splitlines(keepends=True)
    s_lines = search.splitlines(keepends=True)
    r_lines = replace.splitlines(keepends=True)

    # 1) ignore trailing whitespace
    hits = _find_line_window(c_lines, s_lines, lambda l: l.rstrip())
    if len(hits) == 1:
        i = hits[0]
        return "".join(c_lines[:i] + r_lines + c_lines[i + len(s_lines):]), ""
    if len(hits) > 1:
        return None, f"SEARCH text matches {len(hits)} places in {path}; include more surrounding lines so it matches exactly one"

    # 2) ignore a uniform indentation offset (re-indent the replacement to match)
    hits = _find_line_window(c_lines, s_lines, lambda l: l.strip())
    good = []
    for i in hits:
        window = c_lines[i:i + len(s_lines)]
        deltas = {
            len(_leading(c)) - len(_leading(s))
            for c, s in zip(window, s_lines) if s.strip()
        }
        if len(deltas) == 1:
            good.append((i, deltas.pop(), window))
    if len(good) == 1:
        i, delta, window = good[0]
        first = next(c for c, s in zip(window, s_lines) if s.strip())
        pad = _leading(first)[:delta] if delta > 0 else ""
        fixed = []
        for l in r_lines:
            if not l.strip():
                fixed.append(l)
            elif delta > 0:
                fixed.append(pad + l)
            else:
                strip_n = min(-delta, len(_leading(l)))
                fixed.append(l[strip_n:])
        return "".join(c_lines[:i] + fixed + c_lines[i + len(s_lines):]), ""
    if len(good) > 1:
        return None, f"SEARCH text matches {len(good)} places in {path}; include more surrounding lines so it matches exactly one"

    first_line = next((l.strip() for l in s_lines if l.strip()), "")
    stripped = [l.strip() for l in c_lines if l.strip()]
    close = difflib.get_close_matches(first_line, stripped, n=3, cutoff=0.5)
    hint = ("; the closest lines in the file are:\n" + "\n".join(close)) if close else ""
    return None, f"SEARCH text was not found in {path}. It must copy the current file exactly{hint}"


def resolve_path(path: str, known_files: list[str]) -> str | None:
    """Map a slightly wrong path from the model to a real file.

    Small models copy placeholder prefixes ("path/to/minishop/cart.py") or give a bare
    file name ("tax.py"). Accept the longest suffix that names exactly one known file.
    """
    rel = os.path.normpath(path).replace(os.sep, "/").lstrip("./")
    known = set(known_files)
    if rel in known:
        return rel
    parts = rel.split("/")
    for i in range(1, len(parts)):
        suffix = "/".join(parts[i:])
        if suffix in known:
            return suffix
    matches = [f for f in known_files if f == rel or f.endswith("/" + rel)]
    return matches[0] if len(matches) == 1 else None


def apply_blocks(root: Path | str, blocks: list[EditBlock], protected: list[str] | tuple = (),
                 known_files: list[str] | None = None) -> ApplyResult:
    """Apply blocks in memory. Nothing is written to disk; see write_contents.

    With known_files, a path that doesn't exist is resolved to the one known file it
    plausibly means (see resolve_path) before giving up.
    """
    root = Path(root)
    res = ApplyResult()
    for block in blocks:
        rel = os.path.normpath(block.path).replace(os.sep, "/")
        if known_files and block.search.strip() and not (root / rel).exists():
            rel = resolve_path(rel, known_files) or rel
        target = _resolve(root, rel)
        if target is None or rel.startswith("../") or os.path.isabs(block.path):
            res.failed.append(FailedEdit(block, f"{block.path} is outside the repository"))
            continue
        if any(fnmatch.fnmatch(rel, pat) for pat in protected):
            res.failed.append(FailedEdit(block, f"{rel} is protected and must not be edited; change the source code instead"))
            continue
        if rel in res.new_contents:
            current = res.new_contents[rel]
        elif target.exists():
            current = target.read_text()
            res.originals[rel] = current
        else:
            current = None

        if not block.search.strip():
            if current is None:
                res.originals.setdefault(rel, None)
                res.new_contents[rel] = block.replace
            else:
                res.failed.append(FailedEdit(block, f"SEARCH is empty but {rel} already exists; copy the lines to change into SEARCH"))
            continue
        if current is None:
            res.failed.append(FailedEdit(block, f"{rel} does not exist; to create it, leave SEARCH empty"))
            continue
        new, reason = _replace_once(current, block.search, block.replace, rel)
        if new is None:
            res.failed.append(FailedEdit(block, reason))
        else:
            res.new_contents[rel] = new

    # drop files whose content ended up unchanged
    for rel in list(res.new_contents):
        if res.originals.get(rel) == res.new_contents[rel]:
            del res.new_contents[rel]
    res.diff = make_diff(res.originals, res.new_contents)
    return res


def make_diff(originals: dict[str, str | None], new_contents: dict[str, str]) -> str:
    parts = []
    for rel in sorted(new_contents):
        old = originals.get(rel) or ""
        parts.extend(difflib.unified_diff(
            old.splitlines(keepends=True), new_contents[rel].splitlines(keepends=True),
            fromfile=f"a/{rel}" if originals.get(rel) is not None else "/dev/null",
            tofile=f"b/{rel}",
        ))
    return "".join(parts)


def write_contents(root: Path | str, new_contents: dict[str, str]) -> None:
    root = Path(root)
    for rel, text in new_contents.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        if p.suffix == ".py":
            # Python validates .pyc by source mtime (1 s resolution) + size, so a same-size
            # edit within the same second would silently run the old code.
            for pyc in (p.parent / "__pycache__").glob(p.stem + ".*.pyc"):
                pyc.unlink(missing_ok=True)
