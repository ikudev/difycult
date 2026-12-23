"""Typer CLI entrypoint for difycult — the Agent CLI for Dify workflows."""
import io
import sys
from typing import Annotated, Optional

import typer

from difycult import __version__
from difycult._cli_helpers import DistDirOpt, WorkflowDirOpt
from difycult._skills_check import check_skills_version
from difycult.agent_skills.cmd_skill import skill_app
from difycult.deploy.cmd_deploy import register_deploy_command
from difycult.dev.cmd_dev import register_dev_commands
from difycult.eval.cmd_eval import e2e_app
from difycult.info.cmd_info import register_info_command
from difycult.llm.cmd_llm import eval_app
from difycult.scaffold.cmd_scaffold import register_scaffold_commands
from difycult.setup.cmd_setup import register_setup_command
from difycult.setup.cmd_update import register_update_command
from difycult.sync.cmd_sync import sync_app
from difycult.test.cmd_test import test_app

app = typer.Typer(
    name="difycult",
    help=(
        "The Agent CLI for Dify workflows — scaffold, develop, evaluate, and sync Dify workflows as code.\n\n"
        "Quick start:\n"
        "  difycult setup                  Install CLI and difycult-* skills to coding agents\n"
        "  difycult create my-wf           Create a blank Start -> Code -> End workflow\n"
        "  difycult scaffold import f.yml  Scaffold from an exported DSL or .ifpkg archive\n"
        "  difycult test generate          Generate zero-dependency unit tests for Code nodes\n"
        "  difycult test run               Run unit tests for Code nodes\n"
        "  difycult test evaluate          Evaluate unit test quality, sandbox rules, and failures\n"
        "  difycult eval extract           Extract LLM node prompts into prompts/<slug>.prompt\n"
        "  difycult eval generate          Generate pydantic-evals datasets for LLM nodes\n"
        "  difycult eval run --dry-run     Validate LLM Dotprompts & inputs offline\n"
        "  difycult check                  Run unit tests, lint, and compile dist/<name>.yml\n"
        "  difycult e2e generate           Generate starter workflow E2E cases and fixtures\n"
        "  difycult e2e validate           Validate e2e/testcases.json offline\n"
        "  difycult e2e run --local        Run E2E cases without Dify, with mocked LLM replies\n"
        "  difycult e2e run --case N-01    Run workflow E2E tests against Dify Workflow API\n"
        "  difycult e2e analyze            Cluster workflow E2E failures and inspect failing nodes\n"
        "  difycult deploy                 Run checks and upload DSL via Console API"
    ),
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"difycult {__version__}")
        raise typer.Exit()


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
    if ctx.invoked_subcommand not in (None, "setup", "update"):
        check_skills_version()


register_setup_command(app)
register_update_command(app)
register_info_command(app)
register_scaffold_commands(app)
register_dev_commands(app)
app.add_typer(test_app, name="test")
app.add_typer(eval_app, name="eval")
app.add_typer(skill_app, name="skill")
app.add_typer(e2e_app, name="e2e")
app.add_typer(sync_app, name="sync")
register_deploy_command(app)


def main() -> None:
    # Piped output on Windows uses the legacy code page; never crash on characters it lacks.
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="replace")
    app(prog_name="difycult")
