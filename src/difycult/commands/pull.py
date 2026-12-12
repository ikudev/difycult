"""Composite command: download DSL or .ifpkg package from Dify Cloud, then unpack it."""
from typing import Optional

from difycult.commands.download import download_dsl
from difycult.commands.unpack import unpack_dsl
from difycult.core.config import get_workflow_dir, get_workflow_name


def pull_workflow(
    app_id: Optional[str] = None,
    file_path: Optional[str] = None,
    workflow_dir: Optional[str] = None,
    dist_dir: Optional[str] = None,
    export_format: Optional[str] = None,
    include_tools: bool = False,
) -> int:
    """Download DSL or .ifpkg package from Dify Cloud, then unpack."""
    wf_dir = get_workflow_dir(workflow_dir)
    wf_name = get_workflow_name(wf_dir)

    print(f"==> 1/2: Downloading from Dify Cloud ({wf_name})")
    saved_path = download_dsl(
        app_id=app_id,
        out_path=file_path,
        workflow_dir=wf_dir,
        dist_dir=dist_dir,
        export_format=export_format,
    )

    print(f"==> 2/2: Unpacking into workflow directory ({wf_name})")
    unpack_dsl(
        file_path=saved_path,
        workflow_dir=wf_dir,
        dist_dir=dist_dir,
        include_tools=include_tools,
    )
    print(f"[SUCCESS] Successfully pulled and unpacked '{wf_name}'.")
    return 0
