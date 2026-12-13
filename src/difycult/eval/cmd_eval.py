"""Typer commands for `difycult eval` (`run`, `validate`, `compare`)."""
import json
from pathlib import Path
from typing import Annotated, List, Optional

import typer

from difycult._cli_helpers import WorkflowDirOpt, resolve_dirs, run_guarded
from difycult.eval.runner import compare_reports, run_e2e_tests

eval_app = typer.Typer(
    name="eval",
    help="Validate, run, and compare workflow E2E evaluations.",
    no_args_is_help=True,
)


@eval_app.command(
    "run",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)
def cmd_eval_run(
    ctx: typer.Context,
    workflow_dir: WorkflowDirOpt = None,
) -> None:
    """Run E2E tests against the live Dify Workflow API.

    Extra flags (such as --case, --dry-run, --timeout, --testcases, --user)
    are forwarded to e2e/run_e2e.py or the built-in E2E runner.
    """
    wf_dir, _ = resolve_dirs(ctx, workflow_dir)
    run_guarded(lambda: run_e2e_tests(extra_args=list(ctx.args), workflow_dir=wf_dir))


@eval_app.command("validate")
def cmd_eval_validate(
    ctx: typer.Context,
    testcases: Annotated[
        Optional[Path],
        typer.Option("--testcases", help="Path to testcases JSON (default: <dir>/e2e/testcases.json)."),
    ] = None,
    case: Annotated[
        Optional[List[str]],
        typer.Option("--case", help="Validate only specific case_id(s) (repeatable)."),
    ] = None,
    workflow_dir: WorkflowDirOpt = None,
) -> None:
    """Validate e2e/testcases.json and local input fixtures offline without calling Dify."""
    wf_dir, _ = resolve_dirs(ctx, workflow_dir)
    args: list[str] = ["--dry-run"]
    if testcases is not None:
        args.extend(["--testcases", str(testcases)])
    for cid in case or []:
        args.extend(["--case", cid])
    run_guarded(lambda: run_e2e_tests(extra_args=args, workflow_dir=wf_dir))


@eval_app.command("compare")
def cmd_eval_compare(
    baseline: Annotated[Path, typer.Argument(help="Baseline report.json path.")],
    candidate: Annotated[Path, typer.Argument(help="Candidate report.json path.")],
    as_json: Annotated[bool, typer.Option("--json", help="Output comparison as JSON.")] = False,
) -> None:
    """Compare two E2E report.json files and highlight regressions or fixes."""

    def _run() -> int:
        summary = compare_reports(str(baseline), str(candidate))
        if as_json:
            typer.echo(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            b = summary["baseline"]
            c = summary["candidate"]
            delta = summary["pass_rate_delta"]
            sign = "+" if delta > 0 else ""
            typer.echo(
                f"Baseline : {b['passed']}/{b['total']} ({b['pass_rate']:.2f}%)  [{b['path']}]"
            )
            typer.echo(
                f"Candidate: {c['passed']}/{c['total']} ({c['pass_rate']:.2f}%)  [{c['path']}]"
            )
            typer.echo(f"Delta    : {sign}{delta:.2f}%")
            if summary["fixes"]:
                typer.echo(f"Fixed    : {', '.join(summary['fixes'])}")
            if summary["regressions"]:
                typer.echo(f"Regressed: {', '.join(summary['regressions'])}")
            if summary["added"]:
                typer.echo(f"Added    : {', '.join(summary['added'])}")
            if summary["removed"]:
                typer.echo(f"Removed  : {', '.join(summary['removed'])}")
        return 1 if summary["regressions"] else 0

    run_guarded(_run)
