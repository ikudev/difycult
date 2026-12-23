"""Shared Typer options, directory resolution, and guarded command execution."""
from pathlib import Path
from typing import Annotated, Callable, Optional

import typer

from difycult.core.config import set_dist_dir, set_workflow_dir

WorkflowDirOpt = Annotated[
    Optional[Path],
    typer.Option(
        "--dir",
        "-C",
        help="Workflow directory (default: $DIFYCULT_DIR or current directory).",
    ),
]
DistDirOpt = Annotated[
    Optional[Path],
    typer.Option(
        "--dist-dir",
        help="Output directory for compiled/downloaded files (default: $DIFYCULT_DIST_DIR or <dir>/dist).",
    ),
]

AllowEmptyOpt = Annotated[
    Optional[list[str]],
    typer.Option(
        "--allow-empty",
        metavar="NAME",
        help="Upload this environment variable even though it has no value (repeatable).",
    ),
]


def resolve_dirs(
    ctx: typer.Context,
    workflow_dir: Optional[Path] = None,
    dist_dir: Optional[Path] = None,
) -> tuple[str, str]:
    """Resolve workflow_dir and dist_dir, honoring root ctx.obj defaults across subgroups."""
    root_ctx = ctx.find_root()
    root_obj = ctx.obj if isinstance(ctx.obj, dict) else (root_ctx.obj if isinstance(root_ctx.obj, dict) else {})
    wf_choice = workflow_dir or root_obj.get("workflow_dir")
    dist_choice = dist_dir or root_obj.get("dist_dir")
    resolved_wf = set_workflow_dir(str(wf_choice) if wf_choice else None)
    resolved_dist = set_dist_dir(str(dist_choice) if dist_choice else None, workflow_dir=resolved_wf)
    return resolved_wf, resolved_dist


def run_guarded(fn: Callable[[], Optional[int]]) -> None:
    """Execute a CLI action, converting uncaught exceptions into clean stderr exits."""
    try:
        rc = fn()
    except typer.Exit:
        raise
    except Exception as exc:
        typer.secho(f"[ERROR] {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from None
    if rc is not None and rc != 0:
        raise typer.Exit(code=rc)
