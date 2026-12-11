"""Composite command: download DSL from Dify Cloud, then unpack it."""
from typing import Optional

from difycult.commands.download import download_dsl
from difycult.commands.unpack import unpack_dsl


def pull_workflow(
    workflow_name: str,
    app_id: Optional[str] = None,
    file_path: Optional[str] = None,
    workflows_dir: Optional[str] = None,
    dist_dir: Optional[str] = None,
) -> int:
    """Download DSL from Dify Cloud, then unpack."""
    print(f"==> 1/2: Downloading DSL from Dify Cloud ({workflow_name})")
    saved_path = download_dsl(
        workflow_name,
        app_id=app_id,
        out_path=file_path,
        workflows_dir=workflows_dir,
        dist_dir=dist_dir,
    )

    print(f"==> 2/2: Unpacking DSL into workflow directory ({workflow_name})")
    unpack_dsl(
        workflow_name,
        file_path=saved_path,
        workflows_dir=workflows_dir,
        dist_dir=dist_dir,
    )
    print(f"[SUCCESS] Successfully pulled and unpacked '{workflow_name}'.")
    return 0
