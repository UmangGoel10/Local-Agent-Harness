"""Agent-loop prompt-cache check: how many prompt tokens does each turn re-process?

  python3 eval/tools/cache_check.py <model>
Runs a 4-turn tool-calling conversation (a ~6K-token system prompt, tools, real tool results) through Ollama's native
/api/chat and prints, per turn, prompt_eval_count (tokens actually evaluated = not served from cache) and time.
"""
import json
import sys
import time
import urllib.request
from pathlib import Path

model = sys.argv[1]
fixture = Path(__file__).resolve().parents[1] / "fixture" / "flight-book"
code = "\n\n".join(f"// file: {p.relative_to(fixture)}\n{p.read_text()}" for p in sorted((fixture / "app" / "api").rglob("*.ts")))
system = ("You are a coding agent working in a Next.js 16 repository. Use tools to inspect and change files. "
          "Be precise and keep edits small.\n\nRepository API code for reference:\n\n" + code)
T = lambda n, d, props: {"type": "function", "function": {"name": n, "description": d,
                          "parameters": {"type": "object", "properties": {k: {"type": "string"} for k in props}, "required": props}}}
tools = [T("read", "Read a file", ["path"]), T("shell", "Run a shell command", ["command"]),
         T("edit", "Replace text in a file", ["path", "oldString", "newString"])]
msgs = [{"role": "system", "content": system},
        {"role": "user", "content": "Find where admin flights are created, read that file, run the type checker, and tell me if arrival-before-departure is validated."}]
fake_results = [(fixture / "app/api/admin/flights/route.ts").read_text(), "tsc: no errors", (fixture / "lib/route-auth.ts").read_text(), "ok"]


def chat():
    body = {"model": model, "messages": msgs, "tools": tools, "stream": False, "options": {"temperature": 0, "num_predict": 300}}
    req = urllib.request.Request("http://127.0.0.1:11434/api/chat", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=1200))


total_eval, total_time = 0, 0.0
for turn in range(4):
    t0 = time.time()
    r = chat()
    dt = time.time() - t0
    m = r["message"]
    calls = m.get("tool_calls") or []
    pe = r.get("prompt_eval_count", 0)
    total_eval += pe if turn else 0
    total_time += dt if turn else 0
    print(f"turn {turn + 1}: evaluated {pe:6} prompt tokens, {dt:5.1f}s, tool_calls={[c['function']['name'] for c in calls]}", flush=True)
    msgs.append({"role": "assistant", "content": m.get("content", ""), **({"tool_calls": calls} if calls else {})})
    msgs.append({"role": "tool", "content": fake_results[turn]} if calls else {"role": "user", "content": "Continue: use a tool."})
print(f"turns 2-4: re-evaluated {total_eval} prompt tokens in {total_time:.1f}s  [{model}]")
