# Local LLM Setup (`local-llm-mock` & Host Ollama)

Use a local LLM backend with a dummy key (`sk-local-dev`) so local E2E runs never require or expose real third-party billing API keys.

## 1. Option A: `local-llm-mock` (Zero-GPU Default)

Ideal for laptops, CPU-only machines, or deterministic CI verification. Save `~/.difycult/local-dify/docker/mock_openai.py` and mount it into the `local-llm-mock` service in `docker-compose.override.yaml`:

```python
#!/usr/bin/env python3
"""Minimal OpenAI-compatible mock server (JSON + SSE streaming, stdlib-only)."""
from __future__ import annotations

import json
import os
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


PORT = int(os.environ.get("MOCK_PORT", "11435"))
FIXTURES_PATH = os.environ.get("MOCK_RESPONSES_FILE", "")


def _pick_reply(body: dict) -> str:
    if FIXTURES_PATH and Path(FIXTURES_PATH).is_file():
        rules = json.loads(Path(FIXTURES_PATH).read_text(encoding="utf-8"))
        prompt_text = json.dumps(body.get("messages") or body.get("prompt") or "", ensure_ascii=False)
        for rule in rules:
            if rule.get("contains", "") in prompt_text:
                return str(rule["reply"])
    # Default JSON-safe reply when prompts expect structured output or plain text
    return json.dumps({"summary": "Local mock response", "status": "ok"})


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        return  # quiet logs

    def _send_json(self, code: int, obj: dict) -> None:
        raw = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.path.rstrip("/") == "/v1/models":
            self._send_json(
                200,
                {
                    "object": "list",
                    "data": [
                        {"id": "gpt-4o", "object": "model", "owned_by": "local-mock"},
                        {"id": "gpt-4o-mini", "object": "model", "owned_by": "local-mock"},
                    ],
                },
            )
            return
        self._send_json(200, {"status": "ok"})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        model = body.get("model", "gpt-4o-mini")
        reply = _pick_reply(body)
        cid = f"chatcmpl-{uuid.uuid4().hex[:12]}"
        created = int(time.time())

        if self.path.rstrip("/") == "/v1/chat/completions":
            if body.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                chunk1 = {
                    "id": cid, "object": "chat.completion.chunk", "created": created, "model": model,
                    "choices": [{"index": 0, "delta": {"role": "assistant", "content": reply}, "finish_reason": None}],
                }
                chunk2 = {
                    "id": cid, "object": "chat.completion.chunk", "created": created, "model": model,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                }
                self.wfile.write(f"data: {json.dumps(chunk1)}\n\n".encode("utf-8"))
                self.wfile.write(f"data: {json.dumps(chunk2)}\n\n".encode("utf-8"))
                self.wfile.write(b"data: [DONE]\n\n")
                return

            self._send_json(
                200,
                {
                    "id": cid,
                    "object": "chat.completion",
                    "created": created,
                    "model": model,
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": reply}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 16, "completion_tokens": 12, "total_tokens": 28},
                },
            )
            return

        if self.path.rstrip("/") == "/v1/completions":
            self._send_json(
                200,
                {
                    "id": cid,
                    "object": "text_completion",
                    "created": created,
                    "model": model,
                    "choices": [{"index": 0, "text": reply, "finish_reason": "stop"}],
                },
            )
            return

        self._send_json(404, {"error": {"message": f"Unsupported path: {self.path}"}})


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
```

Container endpoint inside Dify's Docker network: **`http://local-llm-mock:11435/v1`** (dummy API key: `sk-local-dev`).

## 2. Option B: Host Ollama (Real Local Inference)

1. Detect host Ollama and loaded models:
   ```bash
   curl -fsS http://127.0.0.1:11434/api/tags
   ```
2. On Linux/WSL, ensure Ollama listens on the Docker bridge (`OLLAMA_HOST=0.0.0.0:11434`) so containers can reach it via `extra_hosts` (`host.docker.internal`).
3. Base URLs from inside Dify containers:
   - **Ollama provider:** `http://host.docker.internal:11434`
   - **OpenAI-API-compatible endpoint:** `http://host.docker.internal:11434/v1`

## 3. Keeping `template.yml` and `prompts/*.prompt` Unchanged

Never rewrite production model names inside `template.yml` or `prompts/*.prompt` just to run locally. Instead:

- Point Dify's **OpenAI** (or **OpenAI-API-compatible**) provider **API Base** in the local Dify instance to `http://local-llm-mock:11435/v1` (with dummy key `sk-local-dev`). Because `mock_openai.py` echoes back whichever `model` name Dify sends, workflows targeting `gpt-4o`, `gpt-4o-mini`, etc. run unmodified.
- If using **Ollama** while `template.yml` specifies a cloud model name (e.g., `gpt-4o`), either run a tiny local OpenAI-compatible proxy (e.g. LiteLLM or a 20-line Python forwarder) mapping any requested `model` to your pulled Ollama model, or register the Ollama model in local Dify if the workflow uses Ollama directly.

## 4. Dify 1.x Plugin Daemon & Browser Fallback

Recent Dify 1.x releases package model providers (OpenAI, Ollama, OpenAI-API-compatible) as plugins managed by `plugin_daemon` rather than built-in monolith drivers:

1. Check installed providers via Console API after login:
   `GET /console/api/workspaces/current/model-providers`
2. Configure credentials via Console API when the provider plugin is already installed (e.g., `POST /console/api/workspaces/current/model-providers/{provider}/credentials` with `openai_api_base: "http://local-llm-mock:11435/v1"` and `openai_api_key: "sk-local-dev"` — exact payload fields vary slightly by provider plugin schema; inspect `GET .../model-providers/{provider}` first).
3. **If the provider plugin is not yet installed (or user explicitly wants a real cloud API key in local Dify):**
   - Check `/console/api/workspaces/current/plugin/list` or open `http://127.0.0.1:<port>` in the browser.
   - Only navigate to `http://127.0.0.1:<port>` — never external sites for credential entry.
   - If entering a **real** third-party cloud API key, **pause and let the user paste it directly in the browser**; never type or screenshot real billing keys in agent context.
