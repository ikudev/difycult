"""Typer commands for `difycult sync` (`pull`, `download`, `upload`, `unpack`)."""
from pathlib import Path
from typing import Annotated, Optional

import typer

from difycult._cli_helpers import AllowEmptyOpt, DistDirOpt, WorkflowDirOpt, resolve_dirs, run_guarded
from difycult.scaffold.unpack import unpack_dsl
from difycult.sync.download import download_dsl
from difycult.sync.pull import pull_workflow
from difycult.sync.upload import upload_dsl

sync_app = typer.Typer(
    name="sync",
    help="Sync workflows with Dify Studio / Console API and exported packages.",
    no_args_is_help=True,
)


@sync_app.command("pull")
def cmd_sync_pull(
    ctx: typer.Context,
    app_id: Annotated[Optional[str], typer.Option("--app-id", help="Dify App ID override.")] = None,
    file: Annotated[
        Optional[Path],
        typer.Option("--file", help="Output/Input .yml or .ifpkg path (default: <dist-dir>/<name>.<ext>)."),
    ] = None,
    export_format: Annotated[
        Optional[str],
        typer.Option("--format", help="Export format: 'yaml' or 'ifpkg' (default: server default)."),
    ] = None,
    include_tools: Annotated[
        bool,
        typer.Option(
            "--include-tools/--no-include-tools",
            help="Also unpack bundled workflow tools from .ifpkg v2 packages.",
        ),
    ] = False,
    workflow_dir: WorkflowDirOpt = None,
    dist_dir: DistDirOpt = None,
) -> None:
    """Download DSL or .ifpkg package from Dify Cloud and unpack into the workflow directory."""
    wf_dir, d_dir = resolve_dirs(ctx, workflow_dir, dist_dir)
    run_guarded(
        lambda: pull_workflow(
            app_id=app_id,
            file_path=str(file) if file else None,
            workflow_dir=wf_dir,
            dist_dir=d_dir,
            export_format=export_format,
            include_tools=include_tools,
        )
    )


@sync_app.command("download")
def cmd_sync_download(
    ctx: typer.Context,
    app_id: Annotated[Optional[str], typer.Option("--app-id", help="Dify App ID override.")] = None,
    out: Annotated[
        Optional[Path],
        typer.Option("--out", help="Output path (default: <dist-dir>/<name>.yml or .ifpkg)."),
    ] = None,
    export_format: Annotated[
        Optional[str],
        typer.Option("--format", help="Export format: 'yaml' or 'ifpkg' (default: server default)."),
    ] = None,
    workflow_dir: WorkflowDirOpt = None,
    dist_dir: DistDirOpt = None,
) -> None:
    """Download workflow DSL or .ifpkg package from Dify Cloud via Console API."""
    wf_dir, d_dir = resolve_dirs(ctx, workflow_dir, dist_dir)
    run_guarded(
        lambda: (
            download_dsl(
                app_id=app_id,
                out_path=str(out) if out else None,
                workflow_dir=wf_dir,
                dist_dir=d_dir,
                export_format=export_format,
            ),
            0,
        )[1]
    )


@sync_app.command("upload")
def cmd_sync_upload(
    ctx: typer.Context,
    file: Annotated[
        Optional[Path],
        typer.Option("--file", help="DSL (.yml/.yaml) or .ifpkg file to upload (default: <dist-dir>/<name>.yml)."),
    ] = None,
    app_id: Annotated[Optional[str], typer.Option("--app-id", help="Dify App ID override.")] = None,
    allow_empty: AllowEmptyOpt = None,
    workflow_dir: WorkflowDirOpt = None,
    dist_dir: DistDirOpt = None,
) -> None:
    """Upload compiled DSL or .ifpkg package to Dify Cloud via Console API."""
    wf_dir, d_dir = resolve_dirs(ctx, workflow_dir, dist_dir)
    run_guarded(
        lambda: (
            upload_dsl(
                file_path=str(file) if file else None,
                app_id=app_id,
                workflow_dir=wf_dir,
                dist_dir=d_dir,
                allow_empty=allow_empty or (),
            ),
            0,
        )[1]
    )


@sync_app.command("unpack")
def cmd_sync_unpack(
    ctx: typer.Context,
    file: Annotated[
        Optional[Path],
        typer.Option(
            "--file",
            help="Input .yml/.yaml/.ifpkg file path (default: <dist-dir>/<name>.yml|.yaml|.ifpkg).",
        ),
    ] = None,
    include_tools: Annotated[
        bool,
        typer.Option(
            "--include-tools/--no-include-tools",
            help="Also unpack bundled workflow tools from .ifpkg v2 packages.",
        ),
    ] = False,
    workflow_dir: WorkflowDirOpt = None,
    dist_dir: DistDirOpt = None,
) -> None:
    """Unpack an exported DSL (.yml/.yaml) or App Package (.ifpkg) into template.yml and nodes/*.py."""
    wf_dir, d_dir = resolve_dirs(ctx, workflow_dir, dist_dir)
    run_guarded(
        lambda: (
            unpack_dsl(
                file_path=str(file) if file else None,
                workflow_dir=wf_dir,
                dist_dir=d_dir,
                include_tools=include_tools,
            ),
            0,
        )[1]
    )
