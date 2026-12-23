---
name: difycult-local-env
description: >
  Provision, bootstrap, and manage a completely local Dify Community Docker
  dev environment with a local LLM (Ollama) or lightweight OpenAI-compatible
  mock server on behalf of the user — handling localhost-only port binding,
  headless Console API setup/import/publish/API-key minting, and safe .env
  wiring with minimal user effort. Use when the user wants a local Dify sandbox,
  has no remote Dify account/keys, or wants automated E2E verification without
  real third-party LLM API keys.
metadata:
  author: difycult
  license: MIT
  version: "0.4.1"
  requires:
    bins:
      - difycult
      - docker
    install: "uv tool install difycult"
---

# Provision & Bootstrap Local Dify Dev Environment

**Principle:** Ask once upfront, then execute autonomously end-to-end with zero manual Studio clicking and zero real third-party LLM API keys.

Goal: go from zero local Dify setup to a running localhost-only Dify Community stack wired to `<workflow_dir>/.env` (with `DIFY_BASE_URL`, `DIFY_WORKFLOW_API_KEY` or app-mode key, `DIFY_CONSOLE_API_URL`, `DIFY_CONSOLE_TOKEN`, `DIFY_CONSOLE_CSRF_TOKEN`, and `DIFY_APP_ID`), an imported and published app, and a passing `difycult e2e run` smoke test.

## 1. Preflight & single upfront confirmation

Run quick read-only checks before pulling images or modifying files:

```bash
docker info >/dev/null && docker compose version
difycult info -C <dir> --json
```

Check:
1. **Docker readiness**: Confirm `docker info` and `docker compose version` succeed (Compose v2.24+ recommended for `!override`).
2. **Target directory & port**: Default install dir is `~/.difycult/local-dify` (outside any workflow Git repo). Default port is `127.0.0.1:18080` — verify it is free before starting (or pick the next free port such as `18081`).
3. **Existing local Dify**: Check whether `~/.difycult/local-dify/docker/docker-compose.yaml` already exists and whether containers are already running.
4. **Local LLM backend**: Probe `http://127.0.0.1:11434/api/tags` to see if host **Ollama** is already running with models; otherwise default to the built-in zero-GPU **`local-llm-mock`** container.
5. **Existing `.env` protection**: Inspect `<workflow_dir>/.env` readiness (`difycult info -C <dir>`) and check whether it already points to a non-localhost remote Dify URL (`api.dify.ai`, `cloud.dify.ai`, or any non-`127.0.0.1`/`localhost` URL).

**Ask the user once** in a concise confirmation message listing your recommended defaults:
- Install directory: `~/.difycult/local-dify` *(Recommended; ~5–10 GB Docker images, ~4–8 GB RAM)*
- Local URL / port: `http://127.0.0.1:18080` *(localhost-only, avoids port 80/443)*
- Local LLM backend: `Ollama (auto-detected)` or `local-llm-mock (zero-GPU, dummy key sk-local-dev)` *(Recommended default when Ollama is absent)*
- Existing `.env` handling: back up any existing remote `.env` to `.env.remote.bak` before writing local credentials, and add that file to `.gitignore` if Git doesn't ignore it yet.

Wait for approval once, then run Stages 2–4 autonomously without stopping for manual UI steps.

## 2. Provision local Dify Docker stack

Read `references/docker-compose-setup.md` for exact commands and `docker-compose.override.yaml` layout:

1. Sparse-checkout only `docker/` from `https://github.com/langgenius/dify.git` into `~/.difycult/local-dify` (**never** clone Dify inside `<workflow_dir>`).
2. Copy `docker/.env.example` to `docker/.env`, generate a random `SECRET_KEY`, set `EXPOSE_NGINX_PORT=18080`, and point `CONSOLE_API_URL`, `CONSOLE_WEB_URL`, `SERVICE_API_URL`, `APP_API_URL`, `APP_WEB_URL`, and `FILES_URL` to `http://127.0.0.1:18080`.
3. Write `docker/docker-compose.override.yaml`:
   - Override `nginx` `ports` with `ports: !override` mapped strictly to `127.0.0.1:${EXPOSE_NGINX_PORT:-18080}:80` (never `0.0.0.0:80`).
   - Add `extra_hosts: ["host.docker.internal:host-gateway"]` to `api`, `worker`, `plugin_daemon`, and `ssrf_proxy`.
   - Attach the `local-llm-mock` service (if not using host Ollama) and ensure `NO_PROXY` / `ssrf_proxy` allow `local-llm-mock` and `host.docker.internal`.
4. Start the stack (`docker compose up -d`) and poll `GET http://127.0.0.1:<port>/console/api/setup` until HTTP 200.

## 3. Headless Console API bootstrap & local LLM wiring

Read `references/console-bootstrap.md` and `references/local-llm-setup.md`:

1. Ensure `<workflow_dir>` has a compiled DSL (`difycult build -C <dir> --no-inject-env` or `difycult deploy -C <dir> --dry-run`).
2. Run a local stdlib Python script (`~/.difycult/local-dify/bootstrap.py`) that performs all bootstrap steps over `http://127.0.0.1:<port>/console/api` **without printing passwords, cookies, or tokens to stdout**:
   - Check `GET /console/api/setup`; if `step == "not_started"`, generate a random admin password, save `LOCAL_DIFY_EMAIL` and `LOCAL_DIFY_PASSWORD` to `~/.difycult/local-dify/.local-admin.env` (`0600`), and `POST /console/api/setup`.
   - `POST /console/api/login` and extract `access_token` + `csrf_token` cookies (with JSON `data.access_token` fallback for older Dify versions).
   - Wire the local LLM provider (`local-llm-mock` or host Ollama) with dummy key `sk-local-dev` (see `references/local-llm-setup.md` for Dify 1.x plugin checks and optional localhost browser fallback if a marketplace provider plugin must be installed interactively).
   - Import `dist/<name>.yml` via `POST /console/api/apps/imports` (confirm `pending` status if returned), publish the workflow/chatflow (`POST /console/api/apps/{app_id}/workflows/publish`), and mint an app Service API key (`POST /console/api/apps/{app_id}/api-keys`).
   - Back up any non-localhost `<workflow_dir>/.env` to `.env.remote.bak` (ignored by Git, because it holds real keys), then upsert `DIFY_BASE_URL`, `DIFY_CONSOLE_API_URL`, `DIFY_CONSOLE_TOKEN`, `DIFY_CONSOLE_CSRF_TOKEN`, `DIFY_APP_ID`, and the app API key (`DIFY_WORKFLOW_API_KEY` or mode-appropriate key).

## 4. Verify & report

Run offline validation and a targeted smoke E2E test:

```bash
difycult info -C <dir>
difycult e2e validate -C <dir>
difycult e2e run -C <dir> --case N-01
```

Report clearly to the user:
- Local Studio URL (`http://127.0.0.1:<port>`) and local LLM backend active (`local-llm-mock` or host Ollama model).
- Path to admin credentials (`~/.difycult/local-dify/.local-admin.env`) — **never** print its contents, passwords, or `.env` keys.
- `difycult info` readiness (`Workflow API: ready`, `Console API: ready`) and `e2e run` smoke result (`passed/total`).

## 5. Lifecycle & switching back to remote Dify

- **Stop without data loss:** `docker compose -f ~/.difycult/local-dify/docker/docker-compose.yaml -f ~/.difycult/local-dify/docker/docker-compose.override.yaml stop`
- **Remove containers (keep volumes/DB):** `docker compose ... down`
- **Full clean wipe (volumes + DB):** `docker compose ... down -v` (confirm with user first)
- **Refresh expired Console session (~60 min TTL):** re-run `bootstrap.py --refresh-token` (or re-login via `POST /console/api/login`) to refresh `DIFY_CONSOLE_TOKEN` and `DIFY_CONSOLE_CSRF_TOKEN`.
- **Switch back to remote/production Dify:** before running `difycult deploy` to a shared instance, restore `.env.remote.bak` -> `.env` (or verify `DIFY_BASE_URL` / `DIFY_CONSOLE_API_URL` no longer point to `127.0.0.1`).

## Security & hygiene rules

- **Localhost-only binding:** Always bind nginx to `127.0.0.1:<port>:80` with `ports: !override`. Never bind `0.0.0.0` with auto-generated credentials.
- **Random credentials, never hardcoded:** Generate `SECRET_KEY` and `LOCAL_DIFY_PASSWORD` with Python `secrets` on each machine; never echo them in stdout, logs, or chat.
- **Zero real LLM keys in agent context:** Use `local-llm-mock` or Ollama with dummy key `sk-local-dev`. If the user explicitly asks to attach a real cloud LLM provider to local Dify, open `http://127.0.0.1:<port>` in the browser and pause for the **user** to paste the real key directly — never type or screenshot real API keys.
- **Keep repos clean:** Never place the Dify Docker checkout or `.local-admin.env` inside a workflow directory or `difycult` repo.

## References

| File | Read when |
|---|---|
| `references/docker-compose-setup.md` | Sparse-checking out Dify `docker/`, generating `docker/.env`, writing `docker-compose.override.yaml` (`127.0.0.1` + `!override`), and starting containers |
| `references/console-bootstrap.md` | Writing and running `bootstrap.py` for headless admin setup, Cookie/CSRF login, DSL import, publish, API key minting, and `.env` backup/upsert |
| `references/local-llm-setup.md` | Setting up `local-llm-mock` (`mock_openai.py`), wiring host Ollama, keeping `template.yml` unchanged, and handling Dify 1.x model provider plugins |
