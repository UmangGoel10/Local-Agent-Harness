"""python3 eval/tools/test_sap.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from sap import extract_calls, lenient  # noqa: E402

TOOLS = {
    "edit": {"type": "object", "properties": {"path": {"type": "string"}, "oldString": {"type": "string"},
             "newString": {"type": "string"}, "replaceAll": {"type": "boolean"}}, "required": ["path", "oldString", "newString"]},
    "read": {"type": "object", "properties": {"path": {"type": "string"}, "offset": {"type": "integer"}, "limit": {"type": "integer"}}, "required": ["path"]},
    "write": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]},
    "shell": {"type": "object", "properties": {"command": {"type": "string"}, "timeout": {"type": "number"}}, "required": ["command"]},
    "glob": {"type": "object", "properties": {"pattern": {"type": "string"}}, "required": ["pattern"]},
}


def one(text):
    calls, rest, flags = extract_calls(text, TOOLS)
    assert len(calls) == 1, (text, calls)
    return calls[0], rest, flags


# strict JSON in a fence (what the old proxy handled)
c, rest, f = one('Let me read it.\n```json\n{"name": "read", "arguments": {"path": "middleware.ts"}}\n```')
assert c == {"name": "read", "arguments": {"path": "middleware.ts"}} and rest == "Let me read it." and f == 0

# Hermes/Qwen tag, snake_case keys, alias tool name
c, _, f = one('<tool_call>\n{"name": "edit_file", "arguments": {"file_path": "a.ts", "old_string": "x", "new_string": "y"}}\n</tool_call>')
assert c == {"name": "edit", "arguments": {"path": "a.ts", "oldString": "x", "newString": "y"}}, c

# Qwen3-Coder XML format with multi-line values
c, _, _ = one("<function=edit>\n<parameter=path>\nlib/a.ts\n</parameter>\n<parameter=oldString>\nconst a = 1;\nconst b = 2;\n</parameter>\n<parameter=newString>\nconst a = 3;\n</parameter>\n</function>")
assert c["arguments"] == {"path": "lib/a.ts", "oldString": "const a = 1;\nconst b = 2;", "newString": "const a = 3;"}, c

# single quotes, unquoted keys, trailing comma, Python True
c, _, f = one("{name: 'edit', arguments: {path: 'a.ts', oldString: 'x', newString: 'y', replaceAll: True,},}")
assert c["arguments"]["replaceAll"] is True and f > 0, c

# backtick multi-line string (JS template literal) and raw newlines inside a quoted string
c, _, _ = one('{"name": "write", "arguments": {"path": "lib/p.ts", "content": `import x from "y";\nexport const p = 1;\n`}}')
assert c["arguments"]["content"] == 'import x from "y";\nexport const p = 1;\n', c
c, _, _ = one('{"name": "write", "arguments": {"path": "lib/p.ts", "content": "line1\nline2"}}')
assert c["arguments"]["content"] == "line1\nline2", c

# arguments as a JSON string; numbers as strings
c, _, _ = one('{"function": {"name": "read", "arguments": "{\\"path\\": \\"a.ts\\", \\"offset\\": \\"10\\"}"}}')
assert c["arguments"] == {"path": "a.ts", "offset": 10}, c

# no name: tool inferred from the argument keys (only one schema fits)
c, _, _ = one('```json\n{"command": "npm run typecheck"}\n```')
assert c == {"name": "shell", "arguments": {"command": "npm run typecheck"}}, c

# {"edit": {...}} shape
c, _, _ = one('{"edit": {"path": "a.ts", "oldString": "x", "newString": "y"}}')
assert c["name"] == "edit", c

# unterminated (reply cut off) still yields the call when required keys are complete
c, _, _ = one('```json\n{"name": "read", "arguments": {"path": "lib/auth.ts"')
assert c["arguments"]["path"] == "lib/auth.ts", c

# two calls in one reply, in order
calls, _, _ = extract_calls('{"name":"read","arguments":{"path":"a.ts"}}\nthen\n{"name":"read","arguments":{"path":"b.ts"}}', TOOLS)
assert [x["arguments"]["path"] for x in calls] == ["a.ts", "b.ts"], calls

# not tool calls: plain code / JSON that fits no schema / missing required key / unknown tool
for text in ["```ts\nconst a = { b: 1 };\n```", '{"status": "ok", "count": 3}', '{"name": "edit", "arguments": {"path": "a.ts"}}',
             '{"name": "deploy", "arguments": {"target": "prod"}}', "I updated the middleware to fail closed."]:
    assert extract_calls(text, TOOLS)[0] == [], text

# lenient() on valid JSON reports zero fixes
assert lenient('{"a": [1, 2]}') == ({"a": [1, 2]}, 0)
print("sap: all tests passed")
