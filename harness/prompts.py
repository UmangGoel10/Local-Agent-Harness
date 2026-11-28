"""Prompts, kept short on purpose: every token here is re-read on every call."""

from __future__ import annotations

from pathlib import Path

EDIT_SYSTEM_TEMPLATE = """You are a careful senior engineer fixing code in a repository. You change files only with SEARCH/REPLACE blocks.

Block format (the file's path, exactly as shown, goes on the line before the block):
{example_path}
<<<<<<< SEARCH
lines copied exactly from the current file
=======
the replacement lines
>>>>>>> REPLACE

Rules:
- SEARCH must match the current file exactly, character for character, including indentation. Keep it small: the lines that change plus a line or two around them.
- Prefer several small blocks over one big block. To create a new file, use an empty SEARCH section.
- Never edit test files. Fix the source code so the tests pass.
- If you must see a file that is not shown, reply with only this line: NEED_FILE: <path from the map>
- First explain the cause in one or two sentences. Then give the blocks. Nothing else."""


def edit_system(example_path: str = "src/module.py") -> str:
    return EDIT_SYSTEM_TEMPLATE.replace("{example_path}", example_path)


EDIT_SYSTEM = edit_system()

LOCATE_SYSTEM = (
    "You decide which source files must be read to complete a coding task in a repository. "
    "Answer with JSON only."
)


def locate_schema(max_files: int) -> dict:
    return {
        "type": "object",
        "properties": {
            "reason": {"type": "string"},
            "files": {"type": "array", "items": {"type": "string"}, "maxItems": max_files},
        },
        "required": ["reason", "files"],
    }


def locate_prompt(task: str, failure: str, repo_map: str, max_files: int) -> str:
    parts = [f"Task: {task}"]
    if failure:
        parts.append(f"Current test failure:\n{failure}")
    parts.append(f"Repository map (files and the functions/classes in them):\n{repo_map}")
    parts.append(
        f"Which files (at most {max_files}) contain the code that must change, or must be read to change it? "
        "Use exact paths from the map. Put the most likely file first."
    )
    return "\n\n".join(parts)


def _lang(path: str) -> str:
    return {".py": "python", ".js": "javascript", ".ts": "typescript", ".go": "go", ".rs": "rust"}.get(
        Path(path).suffix, "")


def render_file(path: str, text: str) -> str:
    return f"{path}\n```{_lang(path)}\n{text.rstrip()}\n```"


def edit_prompt(task: str, test_cmd: str | None, failure: str, repo_map: str,
                files: dict[str, str], references: dict[str, str]) -> str:
    parts = [f"Task: {task}"]
    if failure:
        parts.append(f"Current test failure (from `{test_cmd}`):\n{failure}")
    elif test_cmd:
        parts.append(f"The tests (`{test_cmd}`) currently pass; they must still pass after your change.")
    parts.append(f"Other files in the repository (ask with NEED_FILE if you need one):\n{repo_map}")
    if references:
        parts.append("Tests, for reference only (do not edit):\n\n" +
                     "\n\n".join(render_file(p, t) for p, t in references.items()))
    parts.append("Files you can edit:\n\n" + "\n\n".join(render_file(p, t) for p, t in files.items()))
    parts.append("Make the change now with SEARCH/REPLACE blocks.")
    return "\n\n".join(parts)


def feedback_prompt(apply_failures: list[str], rejected: str | None, test_summary: str | None,
                    changed: dict[str, str], parse_error: str | None = None, no_blocks: bool = False) -> str:
    parts = []
    if parse_error:
        parts.append(f"Your reply could not be parsed: {parse_error}. Every block needs SEARCH, ======= and >>>>>>> REPLACE lines.")
    if no_blocks:
        parts.append("Your reply contained no SEARCH/REPLACE blocks. Reply with blocks that make the change.")
    if rejected is not None:
        parts.append("The user rejected that change and did not apply it." +
                     (f" Their feedback: {rejected}" if rejected else ""))
    if apply_failures:
        parts.append("These blocks could not be applied:\n" + "\n".join(f"- {r}" for r in apply_failures))
    if test_summary is not None:
        parts.append(f"The tests still fail:\n{test_summary}")
    if changed:
        parts.append("Current content of the files you changed:\n\n" +
                     "\n\n".join(render_file(p, t) for p, t in changed.items()))
    parts.append("Fix the remaining problem with new SEARCH/REPLACE blocks that match the current file content.")
    return "\n\n".join(parts)


def reverted_prompt(before: int, after: int, summary: str) -> str:
    return (f"Your last change made more tests fail ({before} failing before it, {after} after), so it was "
            f"reverted: the files are back to how they were before that change.\n\nWhat it broke:\n{summary}\n\n"
            "Try a different, smaller fix with SEARCH/REPLACE blocks against the earlier file content.")
