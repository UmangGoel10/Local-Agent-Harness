"""Model clients. Standard library only.

Two backends:
- OllamaClient: Ollama's native /api/chat (lets us set num_ctx per request and
  pass a JSON schema in `format` for grammar-constrained output).
- OpenAICompatClient: /v1/chat/completions, for llama.cpp's llama-server,
  mlx_lm.server or LM Studio. Reads llama-server's `timings` block when present.

Both refuse non-local hosts unless allow_remote=True: the point of this harness
is that code never leaves the machine.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable, Protocol
from urllib.parse import urlparse

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}


@dataclass
class ChatResult:
    content: str
    prompt_tokens: int = 0        # prompt tokens actually processed (cache misses)
    output_tokens: int = 0
    prompt_seconds: float = 0.0
    output_seconds: float = 0.0
    wall_seconds: float = 0.0
    cached_tokens: int | None = None

    @property
    def prompt_tps(self) -> float:
        return self.prompt_tokens / self.prompt_seconds if self.prompt_seconds else 0.0

    @property
    def output_tps(self) -> float:
        return self.output_tokens / self.output_seconds if self.output_seconds else 0.0

    def stats(self) -> dict:
        return {
            "prompt_tokens": self.prompt_tokens, "output_tokens": self.output_tokens,
            "cached_tokens": self.cached_tokens, "prompt_s": round(self.prompt_seconds, 2),
            "output_s": round(self.output_seconds, 2), "wall_s": round(self.wall_seconds, 2),
            "prompt_tps": round(self.prompt_tps, 1), "output_tps": round(self.output_tps, 1),
        }


class LLM(Protocol):
    model: str
    num_ctx: int

    def chat(self, messages: list[dict], schema: dict | None = None, max_tokens: int | None = None) -> ChatResult: ...


def _check_local(base_url: str, allow_remote: bool) -> None:
    host = urlparse(base_url).hostname or ""
    if not allow_remote and host not in LOCAL_HOSTS:
        raise ValueError(f"{base_url} is not a local address; pass allow_remote=True to send code there")


class OllamaClient:
    def __init__(
        self, model: str, base_url: str = "http://127.0.0.1:11434", num_ctx: int = 16384,
        temperature: float = 0.2, keep_alive: str = "30m", think: bool | None = None,
        allow_remote: bool = False, timeout: float = 1800, on_token: Callable[[str], None] | None = None,
        extra_options: dict | None = None,
    ):
        _check_local(base_url, allow_remote)
        self.model, self.base_url, self.num_ctx = model, base_url.rstrip("/"), num_ctx
        self.temperature, self.keep_alive, self.think = temperature, keep_alive, think
        self.timeout, self.on_token = timeout, on_token
        self.extra_options = extra_options or {}

    def chat(self, messages, schema=None, max_tokens=None) -> ChatResult:
        options = {"num_ctx": self.num_ctx, "temperature": self.temperature, **self.extra_options}
        if max_tokens:
            options["num_predict"] = max_tokens
        body = {"model": self.model, "messages": messages, "stream": True,
                "options": options, "keep_alive": self.keep_alive}
        if schema is not None:
            body["format"] = schema
        if self.think is not None:
            body["think"] = self.think
        req = urllib.request.Request(
            self.base_url + "/api/chat", data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        start = time.monotonic()
        parts: list[str] = []
        final: dict = {}
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                for raw in resp:
                    if not raw.strip():
                        continue
                    chunk = json.loads(raw)
                    if "error" in chunk:
                        raise RuntimeError(f"ollama error: {chunk['error']}")
                    piece = chunk.get("message", {}).get("content", "")
                    if piece:
                        parts.append(piece)
                        if self.on_token:
                            self.on_token(piece)
                    if chunk.get("done"):
                        final = chunk
        except urllib.error.URLError as e:
            raise RuntimeError(f"cannot reach Ollama at {self.base_url} ({e}); is `ollama serve` running?") from e
        return ChatResult(
            content="".join(parts),
            prompt_tokens=final.get("prompt_eval_count", 0),
            output_tokens=final.get("eval_count", 0),
            prompt_seconds=final.get("prompt_eval_duration", 0) / 1e9,
            output_seconds=final.get("eval_duration", 0) / 1e9,
            wall_seconds=time.monotonic() - start,
        )


class OpenAICompatClient:
    def __init__(
        self, model: str, base_url: str = "http://127.0.0.1:8080", num_ctx: int = 16384,
        temperature: float = 0.2, allow_remote: bool = False, timeout: float = 1800,
        on_token: Callable[[str], None] | None = None, use_schema: bool = True, extra_body: dict | None = None,
    ):
        _check_local(base_url, allow_remote)
        self.model, self.base_url, self.num_ctx = model, base_url.rstrip("/"), num_ctx
        self.temperature, self.timeout, self.on_token = temperature, timeout, on_token
        self.use_schema = use_schema
        self.extra_body = extra_body or {}

    def chat(self, messages, schema=None, max_tokens=None) -> ChatResult:
        body = {"model": self.model, "messages": messages, "temperature": self.temperature,
                "stream": False, "cache_prompt": True, **self.extra_body}
        if max_tokens:
            body["max_tokens"] = max_tokens
        if schema is not None and self.use_schema:
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "answer", "schema": schema, "strict": True}}
        req = urllib.request.Request(
            self.base_url + "/v1/chat/completions", data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        start = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read())
        except urllib.error.URLError as e:
            raise RuntimeError(f"cannot reach server at {self.base_url} ({e})") from e
        wall = time.monotonic() - start
        content = data["choices"][0]["message"].get("content") or ""
        if self.on_token and content:
            self.on_token(content)
        usage = data.get("usage", {})
        t = data.get("timings")
        if t:
            return ChatResult(content, t.get("prompt_n", 0), t.get("predicted_n", 0),
                              t.get("prompt_ms", 0) / 1000, t.get("predicted_ms", 0) / 1000, wall, t.get("cache_n"))
        return ChatResult(content, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0),
                          0.0, 0.0, wall, None)


def make_client(backend: str, model: str, **kw) -> LLM:
    if backend == "ollama":
        return OllamaClient(model, **kw)
    if backend in ("openai", "llamacpp", "mlx", "lmstudio"):
        return OpenAICompatClient(model, **kw)
    raise ValueError(f"unknown backend {backend!r}; use ollama or openai")
