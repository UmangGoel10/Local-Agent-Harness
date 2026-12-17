"""Schema-aligned parsing (SAP) for tool calls a model wrote as text, after BAML's jsonish parser and coercer.

Two stages, as in BAML (engine/baml-lib/jsonish):
  1. parse: every candidate value in the text, leniently. Strict JSON, fenced blocks, <tool_call> tags, Qwen's XML call
     format (<function=name><parameter=key>...), bare {...} spans; the fixing parser accepts single quotes, unquoted
     keys, trailing commas, Python literals, comments, raw newlines and backtick strings, and closes what is unterminated.
  2. coerce: each candidate against the request's tool schemas. Tool names and argument keys are matched exactly, then
     case/punctuation-insensitively, then through aliases models carry over from other harnesses; values are coerced to
     the schema type. Every repair adds a flag, and the candidate with the fewest flags wins (BAML scores the same way).
     A candidate missing a required argument is rejected rather than guessed.
Standard library only.
"""
from __future__ import annotations

import json
import re

# ---------------------------------------------------------------- stage 1: lenient parsing


class _Fixer:
    """A forgiving JSON reader: returns the value it can make of `s` starting at `i`."""

    MAX_DEPTH = 100  # BAML caps recursion at 100 (jsonish/parser/entry.rs); a pathological reply must not crash us

    def __init__(self, s: str):
        self.s, self.i, self.fixes, self.depth = s, 0, 0, 0

    def ws(self):
        s = self.s
        while self.i < len(s):
            if s[self.i] in " \t\r\n,":  # stray commas are skipped like whitespace
                self.i += 1
            elif s.startswith("//", self.i):
                j = s.find("\n", self.i)
                self.i = len(s) if j < 0 else j + 1
                self.fixes += 1
            elif s.startswith("/*", self.i):
                j = s.find("*/", self.i + 2)
                self.i = len(s) if j < 0 else j + 2
                self.fixes += 1
            else:
                break

    def value(self, stop: str = ""):
        self.ws()
        if self.i >= len(self.s):
            return None
        c = self.s[self.i]
        if c in "{[":
            if self.depth >= self.MAX_DEPTH:  # too deep: keep the rest as text instead of recursing further
                rest, self.i = self.s[self.i:], len(self.s)
                self.fixes += 1
                return rest
            self.depth += 1
            try:
                return self.obj() if c == "{" else self.arr()
            finally:
                self.depth -= 1
        if c in "\"'`":
            return self.string(c)
        return self.bare(stop)

    def obj(self):
        self.i += 1
        out = {}
        while True:
            self.ws()
            if self.i >= len(self.s):
                self.fixes += 1  # unterminated object
                return out
            if self.s[self.i] == "}":
                self.i += 1
                return out
            c = self.s[self.i]
            if c in "\"'`":
                key = self.string(c)
                if c != '"':
                    self.fixes += 1
            else:
                m = re.compile(r"[A-Za-z_$][\w$-]*").match(self.s, self.i)
                if not m:
                    self.i += 1
                    self.fixes += 1
                    continue
                key, self.i = m.group(0), m.end()
                self.fixes += 1  # unquoted key
            self.ws()
            if self.i < len(self.s) and self.s[self.i] in ":=":
                self.i += 1
            else:
                self.fixes += 1
            out[str(key)] = self.value(stop=",}")

    def arr(self):
        self.i += 1
        out = []
        while True:
            self.ws()
            if self.i >= len(self.s):
                self.fixes += 1
                return out
            if self.s[self.i] == "]":
                self.i += 1
                return out
            before = self.i
            out.append(self.value(stop=",]"))
            if self.i == before:
                self.i += 1

    def string(self, q: str):
        s = self.s
        if q == "`" or s.startswith(q * 3, self.i):  # backtick / triple-quoted: raw multi-line text
            delim = q * 3 if s.startswith(q * 3, self.i) else q
            j = s.find(delim, self.i + len(delim))
            j = len(s) if j < 0 else j
            text = s[self.i + len(delim):j]
            self.i = min(len(s), j + len(delim))
            self.fixes += 1
            return text
        self.i += 1
        buf, raw_newline = [], False
        while self.i < len(s):
            c = s[self.i]
            if c == "\\" and self.i + 1 < len(s):
                n = s[self.i + 1]
                esc = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "/": "/", "\\": "\\", '"': '"', "'": "'"}
                if n == "u" and re.match(r"[0-9a-fA-F]{4}", s[self.i + 2:self.i + 6]):
                    buf.append(chr(int(s[self.i + 2:self.i + 6], 16)))
                    self.i += 6
                    continue
                buf.append(esc.get(n, "\\" + n))
                self.i += 2
                continue
            if c == q:
                # a quote followed by something that cannot follow a string is part of the text (BAML's heuristic)
                k = self.i + 1
                while k < len(s) and s[k] in " \t":
                    k += 1
                if k >= len(s) or s[k] in ",:}]\n\r":
                    self.i += 1
                    return "".join(buf)
                self.fixes += 1
            if c == "\n" and not raw_newline:
                raw_newline = True
                self.fixes += 1  # raw newlines inside a string: one repair, however many lines
            buf.append(c)
            self.i += 1
        self.fixes += 1  # unterminated string
        return "".join(buf)

    def bare(self, stop: str):
        s = self.s
        j = self.i
        while j < len(s) and s[j] not in (stop or ",}]") and s[j] != "\n":
            j += 1
        tok = s[self.i:j].strip()
        self.i = j
        low = tok.lower()
        if low in ("true", "false"):
            if tok not in ("true", "false"):
                self.fixes += 1
            return low == "true"
        if low in ("null", "none", "undefined"):
            if tok != "null":
                self.fixes += 1
            return None
        try:
            return int(tok)
        except ValueError:
            pass
        try:
            return float(tok)
        except ValueError:
            pass
        self.fixes += 1  # unquoted string
        return tok


def lenient(text: str):
    """(value, fixes) for the first value in text; fixes == 0 means it was valid JSON."""
    try:
        return json.loads(text), 0
    except (json.JSONDecodeError, ValueError):
        pass
    f = _Fixer(text.strip())
    v = f.value()
    return v, f.fixes + 1


FENCE = re.compile(r"```[\w-]*[ \t]*\n?(.*?)(?:```|$)", re.S)
TOOL_TAG = re.compile(r"<tool_call>\s*(.*?)\s*(?:</tool_call>|$)", re.S)
QWEN_XML = re.compile(r"<function=([\w.-]+)>(.*?)(?:</function>|$)", re.S)
QWEN_PARAM = re.compile(r"<parameter=([\w.-]+)>\n?(.*?)\n?(?:</parameter>|(?=<parameter=)|$)", re.S)


def _spans(text: str):
    """Top-level {...} spans (string-aware), including an unterminated last one."""
    depth, start, q, esc = 0, None, None, False
    for i, ch in enumerate(text):
        if q:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == q:
                q = None
            continue
        if ch in "\"`":
            q = ch
        elif ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}" and depth:
            depth -= 1
            if depth == 0 and start is not None:
                yield start, i + 1
                start = None
    if depth and start is not None:
        yield start, len(text)


def candidates(text: str):
    """Yield (start, end, value, parse_fixes, source) for everything in text that might be a tool call."""
    seen = set()
    for m in QWEN_XML.finditer(text):
        args = {k: v for k, v in QWEN_PARAM.findall(m.group(2))}
        yield m.start(), m.end(), {"name": m.group(1), "arguments": args}, 1, "qwen-xml"
        seen.add((m.start(), m.end()))
    for rx, src in ((TOOL_TAG, "tool_call-tag"), (FENCE, "fence")):
        for m in rx.finditer(text):
            if any(a <= m.start() < b for a, b in seen):
                continue
            body = m.group(1)
            for s, e in list(_spans(body)) or [(0, len(body))]:
                v, fx = lenient(body[s:e])
                if v is not None:
                    yield m.start(), m.end(), v, fx, src
            seen.add((m.start(), m.end()))
    for s, e in _spans(text):
        if any(a <= s < b for a, b in seen):
            continue
        v, fx = lenient(text[s:e])
        if v is not None:
            yield s, e, v, fx, "bare"


# ---------------------------------------------------------------- stage 2: schema-aligned coercion

TOOL_ALIASES = {
    "edit": ["edit_file", "str_replace", "str_replace_editor", "replace", "replace_in_file", "apply_edit", "modify_file", "update_file", "patch_file"],
    "read": ["read_file", "view", "view_file", "cat", "open_file", "open", "get_file"],
    "write": ["write_file", "create_file", "create", "save_file", "new_file", "write_to_file"],
    "shell": ["bash", "run", "terminal", "execute_command", "run_command", "exec", "sh", "cmd", "run_terminal_cmd"],
    "grep": ["search", "grep_search", "search_files", "search_code", "ripgrep", "rg", "find_in_files"],
    "glob": ["find_files", "list_files", "find", "ls", "list_dir", "list_directory", "file_search"],
}
KEY_ALIASES = {
    "path": ["file_path", "filepath", "file", "filename", "file_name", "target_file", "target", "absolute_path", "relative_path", "dir", "directory"],
    "oldString": ["old_string", "old_str", "old", "search", "find", "from", "original", "before", "old_text", "search_text", "target_text"],
    "newString": ["new_string", "new_str", "new", "replacement", "replace", "to", "after", "new_text", "replace_text", "updated"],
    "content": ["contents", "text", "code", "file_text", "data", "body", "source"],
    "command": ["cmd", "script", "shell_command", "bash_command", "commandline"],
    "pattern": ["query", "regex", "glob", "search_pattern", "glob_pattern", "q", "term"],
    "replaceAll": ["replace_all", "all", "global"],
}

_canon = lambda s: re.sub(r"[^a-z0-9]", "", str(s).lower())


def match_name(name: str, options: list[str], aliases: dict[str, list[str]]):
    """BAML match_string order: exact, then case/punctuation-insensitive, then aliases. -> (match, flags)"""
    if name in options:
        return name, 0
    c = _canon(name)
    hits = [o for o in options if _canon(o) == c]
    if len(hits) == 1:
        return hits[0], 1
    hits = [o for o in options if c in {_canon(a) for a in aliases.get(o, [])}]
    if len(hits) == 1:
        return hits[0], 2
    return None, 0


def coerce_value(v, schema: dict):
    """-> (value, flags) or raises ValueError when v cannot be this type."""
    t = schema.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), None)
    if t == "string":
        if isinstance(v, str):
            return v, 0
        if isinstance(v, (int, float, bool)):
            return json.dumps(v) if isinstance(v, bool) else str(v), 1
        if isinstance(v, list) and all(isinstance(x, str) for x in v):
            return "\n".join(v), 2  # lines given as an array
        raise ValueError("not a string")
    if t in ("integer", "number"):
        if isinstance(v, bool):
            raise ValueError("bool")
        if isinstance(v, (int, float)):
            return (int(v) if t == "integer" else v), 0
        if isinstance(v, str) and re.fullmatch(r"\s*-?\d+(\.\d+)?\s*", v):
            return (int(float(v)) if t == "integer" else float(v)), 1
        raise ValueError("not a number")
    if t == "boolean":
        if isinstance(v, bool):
            return v, 0
        if isinstance(v, str) and v.strip().lower() in ("true", "false", "yes", "no"):
            return v.strip().lower() in ("true", "yes"), 1
        raise ValueError("not a bool")
    if t == "array":
        if isinstance(v, list):
            return v, 0
        return [v], 1  # single -> array
    if t == "object":
        if isinstance(v, dict):
            return v, 0
        if isinstance(v, str):
            pv, fx = lenient(v)
            if isinstance(pv, dict):
                return pv, 1 + (fx > 0)
        raise ValueError("not an object")
    return v, 0


def coerce_args(args: dict, schema: dict):
    """Arguments aligned to one tool's schema -> (args, flags) or None when a required key is missing."""
    props = schema.get("properties") or {}
    required = schema.get("required") or []
    out, flags = {}, 0
    for k, v in args.items():
        key, f = match_name(k, list(props), KEY_ALIASES)
        if key is None:
            flags += 1  # extra key, dropped
            continue
        if key in out:
            flags += 1
            continue
        try:
            cv, cf = coerce_value(v, props[key])
        except ValueError:
            return None
        out[key] = cv
        flags += f + cf
    if any(r not in out for r in required):
        return None
    return out, flags


def _name_and_args(v):
    """Where models put the tool name and arguments, in the shapes seen across harnesses."""
    if not isinstance(v, dict):
        return None, None, 0
    fn = v.get("function") if isinstance(v.get("function"), dict) else {}
    name = v.get("name") or fn.get("name") or v.get("tool") or v.get("tool_name") or v.get("action")
    args = None
    for k in ("arguments", "parameters", "args", "input", "params", "tool_input", "action_input"):
        if k in v:
            args = v[k]
            break
    if args is None and "arguments" in fn:
        args = fn["arguments"]
    if isinstance(args, str):
        pv, _ = lenient(args)
        args = pv if isinstance(pv, dict) else None
    if name and args is None:
        rest = {k: x for k, x in v.items() if k not in ("name", "tool", "tool_name", "type", "id", "action")}
        return name, rest, 1
    if not name and len(v) == 1 and isinstance(next(iter(v.values())), dict):  # {"edit": {...}}
        (name, args), = v.items()
        return name, args, 1
    return name, args, 0


def coerce_call(v, tools: dict[str, dict]):
    """One candidate value -> (call, flags) for the best-fitting tool, or None. `tools` maps name -> JSON schema."""
    name, args, f0 = _name_and_args(v)
    if isinstance(v, dict) and not name:
        # no name: infer the tool from the arguments, only if exactly one schema fits (BAML's union matching)
        fits = [(t, r) for t, sc in tools.items() if (r := coerce_args(v, sc)) is not None]
        fits.sort(key=lambda x: x[1][1])
        if len(fits) == 1 or (len(fits) > 1 and fits[0][1][1] < fits[1][1][1]):
            return {"name": fits[0][0], "arguments": fits[0][1][0]}, fits[0][1][1] + 3
        return None
    if not isinstance(name, str) or not isinstance(args, dict):
        return None
    tool, f1 = match_name(name, list(tools), TOOL_ALIASES)
    if tool is None:
        return None
    r = coerce_args(args, tools[tool])
    if r is None:
        return None
    return {"name": tool, "arguments": r[0]}, f0 + f1 + r[1]


def extract_calls(text: str, tools: dict[str, dict], max_flags: int = 12):
    """All tool calls in text, best repair per span, in order -> (calls, remaining_text, total_flags)."""
    best: dict[tuple, tuple] = {}
    for s, e, v, fx, src in candidates(text):
        items = v if isinstance(v, list) else [v]
        got = [c for c in (coerce_call(it, tools) for it in items) if c]
        if not got:
            continue
        flags = fx + sum(f for _, f in got)
        if flags > max_flags:
            continue
        key = (s, e)
        if key not in best or flags < best[key][1]:
            best[key] = ([c for c, _ in got], flags)
    if not best:
        return [], text, 0
    # drop spans nested in a chosen span
    spans = sorted(best, key=lambda k: (k[0], -k[1]))
    chosen, end = [], -1
    for s, e in spans:
        if s >= end:
            chosen.append((s, e))
            end = e
    calls, rest, last, total = [], [], 0, 0
    for s, e in chosen:
        calls += best[(s, e)][0]
        total += best[(s, e)][1]
        rest.append(text[last:s])
        last = e
    rest.append(text[last:])
    return calls, "".join(rest).strip(), total
