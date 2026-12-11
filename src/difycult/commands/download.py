"""Download a workflow DSL from Dify Cloud into dist/<workflow_name>.yml."""
import os
from typing import Optional

from difycult.core.config import get_dist_dir, load_workflow_env
from difycult.core.dify_api import export_dsl_from_cloud


def download_dsl(
    workflow_name: str,
    app_id: Optional[str] = None,
    out_path: Optional[str] = None,
    workflows_dir: Optional[str] = None,
    dist_dir: Optional[str] = None,
) -> str:
    """Export workflow DSL from Dify Console API and write to out_path or dist/<workflow>.yml."""
    load_workflow_env(workflow_name, workflows_dir=workflows_dir)
    raw = export_dsl_from_cloud(workflow_name, app_id=app_id)

    resolved_dist = os.path.abspath(dist_dir) if dist_dir else get_dist_dir()
    target = out_path or os.path.join(resolved_dist, f"{workflow_name}.yml")
    os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
    with open(target, "w", encoding="utf-8") as f:
        f.write(raw)

    print(f"[download] Saved DSL to: {target}")
    return target
