"""Typer commands for `difycult scaffold` and top-level `difycult create`."""
from pathlib import Path
from typing import Annotated, Optional

import typer

from difycult._cli_helpers import DistDirOpt, WorkflowDirOpt, resolve_dirs, run_guarded
from difycult.scaffold.create import DEFAULT_DSL_VERSION, create_workflow
from difycult.scaffold.unpack import unpack_dsl

scaffold_app = typer.Typer(
    name="scaffold",
    help="Scaffold, import, and unpack Dify workflow directories.",
    no_args_is_help=True,
)


def _do_create(
    ctx: typer.Context,
    directory: Optional[Path],
    from_file: Optional[Path],
    include_tools: bool,
    dsl_version: str,
    mode: str,
    workflow_dir: Optional[Path],
    dist_dir: Optional[Path],
) -> None:
    root_obj = ctx.obj if isinstance(ctx.obj, dict) else {}
    effective_dir = directory or workflow_dir or root_obj.get("workflow_dir")
    resolved_wf, resolved_dist = resolve_dirs(ctx, effective_dir, dist_dir)
    run_guarded(
        lambda: (
            create_workflow(
                resolved_wf,
                from_file=str(from_file) if from_file else None,
                dist_dir=resolved_dist,
                include_tools=include_tools,
                dsl_version=dsl_version,
                mode=mode,
            ),
            0,
        )[1]
    )


def cmd_create(
    ctx: typer.Context,
    directory: Annotated[
        Optional[Path],
        typer.Argument(help="Target workflow directory (default: -C/--dir or current directory)."),
    ] = None,
    from_file: Annotated[
        Optional[Path],
        typer.Option("--from", help="Scaffold from a Dify DSL (.yml/.yaml) or App Package (.ifpkg) file."),
    ] = None,
    include_tools: Annotated[
        bool,
        typer.Option(
            "--include-tools/--no-include-tools",
            help="Also unpack bundled workflow tools from .ifpkg v2 packages.",
        ),
    ] = False,
    dsl_version: Annotated[
        str,
        typer.Option("--dsl-version", help="Dify DSL version header for a blank workflow."),
    ] = DEFAULT_DSL_VERSION,
    mode: Annotated[
        str,
        typer.Option(
            "--mode",
            help="Blank app mode: 'workflow' (default), 'chatflow' ('advanced-chat'), 'chatbot' ('chat'), 'agent' ('agent-chat'), 'agent-v2' ('roster-agent'), or 'completion'.",
        ),
    ] = "workflow",
    workflow_dir: WorkflowDirOpt = None,
    dist_dir: DistDirOpt = None,
) -> None:
    """Create a blank Dify app directory (workflow, chatflow, chatbot, agent, agent-v2, completion), or scaffold from a DSL/.ifpkg file."""
    _do_create(ctx, directory, from_file, include_tools, dsl_version, mode, workflow_dir, dist_dir)


scaffold_app.command("create")(cmd_create)


@scaffold_app.command("import")
def cmd_scaffold_import(
    ctx: typer.Context,
    file: Annotated[
        Path,
        typer.Argument(help="Dify DSL (.yml/.yaml) or App Package (.ifpkg) file to import."),
    ],
    directory: Annotated[
        Optional[Path],
        typer.Argument(help="Target workflow directory (default: -C/--dir or current directory)."),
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
    """Import an exported Dify DSL (.yml/.yaml) or .ifpkg archive into a workflow directory."""
    _do_create(ctx, directory, file, include_tools, DEFAULT_DSL_VERSION, "workflow", workflow_dir, dist_dir)


@scaffold_app.command("unpack")
def cmd_scaffold_unpack(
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


def register_scaffold_commands(app: typer.Typer) -> None:
    """Register `scaffold` group and top-level `create` alias on root Typer app."""
    app.command("create")(cmd_create)
    app.add_typer(scaffold_app, name="scaffold")
