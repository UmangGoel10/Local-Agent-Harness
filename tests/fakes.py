"""Test utilities: a scripted model that replays responses and records every call."""

import json

from harness.llm import ChatResult


class ScriptedLLM:
    model = "scripted"
    num_ctx = 16384

    def __init__(self, edit_responses, locate_files=None):
        self.edit_responses = list(edit_responses)
        self.locate_files = locate_files
        self.calls = []  # (messages copy, schema)

    def chat(self, messages, schema=None, max_tokens=None):
        self.calls.append(([dict(m) for m in messages], schema))
        if schema is not None:
            files = self.locate_files if self.locate_files is not None else []
            return ChatResult(json.dumps({"reason": "scripted", "files": files}), 10, 5, 0.1, 0.1, 0.2)
        if not self.edit_responses:
            raise AssertionError("ScriptedLLM ran out of responses")
        r = self.edit_responses.pop(0)
        text = r(messages) if callable(r) else r
        return ChatResult(text, 100, 50, 0.5, 1.0, 1.5)

    @property
    def edit_calls(self):
        return [m for m, s in self.calls if s is None]


def block(path, search, replace):
    return f"{path}\n<<<<<<< SEARCH\n{search}=======\n{replace}>>>>>>> REPLACE\n"
