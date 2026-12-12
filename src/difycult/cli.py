"""Typer CLI entrypoint for difycult."""
from pathlib import Path
from typing import Annotated, Callable, Optional

import typer

from difycult import __version__
from difycult.commands.build import build_dsl
from difycult.commands.check import check_workflow
from difycult.commands.deploy import deploy_workflow
from difycult.commands.download import download_dsl
from difycult.commands.e2e import run_e2e_tests
from difycult.commands.init import DEFAULT_DSL_VERSION, init_workflow
from difycult.commands.lint import run_lint
from difycult.commands.pull import pull_workflow
from difycult.commands.test import run_unit_tests
from difycult.commands.unpack import import_workflow, unpack_dsl
from difycult.commands.upload import upload_dsl
from difycult.core.config import set_dist_dir, set_workflow_dir

app = typer.Typer(
    name="difycult",
    help="CLI toolkit for developing, testing, linting, and syncing a Dify workflow as code.",
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
)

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


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"difycult {__version__}")
        raise typer.Exit()


def _resolve_dirs(
    ctx: typer.Context,
    workflow_dir: Optional[Path] = None,
    dist_dir: Optional[Path] = None,
) -> tuple[str, str]:
    root_obj = ctx.obj or {}
    wf_choice = workflow_dir or root_obj.get("workflow_dir")
    dist_choice = dist_dir or root_obj.get("dist_dir")
    resolved_wf = set_workflow_dir(str(wf_choice) if wf_choice else None)
    resolved_dist = set_dist_dir(str(dist_choice) if dist_choice else None, workflow_dir=resolved_wf)
    return resolved_wf, resolved_dist


def _run_guarded(fn: Callable[[], Optional[int]]) -> None:
    try:
        rc = fn()
    except typer.Exit:
        raise
    except Exception as exc:
        typer.secho(f"[ERROR] {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from None
    if rc is not None and rc != 0:
        raise typer.Exit(code=rc)


@app.callback()
def root_callback(
    ctx: typer.Context,
    workflow_dir: WorkflowDirOpt = None,
    dist_dir: DistDirOpt = None,
    version: Annotated[
        Optional[bool],
        typer.Option(
            "--version",
            "-V",
            callback=_version_callback,
            is_eager=True,
            help="Show version and exit.",
        ),
    ] = None,
) -> None:
    """difycult CLI root options."""
    ctx.obj = {"workflow_dir": workflow_dir, "dist_dir": dist_dir}


@app.command("init")
def cmd_init(
    ctx: typer.Context,
    directory: Annotated[
        Optional[Path],
        typer.Argument(help="Target workflow directory (default: -C/--dir or current directory)."),
    ] = None,
    from_file: Annotated[
        Optional[Path],
        typer.Option("--from", help="Initialize from a Dify DSL (.yml/.yaml) or App Package (.ifpkg) file."),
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
    workflow_dir: WorkflowDirOpt = None,
    dist_dir: DistDirOpt = None,
) -> None:
    """Initialize a blank workflow directory or scaffold one from a DSL/.ifpkg file."""
    root_obj = ctx.obj or {}
    effective_dir = directory or workflow_dir or root_obj.get("workflow_dir")
    resolved_wf, resolved_dist = _resolve_dirs(ctx, effective_dir, dist_dir)
    _run_guarded(
        lambda: (
            init_workflow(
                resolved_wf,
                from_file=str(from_file) if from_file else None,
                dist_dir=resolved_dist,
                include_tools=include_tools,
                dsl_version=dsl_version,
            ),
            0,
        )[1]
    )


@app.command("import")
def cmd_import(
    ctx: typer.Context,
    file: Annotated[
        Path,
        typer.Argument(help="Path to a Dify DSL (.yml/.yaml) or App Package (.ifpkg) file."),
    ],
    directory: Annotated[
        Optional[Path],
        typer.Argument(help="Optional target workflow directory (defaults to ./<derived_name>)."),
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
    """Import a Dify DSL (.yml/.yaml) or App Package (.ifpkg) into a workflow directory."""
    root_obj = ctx.obj or {}
    effective_dir = directory or workflow_dir or root_obj.get("workflow_dir")
    dist_choice = dist_dir or root_obj.get("dist_dir")
    _run_guarded(
        lambda: (
            import_workflow(
                str(file),
                target_dir=str(effective_dir) if effective_dir else None,
                dist_dir=str(dist_choice) if dist_choice else None,
                include_tools=include_tools,
            ),
            0,
        )[1]
    )


@app.command(
    "test",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)
def cmd_test(
    ctx: typer.Context,
    workflow_dir: WorkflowDirOpt = None,
) -> None:
    """Run unit tests for the workflow (extra flags pass through to unittest)."""
    wf_dir, _ = _resolve_dirs(ctx, workflow_dir)
    _run_guarded(lambda: run_unit_tests(extra_args=list(ctx.args), workflow_dir=wf_dir))


@app.command("lint")
def cmd_lint(
    ctx: typer.Context,
    strict: Annotated[bool, typer.Option("--strict", help="Treat warnings as errors.")] = False,
    workflow_dir: WorkflowDirOpt = None,
) -> None:
    """Run static checks on template.yml and Code nodes."""
    wf_dir, _ = _resolve_dirs(ctx, workflow_dir)
    _run_guarded(lambda: run_lint(workflow_dir=wf_dir, strict=strict))


@app.command("build")
def cmd_build(
    ctx: typer.Context,
    inject_env: Annotated[
        bool,
        typer.Option("--inject-env/--no-inject-env", help="Populate workflow environment_variables from .env."),
    ] = True,
    out: Annotated[
        Optional[Path],
        typer.Option("--out", help="Output YAML path (default: <dist-dir>/<name>.yml)."),
    ] = None,
    workflow_dir: WorkflowDirOpt = None,
    dist_dir: DistDirOpt = None,
) -> None:
    """Compile template.yml + nodes/*.py into dist/<name>.yml."""
    wf_dir, d_dir = _resolve_dirs(ctx, workflow_dir, dist_dir)
    _run_guarded(
        lambda: (
            build_dsl(
                inject_env=inject_env,
                out_path=str(out) if out else None,
                workflow_dir=wf_dir,
                dist_dir=d_dir,
            ),
            0,
        )[1]
    )


@app.command("check")
def cmd_check(
    ctx: typer.Context,
    inject_env: Annotated[
        bool,
        typer.Option("--inject-env/--no-inject-env", help="Populate workflow environment_variables from .env."),
    ] = True,
    strict: Annotated[bool, typer.Option("--strict", help="Treat lint warnings as errors.")] = False,
    skip_lint: Annotated[bool, typer.Option("--skip-lint", help="Skip the template lint step.")] = False,
    out: Annotated[
        Optional[Path],
        typer.Option("--out", help="Output YAML path (default: <dist-dir>/<name>.yml)."),
    ] = None,
    workflow_dir: WorkflowDirOpt = None,
    dist_dir: DistDirOpt = None,
) -> None:
    """Run unit tests, lint template, and compile DSL on success."""
    wf_dir, d_dir = _resolve_dirs(ctx, workflow_dir, dist_dir)
    _run_guarded(
        lambda: check_workflow(
            inject_env=inject_env,
            out_path=str(out) if out else None,
            workflow_dir=wf_dir,
            dist_dir=d_dir,
            strict=strict,
            skip_lint=skip_lint,
        )
    )


@app.command(
    "e2e",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)
def cmd_e2e(
    ctx: typer.Context,
    workflow_dir: WorkflowDirOpt = None,
) -> None:
    """Run E2E tests against the live Dify Workflow API.

    Extra flags (such as --case, --dry-run, --timeout, --testcases, --user)
    are forwarded to e2e/run_e2e.py or the built-in E2E runner.
    """
    wf_dir, _ = _resolve_dirs(ctx, workflow_dir)
    _run_guarded(lambda: run_e2e_tests(extra_args=list(ctx.args), workflow_dir=wf_dir))


@app.command("unpack")
def cmd_unpack(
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
    wf_dir, d_dir = _resolve_dirs(ctx, workflow_dir, dist_dir)
    _run_guarded(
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


@app.command("download")
def cmd_download(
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
    wf_dir, d_dir = _resolve_dirs(ctx, workflow_dir, dist_dir)
    _run_guarded(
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


@app.command("upload")
def cmd_upload(
    ctx: typer.Context,
    file: Annotated[
        Optional[Path],
        typer.Option("--file", help="DSL (.yml/.yaml) or .ifpkg file to upload (default: <dist-dir>/<name>.yml)."),
    ] = None,
    app_id: Annotated[Optional[str], typer.Option("--app-id", help="Dify App ID override.")] = None,
    workflow_dir: WorkflowDirOpt = None,
    dist_dir: DistDirOpt = None,
) -> None:
    """Upload compiled DSL or .ifpkg package to Dify Cloud via Console API."""
    wf_dir, d_dir = _resolve_dirs(ctx, workflow_dir, dist_dir)
    _run_guarded(
        lambda: (
            upload_dsl(
                file_path=str(file) if file else None,
                app_id=app_id,
                workflow_dir=wf_dir,
                dist_dir=d_dir,
            ),
            0,
        )[1]
    )


@app.command("pull")
def cmd_pull(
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
    wf_dir, d_dir = _resolve_dirs(ctx, workflow_dir, dist_dir)
    _run_guarded(
        lambda: pull_workflow(
            app_id=app_id,
            file_path=str(file) if file else None,
            workflow_dir=wf_dir,
            dist_dir=d_dir,
            export_format=export_format,
            include_tools=include_tools,
        )
    )


def _do_deploy(
    ctx: typer.Context,
    inject_env: bool,
    file: Optional[Path],
    app_id: Optional[str],
    skip_lint: bool,
    workflow_dir: Optional[Path],
    dist_dir: Optional[Path],
) -> None:
    wf_dir, d_dir = _resolve_dirs(ctx, workflow_dir, dist_dir)
    _run_guarded(
        lambda: deploy_workflow(
            inject_env=inject_env,
            file_path=str(file) if file else None,
            app_id=app_id,
            workflow_dir=wf_dir,
            dist_dir=d_dir,
            skip_lint=skip_lint,
        )
    )


@app.command("deploy")
def cmd_deploy(
    ctx: typer.Context,
    inject_env: Annotated[
        bool,
        typer.Option("--inject-env/--no-inject-env", help="Populate workflow environment_variables from .env."),
    ] = True,
    file: Annotated[
        Optional[Path],
        typer.Option("--file", help="DSL file to upload (default: <dist-dir>/<name>.yml)."),
    ] = None,
    app_id: Annotated[Optional[str], typer.Option("--app-id", help="Dify App ID override.")] = None,
    skip_lint: Annotated[bool, typer.Option("--skip-lint", help="Skip the template lint step.")] = False,
    workflow_dir: WorkflowDirOpt = None,
    dist_dir: DistDirOpt = None,
) -> None:
    """Run unit tests, lint template, compile DSL, and upload to Dify Cloud."""
    _do_deploy(ctx, inject_env, file, app_id, skip_lint, workflow_dir, dist_dir)


@app.command("push")
def cmd_push(
    ctx: typer.Context,
    inject_env: Annotated[
        bool,
        typer.Option("--inject-env/--no-inject-env", help="Populate workflow environment_variables from .env."),
    ] = True,
    file: Annotated[
        Optional[Path],
        typer.Option("--file", help="DSL file to upload (default: <dist-dir>/<name>.yml)."),
    ] = None,
    app_id: Annotated[Optional[str], typer.Option("--app-id", help="Dify App ID override.")] = None,
    skip_lint: Annotated[bool, typer.Option("--skip-lint", help="Skip the template lint step.")] = False,
    workflow_dir: WorkflowDirOpt = None,
    dist_dir: DistDirOpt = None,
) -> None:
    """Alias for `deploy`."""
    _do_deploy(ctx, inject_env, file, app_id, skip_lint, workflow_dir, dist_dir)


def main() -> None:
    app(prog_name="difycult")
