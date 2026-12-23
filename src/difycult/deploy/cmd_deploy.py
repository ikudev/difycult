"""Typer command for `difycult deploy`."""
from pathlib import Path
from typing import Annotated, Optional

import typer

from difycult._cli_helpers import AllowEmptyOpt, DistDirOpt, WorkflowDirOpt, resolve_dirs, run_guarded
from difycult.deploy.deploy import deploy_workflow


def register_deploy_command(app: typer.Typer) -> None:
    """Register top-level `deploy` command on the root Typer app."""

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
        dry_run: Annotated[
            bool,
            typer.Option("--dry-run", help="Run test, lint, and build locally without uploading to Dify."),
        ] = False,
        allow_empty: AllowEmptyOpt = None,
        workflow_dir: WorkflowDirOpt = None,
        dist_dir: DistDirOpt = None,
    ) -> None:
        """Run unit tests, lint template, compile DSL, and upload to Dify Cloud."""
        wf_dir, d_dir = resolve_dirs(ctx, workflow_dir, dist_dir)
        run_guarded(
            lambda: deploy_workflow(
                inject_env=inject_env,
                file_path=str(file) if file else None,
                app_id=app_id,
                workflow_dir=wf_dir,
                dist_dir=d_dir,
                skip_lint=skip_lint,
                dry_run=dry_run,
                allow_empty=allow_empty or (),
            )
        )
