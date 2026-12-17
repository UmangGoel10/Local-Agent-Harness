"""Scripted stand-in for Ollama, so the real harnesses (OpenCode, Hermes) can be run end to end without a model.

  python3 eval/tools/fake_llm.py --script steps.json [--port 11434] [--log fake_llm.log]

steps.json: {"steps": [{"tool": "read", "args": {"path": "a.ts"}}, {"text": "Done."}, ...], "judge_yes": 0.9}
Each chat request that offers tools consumes the next step (requests without tools, e.g. title generation, get a short
text and consume nothing). When the steps run out the reply is "Done.". Also answers Ollama's /api/chat with logprobs
(for the judge), /api/show and /api/tags (context length checks) and /v1/models. Every request is logged as one JSON
line. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import math
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOCK = threading.Lock()
STATE = {"i": 0}
ARGS = None
SCRIPT: dict = {}


def log(entry: dict):
    if ARGS.log:
        with open(ARGS.log, "a") as f:
            f.write(json.dumps({"t": round(time.time(), 3), **entry}) + "\n")


def next_step() -> dict:
    with LOCK:
        steps = SCRIPT.get("steps", [])
        step = steps[STATE["i"]] if STATE["i"] < len(steps) else {"text": "Done."}
        STATE["i"] += 1
        return step


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return {}

    def do_GET(self):
        log({"path": self.path})
        if self.path.startswith("/api/tags") or self.path.startswith("/v1/models"):
            return self._json({"models": [{"name": "fake", "model": "fake"}], "object": "list",
                               "data": [{"id": "fake", "object": "model", "context_length": 131072}]})
        if self.path.startswith("/api/version"):
            return self._json({"version": "0.40.18"})
        return self._json({})

    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

    def do_POST(self):
        req = self._body()
        if self.path.startswith("/api/show"):
            log({"path": self.path})
            return self._json({"model_info": {"general.architecture": "qwen3", "qwen3.context_length": 131072},
                               "parameters": "num_ctx 131072", "capabilities": ["completion", "tools", "thinking"]})
        if self.path.startswith("/api/chat"):  # the judge: one token with logprobs
            p = float(SCRIPT.get("judge_yes", 0.9))
            log({"path": self.path, "judge": True})
            top = [{"token": "yes", "logprob": math.log(max(p, 1e-9))}, {"token": "no", "logprob": math.log(max(1 - p, 1e-9))}]
            return self._json({"message": {"role": "assistant", "content": "yes" if p >= 0.5 else "no"}, "done": True,
                               "logprobs": [{"token": top[0]["token"], "logprob": top[0]["logprob"], "top_logprobs": top}]})
        if not self.path.startswith("/v1/chat/completions"):
            log({"path": self.path, "unhandled": True})
            return self._json({})
        tools = [t.get("function", {}).get("name") for t in req.get("tools") or []]
        step = next_step() if tools else {"text": "Scripted session"}
        if step.get("delay"):  # hold the response (headers included), like a slow local prefill
            log({"path": self.path, "delay_start": step["delay"], "step": STATE["i"]})
            time.sleep(float(step["delay"]))
        last = next((m.get("content") for m in reversed(req.get("messages", [])) if m.get("role") in ("user", "tool")), "")
        first = next((m.get("content") for m in req.get("messages", []) if m.get("role") == "user"), "")
        log({"path": self.path, "tools": len(tools), "step": STATE["i"] if tools else None, "reply": step.get("tool") or "text",
             "last_input": (last if isinstance(last, str) else json.dumps(last))[:4000],
             "first_user": (first if isinstance(first, str) else json.dumps(first))[:300], "n_msgs": len(req.get("messages", []))})
        if step.get("tool") and step["tool"] not in tools:
            log({"warning": f"script tool {step['tool']} not offered", "offered": tools})
        msg = {"role": "assistant", "content": step.get("text", "")}
        if step.get("tool"):
            msg["tool_calls"] = [{"id": f"call_{STATE['i']}", "type": "function",
                                  "function": {"name": step["tool"], "arguments": json.dumps(step.get("args", {}))}}]
        finish = "tool_calls" if step.get("tool") else "stop"
        usage = {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}
        if not req.get("stream"):
            return self._json({"id": "fake", "object": "chat.completion", "created": int(time.time()), "model": req.get("model"),
                               "choices": [{"index": 0, "message": msg, "finish_reason": finish}], "usage": usage})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.flush()
        if step.get("delay_body"):  # headers sent, then silence: what a streaming server does during a long prefill
            log({"path": self.path, "delay_body_start": step["delay_body"], "step": STATE["i"]})
            time.sleep(float(step["delay_body"]))
        base = {"id": "fake", "object": "chat.completion.chunk", "created": int(time.time()), "model": req.get("model")}

        def send(delta, fin=None, use=None):
            chunk = dict(base, choices=[{"index": 0, "delta": delta, "finish_reason": fin}])
            if use is not None:
                chunk["usage"] = use
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.flush()

        send({"role": "assistant", **({"content": msg["content"]} if msg["content"] else {})})
        for i, tc in enumerate(msg.get("tool_calls") or []):
            send({"tool_calls": [{"index": i, **tc}]})
        send({}, fin=finish, use=usage)
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()
        self.close_connection = True


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=11434)
    ap.add_argument("--script", required=True)
    ap.add_argument("--log", default="")
    ARGS = ap.parse_args()
    SCRIPT = json.loads(open(ARGS.script).read())
    ThreadingHTTPServer(("127.0.0.1", ARGS.port), Handler).serve_forever()
