import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from harness.llm import OllamaClient, OpenAICompatClient, make_client


class FakeServer:
    """A real HTTP server on localhost that records requests and replays canned bodies."""

    def __init__(self, reply):
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append((self.path, body))
                data = reply(self.path, body)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(data.encode())

            def log_message(self, *a):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


def ollama_stream(path, body):
    chunks = [
        {"message": {"role": "assistant", "content": "Hel"}, "done": False},
        {"message": {"role": "assistant", "content": "lo"}, "done": False},
        {"message": {"role": "assistant", "content": ""}, "done": True,
         "prompt_eval_count": 120, "prompt_eval_duration": 800_000_000,
         "eval_count": 2, "eval_duration": 100_000_000, "total_duration": 1_000_000_000},
    ]
    return "\n".join(json.dumps(c) for c in chunks) + "\n"


def test_ollama_client_streams_and_reports_stats():
    srv = FakeServer(ollama_stream)
    seen = []
    try:
        llm = OllamaClient("m", base_url=srv.url, num_ctx=8192, on_token=seen.append)
        res = llm.chat([{"role": "user", "content": "hi"}], schema={"type": "object"})
    finally:
        srv.close()
    assert res.content == "Hello"
    assert seen == ["Hel", "lo"]
    assert res.prompt_tokens == 120 and res.output_tokens == 2
    assert res.prompt_tps == pytest.approx(150.0)
    path, body = srv.requests[0]
    assert path == "/api/chat"
    assert body["options"]["num_ctx"] == 8192
    assert body["format"] == {"type": "object"}


def openai_reply(path, body):
    return json.dumps({
        "choices": [{"message": {"role": "assistant", "content": "{\"files\": []}"}}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 5},
        "timings": {"prompt_n": 10, "prompt_ms": 100.0, "predicted_n": 5, "predicted_ms": 250.0, "cache_n": 40},
    })


def test_openai_compat_client_uses_json_schema_and_llamacpp_timings():
    srv = FakeServer(openai_reply)
    try:
        llm = OpenAICompatClient("m", base_url=srv.url)
        res = llm.chat([{"role": "user", "content": "hi"}], schema={"type": "object"})
    finally:
        srv.close()
    path, body = srv.requests[0]
    assert path == "/v1/chat/completions"
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["schema"] == {"type": "object"}
    assert res.prompt_tokens == 10  # tokens actually processed
    assert res.cached_tokens == 40
    assert res.output_tps == pytest.approx(20.0)


def test_remote_hosts_are_refused_by_default():
    with pytest.raises(ValueError, match="local"):
        OllamaClient("m", base_url="http://example.com:11434")
    OllamaClient("m", base_url="http://example.com:11434", allow_remote=True)


def test_make_client_picks_backend():
    assert isinstance(make_client("ollama", "m"), OllamaClient)
    assert isinstance(make_client("openai", "m", base_url="http://127.0.0.1:8080"), OpenAICompatClient)
