"""End-to-end check of toolfix_proxy with a fake upstream: a text tool call comes back as a real streamed tool call.
  python3 eval/tools/test_proxy.py"""
import json
import subprocess
import tempfile
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPLY = "I'll read it.\n<function=read_file>\n<parameter=file_path>\nmiddleware.ts\n</parameter>\n</function>"


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        body = json.dumps({"id": "x", "object": "chat.completion", "model": "m", "choices": [
            {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": REPLY}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


srv = HTTPServer(("127.0.0.1", 11499), Fake)
threading.Thread(target=srv.serve_forever, daemon=True).start()
log = Path(tempfile.mkdtemp()) / "proxy-test.log"
p = subprocess.Popen([sys.executable, str(Path(__file__).parent / "toolfix_proxy.py"), "--port", "11498",
                      "--upstream", "http://127.0.0.1:11499", "--log", str(log)])
try:
    time.sleep(1.0)
    tools = [{"type": "function", "function": {"name": "read", "parameters": {"type": "object",
             "properties": {"path": {"type": "string"}}, "required": ["path"]}}}]
    req = urllib.request.Request("http://127.0.0.1:11498/v1/chat/completions", json.dumps(
        {"model": "m", "stream": True, "messages": [{"role": "user", "content": "hi"}], "tools": tools}).encode(),
        {"Content-Type": "application/json"})
    chunks = [json.loads(l[6:]) for l in urllib.request.urlopen(req, timeout=10).read().decode().splitlines()
              if l.startswith("data: ") and l[6:].strip() != "[DONE]"]
    calls = [tc for c in chunks for tc in (c["choices"][0]["delta"].get("tool_calls") or [])]
    finish = [c["choices"][0].get("finish_reason") for c in chunks if c["choices"][0].get("finish_reason")]
    assert calls and calls[0]["function"]["name"] == "read", chunks
    assert json.loads(calls[0]["function"]["arguments"]) == {"path": "middleware.ts"}, calls
    assert finish == ["tool_calls"], finish
    print("proxy e2e: streamed tool call OK ->", calls[0]["function"])
finally:
    p.terminate()
    srv.shutdown()
