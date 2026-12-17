# Local Dify Community Docker Setup

Use this guide to provision a localhost-only Dify Community stack in `~/.difycult/local-dify` without touching the workflow repository.

## 1. Sparse-checkout Dify `docker/` only

Cloning only `docker/` avoids pulling the full Dify monorepo:

```bash
LOCAL_DIFY_DIR="${HOME}/.difycult/local-dify"
mkdir -p "${LOCAL_DIFY_DIR}"
git clone --filter=blob:none --no-checkout --depth=1 \
  https://github.com/langgenius/dify.git "${LOCAL_DIFY_DIR}"
git -C "${LOCAL_DIFY_DIR}" sparse-checkout init --cone
git -C "${LOCAL_DIFY_DIR}" sparse-checkout set docker
git -C "${LOCAL_DIFY_DIR}" checkout
```

*(If updating an existing checkout later, run `git -C "${LOCAL_DIFY_DIR}" pull --ff-only` after confirming with the user.)*

## 2. Configure `docker/.env`

Copy `docker/.env.example` -> `docker/.env`, pick an unused port (default `18080`), and generate a fresh `SECRET_KEY` without printing it:

```python
# Run via python3 -c "..." or inside setup helper
import secrets
from pathlib import Path

env_dir = Path.home() / ".difycult" / "local-dify" / "docker"
env_file = env_dir / ".env"
if not env_file.exists():
    env_file.write_text((env_dir / ".env.example").read_text(encoding="utf-8"), encoding="utf-8")

port = 18080
base_url = f"http://127.0.0.1:{port}"
overrides = {
    "SECRET_KEY": secrets.token_urlsafe(32),
    "EXPOSE_NGINX_PORT": str(port),
    "EXPOSE_NGINX_SSL_PORT": "18443",
    "CONSOLE_API_URL": base_url,
    "CONSOLE_WEB_URL": base_url,
    "SERVICE_API_URL": base_url,
    "APP_API_URL": base_url,
    "APP_WEB_URL": base_url,
    "FILES_URL": base_url,
}

lines = env_file.read_text(encoding="utf-8").splitlines()
seen = set()
out = []
for line in lines:
    stripped = line.strip()
    if stripped and not stripped.startswith("#") and "=" in line:
        k, _ = line.split("=", 1)
        k = k.strip()
        if k in overrides:
            out.append(f"{k}={overrides[k]}")
            seen.add(k)
            continue
    out.append(line)
for k, v in overrides.items():
    if k not in seen:
        out.append(f"{k}={v}")
env_file.write_text("\n".join(out) + "\n", encoding="utf-8")
print(f"[ok] Configured {env_file} for {base_url}")
```

### Port collision check

Before starting Compose, verify `127.0.0.1:18080` is free:

```python
import socket
with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
    in_use = s.connect_ex(("127.0.0.1", 18080)) == 0
print("in_use" if in_use else "free")
```

If `in_use`, increment (`18081`, `18082`, ...) and update `EXPOSE_NGINX_PORT` + the `*_URL` entries in `docker/.env`.

## 3. Write `docker/docker-compose.override.yaml`

> **Critical Compose port merge rule:** In Docker Compose, a normal `ports:` list in an override file **merges** with the base `docker-compose.yaml`'s `80:80` instead of replacing it — leaving port `80` bound on `0.0.0.0`. Use `ports: !override` (supported in Compose v2.24+) so Dify binds **only** to `127.0.0.1:${EXPOSE_NGINX_PORT:-18080}:80`.

Write `~/.difycult/local-dify/docker/docker-compose.override.yaml`:

```yaml
services:
  nginx:
    ports: !override
      - "127.0.0.1:${EXPOSE_NGINX_PORT:-18080}:80"

  api:
    extra_hosts:
      - "host.docker.internal:host-gateway"
    environment:
      NO_PROXY: "localhost,127.0.0.1,host.docker.internal,local-llm-mock,ssrf_proxy,sandbox,plugin_daemon,weaviate,db,redis"
      no_proxy: "localhost,127.0.0.1,host.docker.internal,local-llm-mock,ssrf_proxy,sandbox,plugin_daemon,weaviate,db,redis"

  worker:
    extra_hosts:
      - "host.docker.internal:host-gateway"
    environment:
      NO_PROXY: "localhost,127.0.0.1,host.docker.internal,local-llm-mock,ssrf_proxy,sandbox,plugin_daemon,weaviate,db,redis"
      no_proxy: "localhost,127.0.0.1,host.docker.internal,local-llm-mock,ssrf_proxy,sandbox,plugin_daemon,weaviate,db,redis"

  plugin_daemon:
    extra_hosts:
      - "host.docker.internal:host-gateway"
    environment:
      NO_PROXY: "localhost,127.0.0.1,host.docker.internal,local-llm-mock,ssrf_proxy,db,redis"
      no_proxy: "localhost,127.0.0.1,host.docker.internal,local-llm-mock,ssrf_proxy,db,redis"

  ssrf_proxy:
    extra_hosts:
      - "host.docker.internal:host-gateway"

  # Lightweight zero-GPU OpenAI-compatible mock server (see references/local-llm-setup.md)
  local-llm-mock:
    image: python:3.12-slim
    restart: unless-stopped
    working_dir: /app
    volumes:
      - ./mock_openai.py:/app/mock_openai.py:ro
    command: ["python", "/app/mock_openai.py"]
    environment:
      MOCK_PORT: "11435"
    ports:
      - "127.0.0.1:11435:11435"
```

*Notes:*
- If your Dify release uses a different service name for `plugin_daemon` or `ssrf_proxy` (check `docker-compose.yaml` services first), omit or rename those keys to match the base file.
- If using host **Ollama** directly instead of `local-llm-mock`, you can omit the `local-llm-mock` service; `extra_hosts` already exposes `http://host.docker.internal:11434`.
- If `ssrf_proxy` blocks `host.docker.internal` or private subnets during HTTP/LLM calls, keep `NO_PROXY` updated as above or adjust `docker/ssrf_proxy/squid.conf.template` locally in `~/.difycult/local-dify/docker/` to allow `local-llm-mock` / `host.docker.internal` on ports `11434` and `11435`.

## 4. Start containers & wait for readiness

```bash
cd ~/.difycult/local-dify/docker
docker compose up -d
```

Wait until `/console/api/setup` responds HTTP 200 (first-time DB migrations can take 30–120s):

```python
import time, urllib.request, urllib.error

url = "http://127.0.0.1:18080/console/api/setup"
for attempt in range(60):
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            if resp.status == 200:
                print(f"[ready] {url} (attempt {attempt + 1})")
                break
    except Exception:
        time.sleep(3)
else:
    raise SystemExit("Timed out waiting for local Dify /console/api/setup")
```

### Troubleshooting

- **Compose rejects `!override`:** Upgrade Docker Desktop / Docker Compose plugin to v2.24+, or edit `EXPOSE_NGINX_PORT` / bind host in `docker/.env` if supported by that Dify `docker-compose.yaml` version (`NGINX_BIND_ADDRESS=127.0.0.1` in newer Dify releases). Verify afterwards with `docker compose port nginx 80` — output must be `127.0.0.1:18080`, never `0.0.0.0:80`.
- **Migrations still running (`502 Bad Gateway`):** Inspect `docker compose logs --tail=40 api` and keep polling until `api` finishes Alembic migrations.
- **WSL2 / Docker Desktop memory:** Ensure Docker has at least 4–6 GB RAM allocated.
