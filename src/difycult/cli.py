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
from difycult.commands.init import init_workspace
from difycult.commands.lint import run_lint
from difycult.commands.list_workflows import list_workflows
from difycult.commands.pull import pull_workflow
from difycult.commands.test import run_unit_tests
from difycult.commands.unpack import unpack_dsl
from difycult.commands.upload import upload_dsl
from difycult.core.config import set_dist_dir, set_workflows_dir

app = typer.Typer(
    name="difycult",
    help="CLI toolkit for developing, testing, linting, and syncing Dify workflows as code.",
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
)

WorkflowsDirOpt = Annotated[
    Optional[Path],
    typer.Option(
        "--workflows-dir",
        "-w",
        help="Root directory containing workflows (default: $DIFYCULT_WORKFLOWS_DIR or ./workflows).",
    ),
]
DistDirOpt = Annotated[
    Optional[Path],
    typer.Option(
        "--dist-dir",
        help="Directory for compiled/downloaded DSL output (default: $DIFYCULT_DIST_DIR or ./dist).",
    ),
]


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"difycult {__version__}")
        raise typer.Exit()


def _resolve_dirs(
    ctx: typer.Context,
    workflows_dir: Optional[Path] = None,
    dist_dir: Optional[Path] = None,
) -> tuple[str, str]:
    root_obj = ctx.obj or {}
    wf_choice = workflows_dir or root_obj.get("workflows_dir")
    dist_choice = dist_dir or root_obj.get("dist_dir")
    resolved_wf = set_workflows_dir(str(wf_choice) if wf_choice else None)
    resolved_dist = set_dist_dir(str(dist_choice) if dist_choice else None)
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
    workflows_dir: WorkflowsDirOpt = None,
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
    ctx.obj = {"workflows_dir": workflows_dir, "dist_dir": dist_dir}


@app.command("init")
def cmd_init(
    ctx: typer.Context,
    workflow: Annotated[
        Optional[str],
        typer.Argument(help="Optional workflow name to scaffold under workflows/."),
    ] = None,
    workflows_dir: WorkflowsDirOpt = None,
    dist_dir: DistDirOpt = None,
) -> None:
    """Initialize a difycult workspace or scaffold a new workflow directory."""
    wf_dir, d_dir = _resolve_dirs(ctx, workflows_dir, dist_dir)
    _run_guarded(lambda: (init_workspace(workflow, workflows_dir=wf_dir, dist_dir=d_dir), 0)[1])


def _do_list(ctx: typer.Context, workflows_dir: Optional[Path]) -> None:
    wf_dir, _ = _resolve_dirs(ctx, workflows_dir)
    _run_guarded(lambda: list_workflows(workflows_dir=wf_dir))


@app.command("list")
def cmd_list(
    ctx: typer.Context,
    workflows_dir: WorkflowsDirOpt = None,
) -> None:
    """List workflows discovered in the active workflows directory."""
    _do_list(ctx, workflows_dir)


@app.command("ls", hidden=True)
def cmd_ls(
    ctx: typer.Context,
    workflows_dir: WorkflowsDirOpt = None,
) -> None:
    """Alias for `list`."""
    _do_list(ctx, workflows_dir)


@app.command(
    "test",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)
def cmd_test(
    ctx: typer.Context,
    workflow: Annotated[str, typer.Argument(help="Target workflow name under workflows directory.")],
    workflows_dir: WorkflowsDirOpt = None,
) -> None:
    """Run unit tests for a workflow (extra flags pass through to unittest)."""
    wf_dir, _ = _resolve_dirs(ctx, workflows_dir)
    _run_guarded(lambda: run_unit_tests(workflow, extra_args=list(ctx.args), workflows_dir=wf_dir))


@app.command("lint")
def cmd_lint(
    ctx: typer.Context,
    workflow: Annotated[str, typer.Argument(help="Target workflow name or path to workflow directory.")],
    strict: Annotated[bool, typer.Option("--strict", help="Treat warnings as errors.")] = False,
    workflows_dir: WorkflowsDirOpt = None,
) -> None:
    """Run static checks on template.yml and Code nodes."""
    wf_dir, _ = _resolve_dirs(ctx, workflows_dir)
    _run_guarded(lambda: run_lint(workflow, strict=strict, workflows_dir=wf_dir))


@app.command("build")
def cmd_build(
    ctx: typer.Context,
    workflow: Annotated[str, typer.Argument(help="Target workflow name under workflows directory.")],
    inject_env: Annotated[
        bool,
        typer.Option("--inject-env/--no-inject-env", help="Populate workflow environment_variables from .env."),
    ] = True,
    out: Annotated[
        Optional[Path],
        typer.Option("--out", help="Output YAML path (default: <dist-dir>/<workflow>.yml)."),
    ] = None,
    workflows_dir: WorkflowsDirOpt = None,
    dist_dir: DistDirOpt = None,
) -> None:
    """Compile template.yml + nodes/*.py into dist/<workflow>.yml."""
    wf_dir, d_dir = _resolve_dirs(ctx, workflows_dir, dist_dir)
    _run_guarded(
        lambda: (
            build_dsl(
                workflow,
                inject_env=inject_env,
                out_path=str(out) if out else None,
                workflows_dir=wf_dir,
                dist_dir=d_dir,
            ),
            0,
        )[1]
    )


@app.command("check")
def cmd_check(
    ctx: typer.Context,
    workflow: Annotated[str, typer.Argument(help="Target workflow name under workflows directory.")],
    inject_env: Annotated[
        bool,
        typer.Option("--inject-env/--no-inject-env", help="Populate workflow environment_variables from .env."),
    ] = True,
    strict: Annotated[bool, typer.Option("--strict", help="Treat lint warnings as errors.")] = False,
    skip_lint: Annotated[bool, typer.Option("--skip-lint", help="Skip the template lint step.")] = False,
    out: Annotated[
        Optional[Path],
        typer.Option("--out", help="Output YAML path (default: <dist-dir>/<workflow>.yml)."),
    ] = None,
    workflows_dir: WorkflowsDirOpt = None,
    dist_dir: DistDirOpt = None,
) -> None:
    """Run unit tests, lint template, and compile DSL on success."""
    wf_dir, d_dir = _resolve_dirs(ctx, workflows_dir, dist_dir)
    _run_guarded(
        lambda: check_workflow(
            workflow,
            inject_env=inject_env,
            out_path=str(out) if out else None,
            workflows_dir=wf_dir,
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
    workflow: Annotated[str, typer.Argument(help="Target workflow name under workflows directory.")],
    workflows_dir: WorkflowsDirOpt = None,
) -> None:
    """Run E2E tests against the live Dify Workflow API.

    Extra flags (such as --case, --dry-run, --timeout, --testcases, --user)
    are forwarded to e2e/run_e2e.py or the built-in E2E runner.
    """
    wf_dir, _ = _resolve_dirs(ctx, workflows_dir)
    _run_guarded(lambda: run_e2e_tests(workflow, extra_args=list(ctx.args), workflows_dir=wf_dir))


@app.command("unpack")
def cmd_unpack(
    ctx: typer.Context,
    workflow: Annotated[str, typer.Argument(help="Target workflow name under workflows directory.")],
    file: Annotated[
        Optional[Path],
        typer.Option("--file", help="Input .yml file path (default: <dist-dir>/<workflow>.yml)."),
    ] = None,
    workflows_dir: WorkflowsDirOpt = None,
    dist_dir: DistDirOpt = None,
) -> None:
    """Unpack an exported DSL into template.yml and nodes/*.py."""
    wf_dir, d_dir = _resolve_dirs(ctx, workflows_dir, dist_dir)
    _run_guarded(
        lambda: (
            unpack_dsl(
                workflow,
                file_path=str(file) if file else None,
                workflows_dir=wf_dir,
                dist_dir=d_dir,
            ),
            0,
        )[1]
    )


@app.command("download")
def cmd_download(
    ctx: typer.Context,
    workflow: Annotated[str, typer.Argument(help="Target workflow name under workflows directory.")],
    app_id: Annotated[Optional[str], typer.Option("--app-id", help="Dify App ID override.")] = None,
    out: Annotated[
        Optional[Path],
        typer.Option("--out", help="Output YAML path (default: <dist-dir>/<workflow>.yml)."),
    ] = None,
    workflows_dir: WorkflowsDirOpt = None,
    dist_dir: DistDirOpt = None,
) -> None:
    """Download workflow DSL from Dify Cloud via Console API."""
    wf_dir, d_dir = _resolve_dirs(ctx, workflows_dir, dist_dir)
    _run_guarded(
        lambda: (
            download_dsl(
                workflow,
                app_id=app_id,
                out_path=str(out) if out else None,
                workflows_dir=wf_dir,
                dist_dir=d_dir,
            ),
            0,
        )[1]
    )


@app.command("upload")
def cmd_upload(
    ctx: typer.Context,
    workflow: Annotated[str, typer.Argument(help="Target workflow name under workflows directory.")],
    file: Annotated[
        Optional[Path],
        typer.Option("--file", help="DSL file to upload (default: <dist-dir>/<workflow>.yml)."),
    ] = None,
    app_id: Annotated[Optional[str], typer.Option("--app-id", help="Dify App ID override.")] = None,
    workflows_dir: WorkflowsDirOpt = None,
    dist_dir: DistDirOpt = None,
) -> None:
    """Upload compiled DSL to Dify Cloud via Console API."""
    wf_dir, d_dir = _resolve_dirs(ctx, workflows_dir, dist_dir)
    _run_guarded(
        lambda: (
            upload_dsl(
                workflow,
                file_path=str(file) if file else None,
                app_id=app_id,
                workflows_dir=wf_dir,
                dist_dir=d_dir,
            ),
            0,
        )[1]
    )


@app.command("pull")
def cmd_pull(
    ctx: typer.Context,
    workflow: Annotated[str, typer.Argument(help="Target workflow name under workflows directory.")],
    app_id: Annotated[Optional[str], typer.Option("--app-id", help="Dify App ID override.")] = None,
    file: Annotated[
        Optional[Path],
        typer.Option("--file", help="Output/Input .yml path (default: <dist-dir>/<workflow>.yml)."),
    ] = None,
    workflows_dir: WorkflowsDirOpt = None,
    dist_dir: DistDirOpt = None,
) -> None:
    """Download DSL from Dify Cloud and unpack into workflows directory."""
    wf_dir, d_dir = _resolve_dirs(ctx, workflows_dir, dist_dir)
    _run_guarded(
        lambda: pull_workflow(
            workflow,
            app_id=app_id,
            file_path=str(file) if file else None,
            workflows_dir=wf_dir,
            dist_dir=d_dir,
        )
    )


def _do_deploy(
    ctx: typer.Context,
    workflow: str,
    inject_env: bool,
    file: Optional[Path],
    app_id: Optional[str],
    skip_lint: bool,
    workflows_dir: Optional[Path],
    dist_dir: Optional[Path],
) -> None:
    wf_dir, d_dir = _resolve_dirs(ctx, workflows_dir, dist_dir)
    _run_guarded(
        lambda: deploy_workflow(
            workflow,
            inject_env=inject_env,
            file_path=str(file) if file else None,
            app_id=app_id,
            workflows_dir=wf_dir,
            dist_dir=d_dir,
            skip_lint=skip_lint,
        )
    )


@app.command("deploy")
def cmd_deploy(
    ctx: typer.Context,
    workflow: Annotated[str, typer.Argument(help="Target workflow name under workflows directory.")],
    inject_env: Annotated[
        bool,
        typer.Option("--inject-env/--no-inject-env", help="Populate workflow environment_variables from .env."),
    ] = True,
    file: Annotated[
        Optional[Path],
        typer.Option("--file", help="DSL file to upload (default: <dist-dir>/<workflow>.yml)."),
    ] = None,
    app_id: Annotated[Optional[str], typer.Option("--app-id", help="Dify App ID override.")] = None,
    skip_lint: Annotated[bool, typer.Option("--skip-lint", help="Skip the template lint step.")] = False,
    workflows_dir: WorkflowsDirOpt = None,
    dist_dir: DistDirOpt = None,
) -> None:
    """Run unit tests, lint template, compile DSL, and upload to Dify Cloud."""
    _do_deploy(ctx, workflow, inject_env, file, app_id, skip_lint, workflows_dir, dist_dir)


@app.command("push")
def cmd_push(
    ctx: typer.Context,
    workflow: Annotated[str, typer.Argument(help="Target workflow name under workflows directory.")],
    inject_env: Annotated[
        bool,
        typer.Option("--inject-env/--no-inject-env", help="Populate workflow environment_variables from .env."),
    ] = True,
    file: Annotated[
        Optional[Path],
        typer.Option("--file", help="DSL file to upload (default: <dist-dir>/<workflow>.yml)."),
    ] = None,
    app_id: Annotated[Optional[str], typer.Option("--app-id", help="Dify App ID override.")] = None,
    skip_lint: Annotated[bool, typer.Option("--skip-lint", help="Skip the template lint step.")] = False,
    workflows_dir: WorkflowsDirOpt = None,
    dist_dir: DistDirOpt = None,
) -> None:
    """Alias for `deploy`."""
    _do_deploy(ctx, workflow, inject_env, file, app_id, skip_lint, workflows_dir, dist_dir)


def main() -> None:
    app(prog_name="difycult")
