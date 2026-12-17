"""Client for Dify Console API (export / import)."""
import json
import os
from typing import Optional, Tuple
import urllib.error
import urllib.parse
import urllib.request
import uuid

from difycult import __version__
from difycult.core.package import is_ifpkg_bytes, load_ifpkg_bytes


def get_console_config(workflow_name: str = "", app_id: Optional[str] = None) -> Tuple[str, str, str, dict]:
    """Retrieve Console URL, token, resolved App ID, and standard request headers."""
    console_url = os.environ.get("DIFY_CONSOLE_API_URL", "https://cloud.dify.ai/console/api").rstrip("/")
    token = os.environ.get("DIFY_CONSOLE_TOKEN", "").strip()
    csrf_token = os.environ.get("DIFY_CONSOLE_CSRF_TOKEN", "").strip()
    resolved_app_id = (app_id or os.environ.get("DIFY_APP_ID", "")).strip()

    if not token:
        raise RuntimeError("DIFY_CONSOLE_TOKEN is not set in .env or environment.")

    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": f"difycult/{__version__}",
    }
    if csrf_token:
        headers["X-CSRF-Token"] = csrf_token
        cookie_parts = [f"access_token={token}", f"csrf_token={csrf_token}"]
        if console_url.lower().startswith("https://"):
            cookie_parts.extend([f"__Host-access_token={token}", f"__Host-csrf_token={csrf_token}"])
        headers["Cookie"] = "; ".join(cookie_parts)
    return console_url, token, resolved_app_id, headers


def _resolve_app_id(console_url: str, headers: dict, workflow_name: str, resolved_app_id: str) -> str:
    if resolved_app_id:
        return resolved_app_id
    q = urllib.parse.urlencode({"page": 1, "limit": 100, "name": workflow_name})
    req = urllib.request.Request(f"{console_url}/apps?{q}", headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=30) as resp:
        apps = json.loads(resp.read().decode("utf-8")).get("data", [])
    matched = next((a for a in apps if a.get("name") == workflow_name), apps[0] if apps else None)
    if not matched:
        raise RuntimeError(f"No Dify app found matching '{workflow_name}'. Specify --app-id or DIFY_APP_ID.")
    resolved = matched["id"]
    print(f"[download] Resolved app '{matched.get('name')}' -> {resolved}")
    return resolved


def _build_multipart_form_data(
    fields: dict[str, str],
    files: list[tuple[str, str, bytes, str]],
) -> tuple[bytes, str]:
    """Encode multipart/form-data body and return (body_bytes, boundary)."""
    boundary = f"----difycult-{uuid.uuid4().hex}"
    chunks: list[bytes] = []

    for name, value in fields.items():
        chunks.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{value}\r\n"
            ).encode("utf-8")
        )

    for field_name, filename, content, content_type in files:
        safe_filename = filename.replace('"', "_")
        chunks.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{field_name}"; filename="{safe_filename}"\r\n'
                f"Content-Type: {content_type}\r\n\r\n"
            ).encode("utf-8")
        )
        chunks.append(content)
        chunks.append(b"\r\n")

    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), boundary


def export_app_from_cloud(
    workflow_name: str = "",
    app_id: Optional[str] = None,
    export_format: Optional[str] = None,
) -> Tuple[bytes, str]:
    """Export an app from Dify Console API, returning (raw_bytes, 'dsl' | 'ifpkg')."""
    if export_format not in (None, "yaml", "ifpkg"):
        raise ValueError(f"Unsupported export format {export_format!r}. Expected 'yaml' or 'ifpkg'.")

    console_url, _token, resolved_app_id, headers = get_console_config(workflow_name, app_id)
    resolved_app_id = _resolve_app_id(console_url, headers, workflow_name, resolved_app_id)

    params = {"include_secret": "false"}
    if export_format is not None:
        params["format"] = export_format
    query = urllib.parse.urlencode(params)

    req = urllib.request.Request(
        f"{console_url}/apps/{resolved_app_id}/export?{query}",
        headers=headers,
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw_bytes = resp.read()
        content_type = resp.headers.get("Content-Type", "")

    if "application/zip" in content_type.lower() or is_ifpkg_bytes(raw_bytes):
        return raw_bytes, "ifpkg"

    raw_text = raw_bytes.decode("utf-8")
    try:
        parsed = json.loads(raw_text)
        if isinstance(parsed, dict) and isinstance(parsed.get("data"), str):
            raw_text = parsed["data"]
    except json.JSONDecodeError:
        pass
    return raw_text.encode("utf-8"), "dsl"


def export_dsl_from_cloud(workflow_name: str = "", app_id: Optional[str] = None) -> str:
    """Download and return raw DSL YAML string from Dify Console API."""
    data, fmt = export_app_from_cloud(workflow_name, app_id=app_id, export_format="yaml")
    if fmt == "ifpkg":
        return load_ifpkg_bytes(data, source_label=f"cloud:{workflow_name}").raw_yaml
    return data.decode("utf-8")


def import_dsl_to_cloud(workflow_name: str = "", yaml_content: str = "", app_id: Optional[str] = None) -> dict:
    """Import DSL YAML string into Dify Console API."""
    console_url, _token, resolved_app_id, headers = get_console_config(workflow_name, app_id)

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


def import_ifpkg_to_cloud(workflow_name: str = "", file_path: str = "", app_id: Optional[str] = None) -> dict:
    """Import a .ifpkg app package archive into Dify Console API via multipart/form-data."""
    console_url, _token, resolved_app_id, headers = get_console_config(workflow_name, app_id)

    with open(file_path, "rb") as f:
        raw_bytes = f.read()

    fname = os.path.basename(file_path)
    if not fname.lower().endswith(".ifpkg"):
        fname = f"{fname}.ifpkg"

    fields: dict[str, str] = {}
    if resolved_app_id:
        fields["app_id"] = resolved_app_id

    body, boundary = _build_multipart_form_data(
        fields=fields,
        files=[("file", fname, raw_bytes, "application/zip")],
    )
    multipart_headers = {**headers, "Content-Type": f"multipart/form-data; boundary={boundary}"}

    req = urllib.request.Request(
        f"{console_url}/apps/imports",
        data=body,
        headers=multipart_headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))
