"""OpenAI-compatible proxy in front of Ollama that repairs tool calls written as text.

qwen2.5-coder often writes its tool call as markdown, e.g. prose followed by ```json {"name": ..., "arguments": ...}```,
which Ollama returns as plain content. This proxy forwards /v1/chat/completions to Ollama (non-streaming), and if the
reply has no tool_calls but its text contains a JSON call to one of the request's tools, turns it into a real tool call.
Streams the (possibly repaired) reply back as SSE when the client asked for a stream. Everything else is passed through.

  python3 eval/tools/toolfix_proxy.py [--port 11435] [--upstream http://127.0.0.1:11434] [--log eval/runs/toolfix.log]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
import re
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sap  # noqa: E402  schema-aligned parsing, after BAML

ARGS = None
FENCE = re.compile(r"```(?:json|JSON)?\s*(\{.*?\})\s*```", re.S)


def balanced_objects(text: str):
    """Yield (start, end) of top-level {...} spans, respecting strings."""
    depth, start, in_str, esc = 0, None, False, False
    for i, ch in enumerate(text):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}" and depth:
            depth -= 1
            if depth == 0 and start is not None:
                yield start, i + 1


def extract_calls(content: str, tool_names: set[str]):
    """Return (calls, remaining_text). A call is {"name", "arguments"(dict)} for a known tool."""
    calls, spans = [], []
    candidates = [(m.start(), m.end(), m.group(1)) for m in FENCE.finditer(content)]
    if not candidates:
        candidates = [(s, e, content[s:e]) for s, e in balanced_objects(content)]
    for s, e, raw in candidates:
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        items = obj if isinstance(obj, list) else [obj]
        for it in items:
            if not isinstance(it, dict):
                continue
            name = it.get("name") or (it.get("function") or {}).get("name")
            args = it.get("arguments", it.get("parameters", (it.get("function") or {}).get("arguments", {})))
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    continue
            if name in tool_names and isinstance(args, dict):
                calls.append({"name": name, "arguments": args})
                spans.append((s, e))
    if not calls:
        return [], content
    rest, last = [], 0
    for s, e in sorted(spans):
        rest.append(content[last:s])
        last = e
    rest.append(content[last:])
    return calls, "".join(rest).strip()


def log(msg: str):
    with open(ARGS.log, "a") as f:
        f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):  # quiet
        pass

    def _upstream(self, method, body=None, headers=None):
        req = urllib.request.Request(ARGS.upstream + self.path, data=body, method=method,
                                     headers={k: v for k, v in (headers or {}).items()})
        return urllib.request.urlopen(req, timeout=3600)

    def _passthrough(self, method):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0) or 0)) if method in ("POST", "PUT") else None
        try:
            with self._upstream(method, body, {"Content-Type": self.headers.get("Content-Type", "application/json")}) as r:
                data = r.read()
                self.send_response(r.status)
                self.send_header("Content-Type", r.headers.get("Content-Type", "application/json"))
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        except urllib.error.HTTPError as e:
            data = e.read()
            self.send_response(e.code)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    def do_GET(self):
        self._passthrough("GET")

    def do_HEAD(self):
        self._passthrough("HEAD")

    def do_POST(self):
        if not self.path.startswith("/v1/chat/completions"):
            return self._passthrough("POST")
        req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0) or 0)) or b"{}")
        want_stream = bool(req.get("stream"))
        tool_names = {t.get("function", {}).get("name") for t in req.get("tools") or []}
        schemas = {t.get("function", {}).get("name"): t.get("function", {}).get("parameters") or {} for t in req.get("tools") or []}
        up = dict(req, stream=False)
        up.pop("stream_options", None)
        try:
            with self._upstream("POST", json.dumps(up).encode(), {"Content-Type": "application/json"}) as r:
                resp = json.load(r)
        except urllib.error.HTTPError as e:
            data = e.read()
            self.send_response(e.code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        choice = (resp.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        # native calls whose arguments are not valid JSON for the schema: repair them (schema-aligned parsing)
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            raw = fn.get("arguments")
            try:
                ok = isinstance(json.loads(raw), dict) if isinstance(raw, str) else isinstance(raw, dict)
            except json.JSONDecodeError:
                ok = False
            if not ok and fn.get("name") in schemas:
                fixed = sap.coerce_call({"name": fn["name"], "arguments": raw}, schemas)
                if fixed:
                    fn["arguments"] = json.dumps(fixed[0]["arguments"])
                    log(f"repaired-args {fn['name']} model={req.get('model')}")
        if tool_names and not msg.get("tool_calls") and msg.get("content"):
            calls, rest, flags = sap.extract_calls(msg["content"], schemas)
            if calls:
                msg["tool_calls"] = [{"id": f"call_{uuid.uuid4().hex[:12]}", "type": "function",
                                      "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])}} for c in calls]
                msg["content"] = rest
                choice["finish_reason"] = "tool_calls"
                log(f"repaired {[c['name'] for c in calls]} flags={flags} model={req.get('model')}")
        if not want_stream:
            data = json.dumps(resp).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        base = {"id": resp.get("id", "chatcmpl-proxy"), "object": "chat.completion.chunk",
                "created": resp.get("created", int(time.time())), "model": resp.get("model", req.get("model"))}

        def send(delta, finish=None, usage=None):
            chunk = dict(base, choices=[{"index": 0, "delta": delta, "finish_reason": finish}])
            if usage is not None:
                chunk["usage"] = usage
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.flush()

        first = {"role": "assistant"}
        if msg.get("reasoning"):
            first["reasoning"] = msg["reasoning"]
        if msg.get("content"):
            first["content"] = msg["content"]
        send(first)
        for i, tc in enumerate(msg.get("tool_calls") or []):
            send({"tool_calls": [{"index": i, "id": tc.get("id") or f"call_{i}", "type": "function",
                                  "function": {"name": tc["function"]["name"], "arguments": tc["function"].get("arguments", "{}")}}]})
        send({}, finish=choice.get("finish_reason") or ("tool_calls" if msg.get("tool_calls") else "stop"), usage=resp.get("usage"))
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()
        self.close_connection = True


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=11435)
    ap.add_argument("--upstream", default="http://127.0.0.1:11434")
    ap.add_argument("--log", default="eval/runs/toolfix.log")
    ARGS = ap.parse_args()
    ThreadingHTTPServer(("127.0.0.1", ARGS.port), Handler).serve_forever()
