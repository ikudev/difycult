"""Typer commands for local workflow development (`lint`, `build`, `check`)."""
from pathlib import Path
from typing import Annotated, Optional

import typer

from difycult._cli_helpers import DistDirOpt, WorkflowDirOpt, resolve_dirs, run_guarded
from difycult.dev.build import build_dsl
from difycult.dev.check import check_workflow
from difycult.dev.lint import run_lint


def register_dev_commands(app: typer.Typer) -> None:
    """Register `lint`, `build`, and `check` on the root Typer app."""

    @app.command("lint")
    def cmd_lint(
        ctx: typer.Context,
        strict: Annotated[bool, typer.Option("--strict", help="Treat warnings as errors.")] = False,
        workflow_dir: WorkflowDirOpt = None,
    ) -> None:
        """Run static checks on template.yml and Code nodes."""
        wf_dir, _ = resolve_dirs(ctx, workflow_dir)
        run_guarded(lambda: run_lint(workflow_dir=wf_dir, strict=strict))

    @app.command("build")
    def cmd_build(
        ctx: typer.Context,
        inject_env: Annotated[
            bool,
            typer.Option("--inject-env/--no-inject-env", help="Populate workflow environment_variables from .env."),
        ] = True,
        out: Annotated[
            Optional[Path],
            typer.Option("--out", help="Output path (default: <dist-dir>/<name>.yml or .ifpkg)."),
        ] = None,
        output_format: Annotated[
            str,
            typer.Option("--format", help="Build artifact format: auto (default), yaml, or ifpkg."),
        ] = "auto",
        workflow_dir: WorkflowDirOpt = None,
        dist_dir: DistDirOpt = None,
    ) -> None:
        """Compile template.yml + nodes/*.py + prompts/*.prompt + skills/* into dist/<name>.yml|.ifpkg."""
        wf_dir, d_dir = resolve_dirs(ctx, workflow_dir, dist_dir)
        run_guarded(
            lambda: (
                build_dsl(
                    inject_env=inject_env,
                    out_path=str(out) if out else None,
                    workflow_dir=wf_dir,
                    dist_dir=d_dir,
                    output_format=output_format,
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
        wf_dir, d_dir = resolve_dirs(ctx, workflow_dir, dist_dir)
        run_guarded(
            lambda: check_workflow(
                inject_env=inject_env,
                out_path=str(out) if out else None,
                workflow_dir=wf_dir,
                dist_dir=d_dir,
                strict=strict,
                skip_lint=skip_lint,
            )
        )
