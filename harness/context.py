"""Token budgeting helpers.

Ollama exposes no tokenizer endpoint, so we estimate conservatively (3 chars per
token; real code tokenizes at ~3.5-4) and log the real prompt_eval_count from
every response so the estimate can be checked against reality.
"""

from __future__ import annotations

import math

CHARS_PER_TOKEN = 3.0


def estimate_tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def estimate_messages(messages: list[dict]) -> int:
    # ~4 tokens of chat-template overhead per message
    return sum(estimate_tokens(m.get("content", "")) + 4 for m in messages)


def trim_middle(text: str, max_tokens: int) -> str:
    """Keep the head and tail of text within max_tokens, marking what was cut."""
    if estimate_tokens(text) <= max_tokens:
        return text
    max_chars = int(max_tokens * CHARS_PER_TOKEN) - 40
    half = max(max_chars // 2, 1)
    lines = text.splitlines()
    head, used = [], 0
    for line in lines:
        if used + len(line) + 1 > half:
            break
        head.append(line)
        used += len(line) + 1
    tail, used = [], 0
    for line in reversed(lines[len(head):]):
        if used + len(line) + 1 > half:
            break
        tail.append(line)
        used += len(line) + 1
    tail.reverse()
    omitted = len(lines) - len(head) - len(tail)
    if not head and not tail:  # one giant line
        return text[:half] + f"\n... [{len(text) - 2 * half} chars omitted] ...\n" + text[-half:]
    return "\n".join(head + [f"... [{omitted} lines omitted] ..."] + tail)
