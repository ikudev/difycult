"""Typer commands for `difycult eval` (`llm` and `workflow` sub-groups)."""
import json
from pathlib import Path
from typing import Annotated, List, Optional

import typer

from difycult._cli_helpers import WorkflowDirOpt, resolve_dirs, run_guarded
from difycult.eval.analyzer import analyze_run
from difycult.eval.generator import generate_e2e_cases
from difycult.eval.runner import compare_reports, run_e2e_tests
from difycult.llm.cmd_llm import llm_eval_app

eval_app = typer.Typer(
    name="eval",
    help="Evaluate individual LLM nodes (eval llm) or full workflows end-to-end (eval workflow).",
    no_args_is_help=True,
)

workflow_eval_app = typer.Typer(
    name="workflow",
    help="Generate, validate, run, analyze, and compare full-workflow E2E evaluations against Dify.",
    no_args_is_help=True,
)

eval_app.add_typer(llm_eval_app, name="llm")
eval_app.add_typer(workflow_eval_app, name="workflow")


@workflow_eval_app.command("generate")
def cmd_eval_generate(
    ctx: typer.Context,
    out: Annotated[
        Optional[Path],
        typer.Option("--out", help="Output testcases JSON path (default: <dir>/e2e/testcases.json)."),
    ] = None,
    merge: Annotated[
        bool,
        typer.Option("--merge", help="Append generated cases whose case_id is not yet in testcases.json."),
    ] = False,
    force: Annotated[
        bool,
        typer.Option("--force", help="Overwrite existing testcases.json and generated fixtures."),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Preview generated cases and fixtures without writing files."),
    ] = False,
    workflow_dir: WorkflowDirOpt = None,
) -> None:
    """Generate starter e2e/testcases.json and e2e/input/ fixtures from template.yml."""
    wf_dir, _ = resolve_dirs(ctx, workflow_dir)
    run_guarded(
        lambda: (
            generate_e2e_cases(
                workflow_dir=wf_dir,
                out_path=str(out) if out else None,
                merge=merge,
                force=force,
                dry_run=dry_run,
            ),
            0,
        )[1]
    )


@workflow_eval_app.command(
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


@workflow_eval_app.command("validate")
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


@workflow_eval_app.command("analyze")
def cmd_eval_analyze(
    ctx: typer.Context,
    target: Annotated[
        Optional[Path],
        typer.Argument(help="Path to report.json or run_<timestamp>/ dir (default: latest run under e2e/output/)."),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Output analysis as JSON.")] = False,
    workflow_dir: WorkflowDirOpt = None,
) -> None:
    """Analyze an E2E run report and cluster failures by root cause."""
    wf_dir, _ = resolve_dirs(ctx, workflow_dir)

    def _run() -> int:
        summary = analyze_run(target=str(target) if target else None, workflow_dir=wf_dir)
        if as_json:
            typer.echo(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            typer.echo(
                f"Run      : {summary['passed']}/{summary['total']} passed ({summary['pass_rate']:.2f}%)  [{summary['run_dir']}]"
            )
            if not summary["clusters"]:
                typer.echo("Failures : none")
            else:
                typer.echo(f"\nFailure clusters ({len(summary['clusters'])}):")
                for cl in summary["clusters"]:
                    cids = ", ".join(cl["case_ids"])
                    typer.echo(f"  - [{cl['category']}] {cl['key']} ({cl['count']} case(s): {cids})")
                    if cl["sample_failure"]:
                        typer.echo(f"      Failure: {cl['sample_failure']}")
                    typer.echo(f"      Action : {cl['recommended_action']} (skill: {cl['handoff_skill']})")
                typer.echo("\nFailing cases:")
                for fc in summary["failing_cases"]:
                    node_info = ""
                    if fc.get("first_failing_node"):
                        fn = fc["first_failing_node"]
                        node_info = f" | node={fn.get('title')} ({fn.get('node_type')}, status={fn.get('status')})"
                    typer.echo(f"  * {fc['case_id']} [{fc['category']}] {fc['description']}{node_info}")
                    for msg in fc["failures"]:
                        typer.echo(f"      - {msg}")
        return 1 if summary["failed"] > 0 else 0

    run_guarded(_run)


@workflow_eval_app.command("compare")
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
