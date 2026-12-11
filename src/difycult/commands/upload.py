"""Upload a compiled DSL .yml file to Dify Cloud via Console API."""
import os
from typing import Optional

from difycult.core.config import get_dist_dir, load_workflow_env
from difycult.core.dify_api import import_dsl_to_cloud


def upload_dsl(
    workflow_name: str,
    file_path: Optional[str] = None,
    app_id: Optional[str] = None,
    workflows_dir: Optional[str] = None,
    dist_dir: Optional[str] = None,
) -> dict:
    """Upload a compiled DSL YAML file to Dify Console API."""
    load_workflow_env(workflow_name, workflows_dir=workflows_dir)
    resolved_dist = os.path.abspath(dist_dir) if dist_dir else get_dist_dir()
    dsl_path = os.path.abspath(file_path or os.path.join(resolved_dist, f"{workflow_name}.yml"))
    if not os.path.isfile(dsl_path):
        raise FileNotFoundError(f"Compiled DSL file not found: {dsl_path}. Run 'difycult build {workflow_name}' first.")

    with open(dsl_path, encoding="utf-8") as f:
        yaml_content = f.read()

    res = import_dsl_to_cloud(workflow_name, yaml_content=yaml_content, app_id=app_id)
    print(f"[upload] Uploaded {dsl_path} to Dify (status={res.get('status')}, app_id={res.get('app_id', app_id)}).")
    return res
