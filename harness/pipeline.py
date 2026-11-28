"""The orchestrator: run tests -> locate files -> edit -> apply -> test -> retry.

Deterministic code does the work a 7B-14B model is unreliable at (finding files
from tracebacks, running tests, applying patches, noticing loops); the model
makes the narrow decisions (which files, what change). Retries only append to
the conversation so the server can reuse its cached prompt prefix.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import prompts
from .context import estimate_messages, estimate_tokens, trim_middle
from .edits import EditBlock, apply_blocks, parse_blocks, parse_whole_files, resolve_path, write_contents
from .journal import Journal
from .llm import LLM, ChatResult
from .repomap import build_repo_map, list_files
from .runner import count_failures, extract_locations, run_command, summarize_test_output

NEED_FILE_RE = re.compile(r"^\s*NEED_FILE:\s*`?([\w./\-]+)`?\s*$", re.M)

Approver = Callable[[str], tuple[bool, str | None]]


@dataclass
class TaskConfig:
    task: str
    repo: Path
    test_cmd: str | None = None
    max_attempts: int = 3
    protected: list[str] = field(default_factory=list)
    max_files: int = 4
    locate: bool = True
    map_tokens: int = 1200
    file_tokens: int = 6000
    failure_tokens: int = 1000
    reference_tokens: int = 1200
    output_tokens: int = 2048
    max_file_requests: int = 3
    test_timeout: float = 300


@dataclass
class Report:
    run_id: str
    success: bool = False
    attempts: int = 0
    stop_reason: str = ""
    files_changed: list[str] = field(default_factory=list)
    located_files: list[str] = field(default_factory=list)
    llm_calls: int = 0
    prompt_tokens: int = 0
    output_tokens: int = 0
    llm_seconds: float = 0.0
    wall_seconds: float = 0.0
    test_runs: int = 0
    final_test_summary: str = ""
    calls: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items()}


def _is_test_path(rel: str) -> bool:
    name = Path(rel).name
    return "tests" in Path(rel).parts or name.startswith("test_") or name.endswith(("_test.py", ".test.js", ".spec.ts", ".test.ts"))


class Pipeline:
    def __init__(self, llm: LLM, cfg: TaskConfig, approve: Approver | None = None,
                 on_event: Callable[[str, dict], None] | None = None):
        self.llm = llm
        self.cfg = cfg
        self.repo = Path(cfg.repo).resolve()
        self.approve = approve or (lambda diff: (True, None))
        self.on_event = on_event
        self.journal = Journal(self.repo)
        self.report = Report(run_id=self.journal.run_id)
        self.messages: list[dict] = []
        self.best_failures: int | None = None

    # ---- plumbing -------------------------------------------------------
    def _event(self, kind: str, **data):
        self.journal.log(kind, **data)
        if self.on_event:
            self.on_event(kind, data)

    def _chat(self, step: str, messages: list[dict], schema: dict | None = None, max_tokens: int | None = None) -> ChatResult:
        self._event("llm_start", step=step, est_prompt_tokens=estimate_messages(messages))
        res = self.llm.chat(messages, schema=schema, max_tokens=max_tokens)
        r = self.report
        r.llm_calls += 1
        r.prompt_tokens += res.prompt_tokens
        r.output_tokens += res.output_tokens
        r.llm_seconds += res.wall_seconds
        stats = {"step": step, **res.stats()}
        r.calls.append(stats)
        self._event("llm_done", **stats)
        return res

    def _test(self):
        res = run_command(self.cfg.test_cmd, cwd=self.repo, timeout=self.cfg.test_timeout)
        self.report.test_runs += 1
        self._event("test", exit_code=res.exit_code, seconds=round(res.duration, 2))
        return res

    def _read(self, rel: str) -> str | None:
        p = self.repo / rel
        try:
            return p.read_text() if p.is_file() else None
        except (OSError, UnicodeDecodeError):
            return None

    # ---- steps ----------------------------------------------------------
    def _locate(self, failure: str, locations, repo_map) -> list[str]:
        cfg = self.cfg
        chosen: list[str] = []
        if cfg.locate:
            msgs = [{"role": "system", "content": prompts.LOCATE_SYSTEM},
                    {"role": "user", "content": prompts.locate_prompt(cfg.task, failure, repo_map.text, cfg.max_files)}]
            res = self._chat("locate", msgs, schema=prompts.locate_schema(cfg.max_files), max_tokens=400)
            try:
                picked = json.loads(res.content).get("files", [])
            except (json.JSONDecodeError, AttributeError):
                picked = re.findall(r"[\w./\-]+\.\w+", res.content)
            for f in picked:
                f = str(f).strip().lstrip("./")
                if self._read(f) is not None and f not in chosen and not _is_test_path(f):
                    chosen.append(f)
        # deterministic additions: source files named in the traceback, then relevant ranked files
        for rel, _ in locations:
            if not _is_test_path(rel) and rel not in chosen:
                chosen.append(rel)
        scores_positive = [f for f in repo_map.ranked_files if not _is_test_path(f)]
        terms_hit = set(repo_map.relevant) if hasattr(repo_map, "relevant") else None
        for f in scores_positive:
            if len(chosen) >= cfg.max_files:
                break
            if f not in chosen and (terms_hit is None or f in terms_hit):
                chosen.append(f)
        return chosen[: cfg.max_files + 2]

    def _gather(self, chosen: list[str], locations) -> tuple[dict[str, str], dict[str, str]]:
        cfg = self.cfg
        files: dict[str, str] = {}
        used = 0
        for rel in chosen:
            text = self._read(rel)
            if text is None:
                continue
            cost = estimate_tokens(text)
            if used + cost > cfg.file_tokens:
                if files:
                    continue
                text = trim_middle(text, cfg.file_tokens)
                cost = estimate_tokens(text)
            files[rel] = text
            used += cost
        refs: dict[str, str] = {}
        rused = 0
        for rel, _ in locations:
            if _is_test_path(rel) and rel not in refs:
                text = self._read(rel)
                if text is None:
                    continue
                text = trim_middle(text, cfg.reference_tokens - rused)
                rused += estimate_tokens(text)
                refs[rel] = text
                if rused >= cfg.reference_tokens:
                    break
        return files, refs

    def _fit(self, messages: list[dict]) -> list[dict]:
        """If the conversation outgrows the context window, shrink the oldest feedback turns."""
        limit = self.llm.num_ctx - self.cfg.output_tokens
        if estimate_messages(messages) <= limit:
            return messages
        msgs = [dict(m) for m in messages]
        for i in range(2, len(msgs) - 1):
            if estimate_messages(msgs) <= limit:
                break
            role = msgs[i]["role"]
            msgs[i]["content"] = "[earlier reply omitted to save space]" if role == "assistant" else "[earlier feedback omitted to save space]"
        self._event("context_compacted", est_tokens=estimate_messages(msgs))
        return msgs

    # ---- main loop ------------------------------------------------------
    def run(self) -> Report:
        start = time.monotonic()
        try:
            self._run()
        except Exception as e:  # report, don't crash the caller (CLI/eval)
            self.report.stop_reason = f"error: {type(e).__name__}: {e}"
            self._event("error", message=str(e))
        (self.journal.dir / "transcript.json").write_text(json.dumps(self.messages, indent=1))
        self._finalize_changed_files()
        self.report.wall_seconds = round(time.monotonic() - start, 2)
        self._event("done", **{k: v for k, v in self.report.to_dict().items() if k != "calls"})
        return self.report

    def _run(self):
        cfg, r = self.cfg, self.report
        failure, locations = "", []
        if cfg.test_cmd:
            base = self._test()
            self.best_failures = count_failures(base.output) if not base.ok else 0
            if not base.ok:
                failure = summarize_test_output(base.output, cfg.failure_tokens)
                locations = extract_locations(base.output, self.repo)
        repo_map = build_repo_map(self.repo, cfg.task + "\n" + failure, locations, cfg.map_tokens)
        repo_map.relevant = self._relevant(repo_map, cfg.task + "\n" + failure)

        chosen = self._locate(failure, locations, repo_map)
        files, refs = self._gather(chosen, locations)
        r.located_files = list(files)
        self._event("located", files=list(files), references=list(refs))

        messages = [
            {"role": "system", "content": prompts.edit_system(next(iter(files), "src/module.py"))},
            {"role": "user", "content": prompts.edit_prompt(cfg.task, cfg.test_cmd, failure, repo_map.text, files, refs)},
        ]
        self.messages = messages
        shown = set(files) | set(refs)
        known = list_files(self.repo)
        seen_edits: list[tuple] = []
        file_requests = 0
        last_summary = None

        while r.attempts < cfg.max_attempts:
            res = self._chat("edit", self._fit(messages), max_tokens=cfg.output_tokens)
            messages.append({"role": "assistant", "content": res.content})

            try:
                blocks = parse_blocks(res.content)
            except ValueError as e:
                r.attempts += 1
                messages.append({"role": "user", "content": prompts.feedback_prompt([], None, None, {}, parse_error=str(e))})
                continue

            if not blocks:
                blocks = self._whole_file_blocks(res.content, known)

            needs = NEED_FILE_RE.findall(res.content)
            if needs and not blocks and file_requests < cfg.max_file_requests:
                file_requests += 1
                parts = []
                for asked in needs:
                    rel = asked if self._read(asked) is not None else resolve_path(asked, known)
                    text = self._read(rel) if rel else None
                    if text is None:
                        parts.append(f"{asked} does not exist. Use a path exactly as it appears in the map.")
                    elif rel in shown:
                        parts.append(f"{rel} is already shown above; edit it using exactly that path.")
                    else:
                        parts.append(prompts.render_file(rel, trim_middle(text, cfg.file_tokens // 2)))
                        shown.add(rel)
                self._event("need_file", files=needs)
                messages.append({"role": "user", "content": "Here is what you asked for:\n\n" + "\n\n".join(parts) +
                                 "\n\nNow make the change with SEARCH/REPLACE blocks."})
                continue

            r.attempts += 1
            if not blocks:
                messages.append({"role": "user", "content": prompts.feedback_prompt([], None, None, {}, no_blocks=True)})
                continue

            key = tuple(blocks)
            if key in seen_edits:
                r.stop_reason = "stuck"
                self._event("stuck", reason="repeated an earlier edit")
                return
            seen_edits.append(key)

            applied = apply_blocks(self.repo, blocks, cfg.protected, known_files=known)
            failures = [f.reason for f in applied.failed]
            self._event("applied", changed=applied.changed_paths, failed=failures)

            rejected = None
            if applied.new_contents:
                ok, note = self.approve(applied.diff)
                if not ok:
                    rejected = note or ""
                    self._event("rejected", note=rejected)
                else:
                    self.journal.record(applied.originals, applied.changed_paths)
                    write_contents(self.repo, applied.new_contents)
                    for p in applied.changed_paths:
                        if p not in r.files_changed:
                            r.files_changed.append(p)
            elif not failures:
                r.stop_reason = "stuck"
                self._event("stuck", reason="edit changed nothing")
                return

            if rejected is not None or not applied.new_contents:
                messages.append({"role": "user", "content": prompts.feedback_prompt(failures, rejected, None, {})})
                continue

            if not cfg.test_cmd:
                if not failures:
                    r.success, r.stop_reason = True, "applied (no test command)"
                    return
                changed = {p: self._read(p) or "" for p in applied.changed_paths}
                messages.append({"role": "user", "content": prompts.feedback_prompt(failures, None, None, changed)})
                continue

            test = self._test()
            if test.ok:
                r.success, r.stop_reason = True, "tests pass"
                r.final_test_summary = summarize_test_output(test.output, 200)
                return
            summary = summarize_test_output(test.output, cfg.failure_tokens)
            r.final_test_summary = summary
            now = count_failures(test.output)
            if now is not None and self.best_failures is not None and now > self.best_failures:
                # keep the best state: a change that breaks more tests is undone, not built upon
                self._revert(applied)
                self._event("reverted", failures_before=self.best_failures, failures_after=now)
                messages.append({"role": "user", "content": prompts.reverted_prompt(
                    self.best_failures, now, summarize_test_output(test.output, cfg.failure_tokens // 2))})
                continue
            if now is not None:
                self.best_failures = now if self.best_failures is None else min(self.best_failures, now)
            if summary == last_summary and not applied.new_contents:
                r.stop_reason = "stuck"
                return
            last_summary = summary
            changed = {p: self._read(p) or "" for p in r.files_changed}
            messages.append({"role": "user", "content": prompts.feedback_prompt(failures, None, summary, changed)})

        r.stop_reason = r.stop_reason or "max attempts"

    def _whole_file_blocks(self, text: str, known: list[str]) -> list[EditBlock]:
        """Turn 'here is the whole fixed file' replies into full-replacement edits."""
        blocks = []
        for path, code in parse_whole_files(text):
            rel = path if self._read(path) is not None else resolve_path(path, known)
            original = self._read(rel) if rel else None
            if original is None:
                continue
            if len(code.splitlines()) >= max(3, 0.6 * len(original.splitlines())):
                blocks.append(EditBlock(rel, original, code))
        if blocks:
            self._event("whole_file", files=[b.path for b in blocks])
        return blocks

    def _revert(self, applied):
        restore = {p: applied.originals[p] for p in applied.changed_paths if applied.originals.get(p) is not None}
        write_contents(self.repo, restore)
        for p in applied.changed_paths:
            if applied.originals.get(p) is None and (self.repo / p).exists():
                (self.repo / p).unlink()

    def _finalize_changed_files(self):
        changed = []
        for rel, info in self.journal.manifest["files"].items():
            current = self._read(rel)
            if info["created"]:
                if current is not None:
                    changed.append(rel)
            elif current != (self.journal.dir / "backup" / rel).read_text():
                changed.append(rel)
        self.report.files_changed = sorted(changed)

    def _relevant(self, repo_map, text: str) -> list[str]:
        """Files whose path or symbols share a word with the task or failure."""
        from .repomap import _split_identifier, _symbol_words, task_terms
        terms = task_terms(text)
        out = []
        for f in repo_map.ranked_files:
            words = set(_split_identifier(Path(f).stem)) | {Path(f).stem.lower()} | _symbol_words(repo_map.symbols.get(f, []))
            if terms & words:
                out.append(f)
        return out
