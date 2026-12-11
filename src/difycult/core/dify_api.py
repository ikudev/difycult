"""Client for Dify Console API (export / import)."""
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional, Tuple

from difycult import __version__


def get_console_config(workflow_name: str, app_id: Optional[str] = None) -> Tuple[str, str, str, dict]:
    """Retrieve Console URL, token, resolved App ID, and standard request headers."""
    console_url = os.environ.get("DIFY_CONSOLE_API_URL", "https://cloud.dify.ai/console/api").rstrip("/")
    token = os.environ.get("DIFY_CONSOLE_TOKEN", "").strip()
    resolved_app_id = (app_id or os.environ.get("DIFY_APP_ID", "")).strip()

    if not token:
        raise RuntimeError(f"DIFY_CONSOLE_TOKEN is not set in {workflow_name}/.env or environment.")

    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": f"difycult/{__version__}",
    }
    return console_url, token, resolved_app_id, headers


def export_dsl_from_cloud(workflow_name: str, app_id: Optional[str] = None) -> str:
    """Download and return raw DSL YAML string from Dify Console API."""
    console_url, token, resolved_app_id, headers = get_console_config(workflow_name, app_id)

    if not resolved_app_id:
        q = urllib.parse.urlencode({"page": 1, "limit": 100, "name": workflow_name})
        req = urllib.request.Request(f"{console_url}/apps?{q}", headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=30) as resp:
            apps = json.loads(resp.read().decode("utf-8")).get("data", [])
        matched = next((a for a in apps if a.get("name") == workflow_name), apps[0] if apps else None)
        if not matched:
            raise RuntimeError(f"No Dify app found matching '{workflow_name}'. Specify --app-id or DIFY_APP_ID.")
        resolved_app_id = matched["id"]
        print(f"[download] Resolved app '{matched.get('name')}' -> {resolved_app_id}")

    req = urllib.request.Request(
        f"{console_url}/apps/{resolved_app_id}/export?include_secret=false",
        headers=headers,
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read().decode("utf-8")

    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict) and "data" in parsed:
            raw = parsed["data"]
    except json.JSONDecodeError:
        pass

    return raw


def import_dsl_to_cloud(workflow_name: str, yaml_content: str, app_id: Optional[str] = None) -> dict:
    """Import DSL YAML string into Dify Console API."""
    console_url, token, resolved_app_id, headers = get_console_config(workflow_name, app_id)

    payload = {"mode": "yaml-content", "yaml_content": yaml_content}
    if resolved_app_id:
        payload["app_id"] = resolved_app_id

    req = urllib.request.Request(
        f"{console_url}/apps/imports",
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))
