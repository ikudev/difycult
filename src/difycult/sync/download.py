"""Download a workflow DSL (.yml) or App Package (.ifpkg) from Dify Cloud into dist/."""
import os
from typing import Optional
import yaml

from difycult.core.config import (
    get_workflow_dir,
    get_workflow_name,
    load_workflow_env,
    resolve_dist_dir,
)
from difycult.core.dify_api import export_app_from_cloud


def _lookup_app_name(wf_dir: str, fallback: str) -> str:
    template_path = os.path.join(wf_dir, "template.yml")
    if os.path.isfile(template_path):
        try:
            with open(template_path, encoding="utf-8") as f:
                doc = yaml.safe_load(f) or {}
            name = (doc.get("app") or {}).get("name")
            if isinstance(name, str) and name.strip():
                return name.strip()
        except Exception:
            pass
    return fallback


def download_dsl(
    app_id: Optional[str] = None,
    out_path: Optional[str] = None,
    workflow_dir: Optional[str] = None,
    dist_dir: Optional[str] = None,
    export_format: Optional[str] = None,
) -> str:
    """Export workflow DSL or .ifpkg package from Dify Console API and write to out_path or dist/<name>.<ext>."""
    wf_dir = get_workflow_dir(workflow_dir)
    wf_name = get_workflow_name(wf_dir)
    load_workflow_env(wf_dir)
    app_lookup_name = _lookup_app_name(wf_dir, wf_name)

    raw_bytes, detected_format = export_app_from_cloud(
        app_lookup_name,
        app_id=app_id,
        export_format=export_format,
    )

    resolved_dist = resolve_dist_dir(dist_dir, workflow_dir=wf_dir)
    default_ext = "ifpkg" if detected_format == "ifpkg" else "yml"
    target = out_path or os.path.join(resolved_dist, f"{wf_name}.{default_ext}")
    os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
    with open(target, "wb") as f:
        f.write(raw_bytes)

    label = ".ifpkg package" if detected_format == "ifpkg" else "DSL"
    print(f"[download] Saved {label} to: {target}")
    return target
