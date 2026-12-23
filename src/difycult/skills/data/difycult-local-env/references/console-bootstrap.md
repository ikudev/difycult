# Headless Console API Bootstrap (`bootstrap.py`)

Use a local Python script (`~/.difycult/local-dify/bootstrap.py`, stdlib-only) to initialize Dify, authenticate via Cookie + CSRF (Dify v1.9.2+ and earlier Bearer fallback), import the compiled workflow, publish it, mint an app API key, and update `<workflow_dir>/.env` — **without echoing secrets to stdout or agent logs**.

## 1. Console API Endpoints Used

| Step | Method & Path | Notes |
|---|---|---|
| Setup status | `GET /console/api/setup` | `{"step": "not_started"}` on fresh DB; `{"step": "finished"}` after init |
| Admin init | `POST /console/api/setup` | `{"email", "name", "password"}` (only works when `not_started`) |
| Login | `POST /console/api/login` | `{"email", "password", "remember_me": true}` (`password` Base64-encoded on current Dify, plaintext fallback on older Dify); returns `{"result": "success"}` and sets `access_token` + `csrf_token` cookies (`__Host-`-prefixed over HTTPS; older Dify returns `data.access_token` in JSON) |
| Import DSL | `POST /console/api/apps/imports` | `{"mode": "yaml-content", "yaml_content": ...}` (pass `app_id` on re-import) |
| Confirm pending import | `POST /console/api/apps/imports/{import_id}/confirm` | Needed when Dify returns `status == "pending"` (e.g., DSL version prompt) |
| Publish workflow / chatflow | `POST /console/api/apps/{app_id}/workflows/publish` | Required before Service API (`e2e run`) works for `workflow` / `advanced-chat` |
| List / create API key | `GET` / `POST /console/api/apps/{app_id}/api-keys` | Returns `{"token": "app-..."}` |

> **CSRF & Cookie header requirement:** On Dify v1.9.2+, state-changing Console API calls require both `Cookie: access_token=<token>; csrf_token=<csrf>` and `X-CSRF-Token: <csrf>` (over HTTPS, Dify may prefix the cookie names with `__Host-`: `__Host-access_token`, `__Host-csrf_token`, which `difycult` includes automatically when `DIFY_CONSOLE_API_URL` uses `https://`). Store `DIFY_CONSOLE_CSRF_TOKEN` in `<workflow_dir>/.env` so `difycult deploy` and `difycult sync` send both headers automatically.

## 2. Reference `bootstrap.py` Script

Save to `~/.difycult/local-dify/bootstrap.py` and run:
`python3 ~/.difycult/local-dify/bootstrap.py --workflow-dir <dir> --base-url http://127.0.0.1:18080`

```python
#!/usr/bin/env python3
"""Headless local Dify bootstrapper (stdlib-only, secret-safe)."""
from __future__ import annotations

import argparse
import base64
import http.cookiejar
import json
import os
import re
import secrets
import shutil
import urllib.error
import urllib.request
from pathlib import Path

try:
    import yaml  # optional; falls back to stdlib parser below when absent
except ImportError:
    yaml = None


_MODE_TO_KEY_VAR = {
    "workflow": "DIFY_WORKFLOW_API_KEY",
    "advanced-chat": "DIFY_CHATFLOW_API_KEY",
    "chat": "DIFY_CHAT_API_KEY",
    "agent-chat": "DIFY_AGENT_API_KEY",
    "completion": "DIFY_COMPLETION_API_KEY",
}


class ConsoleClient:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.console_api = f"{self.base_url}/console/api"
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.access_token = ""
        self.csrf_token = ""

    def request(self, method: str, path: str, payload: dict | None = None) -> dict:
        url = f"{self.console_api}{path}"
        headers = {"Content-Type": "application/json"}
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        if self.csrf_token:
            headers["X-CSRF-Token"] = self.csrf_token
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"{method} {path} -> HTTP {exc.code}: {body[:300]}") from exc

    def _sync_cookies(self) -> None:
        for cookie in self.jar:
            if cookie.name in ("access_token", "__Host-access_token") and cookie.value:
                self.access_token = cookie.value
            elif cookie.name in ("csrf_token", "__Host-csrf_token") and cookie.value:
                self.csrf_token = cookie.value

    def ensure_admin_and_login(self, admin_env_path: Path) -> None:
        creds = _read_env(admin_env_path)
        email = creds.get("LOCAL_DIFY_EMAIL", "admin@difycult.local")
        password = creds.get("LOCAL_DIFY_PASSWORD", "")

        status = self.request("GET", "/setup").get("step")
        if status == "not_started":
            if not password:
                # Upper+lower+digits+punct satisfies typical Dify password rules
                password = f"Dify!{secrets.token_urlsafe(14)}9a"
            _write_env(admin_env_path, {"LOCAL_DIFY_EMAIL": email, "LOCAL_DIFY_PASSWORD": password}, mode=0o600)
            self.request("POST", "/setup", {"email": email, "name": "Local Admin", "password": password})
            print(f"[bootstrap] Initialized local admin ({email}); saved credentials to {admin_env_path}")
        elif not password:
            raise RuntimeError(
                f"Local Dify is already initialized, but {admin_env_path} has no LOCAL_DIFY_PASSWORD."
            )

        encoded_password = base64.b64encode(password.encode("utf-8")).decode("ascii")
        try:
            login_resp = self.request("POST", "/login", {"email": email, "password": encoded_password, "remember_me": True})
        except RuntimeError as first:
            try:
                login_resp = self.request("POST", "/login", {"email": email, "password": password, "remember_me": True})
            except RuntimeError as second:
                raise RuntimeError(f"Login failed (Base64: {first}; plaintext: {second})") from second
        self._sync_cookies()
        if not self.access_token:
            data = login_resp.get("data") if isinstance(login_resp.get("data"), dict) else login_resp
            self.access_token = str((data or {}).get("access_token") or "")
        if not self.access_token:
            raise RuntimeError("Login succeeded but no access_token cookie or JSON token was returned.")
        print("[bootstrap] Authenticated against local Console API (secrets omitted).")


def _read_env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip("'").strip('"')
    return out


def _write_env(path: Path, updates: dict[str, str], mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    seen = set()
    new_lines = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in line:
            k, _ = line.split("=", 1)
            k = k.strip()
            if k in updates:
                new_lines.append(f"{k}={updates[k]}")
                seen.add(k)
                continue
        new_lines.append(line)
    for k, v in updates.items():
        if k not in seen:
            new_lines.append(f"{k}={v}")
    path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    if mode is not None and os.name == "posix":
        os.chmod(path, mode)


def _is_remote_url(url: str) -> bool:
    u = url.strip().lower()
    return bool(u) and not (u.startswith("http://127.0.0.1") or u.startswith("http://localhost"))


def _parse_app_block_stdlib(text: str) -> dict[str, str]:
    """Minimal stdlib parser for top-level `app:` `name` and `mode` keys in template.yml."""
    in_app = False
    out: dict[str, str] = {}
    for line in text.splitlines():
        if re.match(r"^app\s*:\s*(?:#.*)?$", line):
            in_app = True
            continue
        if in_app:
            if line and not line[0].isspace() and not line.startswith("#"):
                break
            m = re.match(r"^\s+(name|mode)\s*:\s*['\"]?([^'\"#]+?)['\"]?\s*(?:#.*)?$", line)
            if m:
                out[m.group(1)] = m.group(2).strip()
    return out


def _detect_app_mode_and_dsl(wf_dir: Path) -> tuple[str, Path]:
    raw_text = (wf_dir / "template.yml").read_text(encoding="utf-8")
    if yaml is not None:
        template = yaml.safe_load(raw_text) or {}
        app_block = template.get("app") or {}
    else:
        app_block = _parse_app_block_stdlib(raw_text)
    app_name = str(app_block.get("name") or wf_dir.name)
    app_mode = str(app_block.get("mode") or "workflow").strip().lower()
    dsl_path = wf_dir / "dist" / f"{app_name}.yml"
    if not dsl_path.is_file():
        candidates = sorted((wf_dir / "dist").glob("*.yml"))
        if not candidates:
            raise RuntimeError(f"No compiled DSL found in {wf_dir / 'dist'}. Run `difycult build -C {wf_dir} --no-inject-env` first.")
        dsl_path = candidates[0]
    return app_mode, dsl_path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workflow-dir", required=True)
    parser.add_argument("--base-url", default="http://127.0.0.1:18080")
    parser.add_argument("--admin-env", default=str(Path.home() / ".difycult" / "local-dify" / ".local-admin.env"))
    parser.add_argument("--refresh-token", action="store_true", help="Only refresh Console token/CSRF in .env")
    args = parser.parse_args()

    wf_dir = Path(args.workflow_dir).resolve()
    env_path = wf_dir / ".env"
    existing_env = _read_env(env_path)

    # Back up remote .env once before overwriting with localhost values
    if env_path.is_file() and (
        _is_remote_url(existing_env.get("DIFY_BASE_URL", ""))
        or _is_remote_url(existing_env.get("DIFY_CONSOLE_API_URL", ""))
    ):
        backup = wf_dir / ".env.remote.bak"
        # The backup holds real keys, and a .gitignore that only lists `.env` does not cover it
        gitignore = wf_dir / ".gitignore"
        rules = gitignore.read_text(encoding="utf-8") if gitignore.is_file() else ""
        if not {".env.*", ".env*", backup.name} & {line.strip() for line in rules.splitlines()}:
            separator = "" if not rules or rules.endswith("\n") else "\n"
            gitignore.write_text(f"{rules}{separator}{backup.name}\n", encoding="utf-8")
        if not backup.exists():
            shutil.copy2(env_path, backup)
            print(f"[bootstrap] Backed up existing remote .env -> {backup}")

    client = ConsoleClient(args.base_url)
    client.ensure_admin_and_login(Path(args.admin_env))

    updates = {
        "DIFY_BASE_URL": f"{args.base_url.rstrip('/')}/v1",
        "DIFY_CONSOLE_API_URL": f"{args.base_url.rstrip('/')}/console/api",
        "DIFY_CONSOLE_TOKEN": client.access_token,
        "DIFY_CONSOLE_CSRF_TOKEN": client.csrf_token,
    }
    if args.refresh_token:
        _write_env(env_path, updates)
        print(f"[bootstrap] Refreshed Console tokens in {env_path}")
        return

    app_mode, dsl_path = _detect_app_mode_and_dsl(wf_dir)
    yaml_content = dsl_path.read_text(encoding="utf-8")

    # Reuse existing local app_id only if .env already pointed to this localhost instance
    reusing_local = not _is_remote_url(existing_env.get("DIFY_CONSOLE_API_URL", args.base_url))
    existing_app_id = existing_env.get("DIFY_APP_ID", "").strip() if reusing_local else ""

    import_payload: dict[str, str] = {"mode": "yaml-content", "yaml_content": yaml_content}
    if existing_app_id:
        import_payload["app_id"] = existing_app_id

    imp = client.request("POST", "/apps/imports", import_payload)
    if imp.get("status") == "pending" and imp.get("id"):
        imp = client.request("POST", f"/apps/imports/{imp['id']}/confirm", {})
    app_id = str(imp.get("app_id") or existing_app_id)
    if not app_id:
        raise RuntimeError(f"Import did not return app_id: status={imp.get('status')}")
    updates["DIFY_APP_ID"] = app_id
    print(f"[bootstrap] Imported {dsl_path.name} -> app_id={app_id} (status={imp.get('status')})")

    if app_mode in ("workflow", "advanced-chat"):
        client.request("POST", f"/apps/{app_id}/workflows/publish", {})
        print(f"[bootstrap] Published {app_mode} app_id={app_id}")

    key_var = _MODE_TO_KEY_VAR.get(app_mode, "DIFY_WORKFLOW_API_KEY")
    existing_key = existing_env.get(key_var, "").strip() if reusing_local else ""
    if not existing_key:
        created = client.request("POST", f"/apps/{app_id}/api-keys", {})
        token = str(created.get("token") or "")
        if not token:
            raise RuntimeError("Failed to mint Service API key from /api-keys response.")
        updates[key_var] = token
        print(f"[bootstrap] Created {key_var} (value omitted)")

    _write_env(env_path, updates)
    print(f"[bootstrap] Updated {env_path} successfully.")


if __name__ == "__main__":
    main()
```

*Security reminder:* Never print `access_token`, `csrf_token`, `LOCAL_DIFY_PASSWORD`, or `DIFY_*_API_KEY` values to stdout or paste them into chat.
