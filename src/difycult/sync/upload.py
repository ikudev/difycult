"""Upload a compiled DSL (.yml/.yaml) or App Package (.ifpkg) file to Dify Cloud via Console API."""
import os
from typing import Iterable, List, Optional
import zipfile

from difycult.core.config import (
    get_workflow_dir,
    get_workflow_name,
    load_workflow_env,
    resolve_dist_dir,
)
from difycult.core.dify_api import import_dsl_to_cloud, import_ifpkg_to_cloud
from difycult.core.package import is_ifpkg_file, load_dsl_dict


def _resolve_upload_file(wf_name: str, resolved_dist: str) -> str:
    ifpkg_path = os.path.join(resolved_dist, f"{wf_name}.ifpkg")
    yml_candidates = [
        os.path.join(resolved_dist, f"{wf_name}{ext}")
        for ext in (".yml", ".yaml")
        if os.path.isfile(os.path.join(resolved_dist, f"{wf_name}{ext}"))
    ]
    if os.path.isfile(ifpkg_path):
        if not yml_candidates:
            return ifpkg_path
        newest_yml = max(os.path.getmtime(p) for p in yml_candidates)
        if os.path.getmtime(ifpkg_path) >= newest_yml:
            return ifpkg_path
        return yml_candidates[0]
    if yml_candidates:
        return yml_candidates[0]
    return os.path.join(resolved_dist, f"{wf_name}.yml")


def _is_empty(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def empty_env_variables(dsl_path: str) -> List[str]:
    """Names of the workflow environment variables that have no value in a compiled DSL or .ifpkg file."""
    workflow = load_dsl_dict(dsl_path).get("workflow")
    entries = (workflow.get("environment_variables") if isinstance(workflow, dict) else None) or []
    return [
        str(ev["name"])
        for ev in entries
        if isinstance(ev, dict) and ev.get("name") and _is_empty(ev.get("value"))
    ]


def empty_env_message(names: List[str]) -> str:
    """Explain what uploading these variables empty would do, and how to go on."""
    msg = (
        f"Environment variable(s) with no value: {', '.join(names)}. "
        "Uploading them would replace the values stored in Dify with empty ones. "
        "Set them in .env and build without --no-inject-env, or pass "
        f"{' '.join(f'--allow-empty {n}' for n in names)} for any that should be empty."
    )
    if any(n.startswith("DIFY_") for n in names):
        msg += " Names starting with DIFY_ are reserved for difycult and never filled in, so rename those variables."
    return msg


def upload_dsl(
    file_path: Optional[str] = None,
    app_id: Optional[str] = None,
    workflow_dir: Optional[str] = None,
    dist_dir: Optional[str] = None,
    allow_empty: Iterable[str] = (),
) -> dict:
    """Upload a compiled DSL YAML or .ifpkg archive to Dify Console API.

    Raises ``ValueError`` when an environment variable not named in ``allow_empty`` has no value.
    """
    wf_dir = get_workflow_dir(workflow_dir)
    wf_name = get_workflow_name(wf_dir)
    load_workflow_env(wf_dir)
    resolved_dist = resolve_dist_dir(dist_dir, workflow_dir=wf_dir)
    dsl_path = os.path.abspath(file_path) if file_path else _resolve_upload_file(wf_name, resolved_dist)
    if not os.path.isfile(dsl_path):
        raise FileNotFoundError(f"Compiled DSL file not found: {dsl_path}. Run 'difycult build' first.")

    is_ifpkg = is_ifpkg_file(dsl_path)
    if is_ifpkg and not zipfile.is_zipfile(dsl_path):
        raise ValueError(f"Invalid .ifpkg archive (not a valid ZIP file): {dsl_path}")
    empty = [n for n in empty_env_variables(dsl_path) if n not in set(allow_empty)]
    if empty:
        raise ValueError(f"Nothing was uploaded. {empty_env_message(empty)}")

    if is_ifpkg:
        res = import_ifpkg_to_cloud(wf_name, file_path=dsl_path, app_id=app_id)
    else:
        with open(dsl_path, encoding="utf-8") as f:
            yaml_content = f.read()
        res = import_dsl_to_cloud(wf_name, yaml_content=yaml_content, app_id=app_id)

    print(f"[upload] Uploaded {dsl_path} to Dify (status={res.get('status')}, app_id={res.get('app_id', app_id)}).")
    return res
