"""Typer command group for `difycult test` (`run`, `generate`, `status`)."""
from __future__ import annotations

import json
from typing import Annotated, List, Optional

import typer

from difycult._cli_helpers import WorkflowDirOpt, resolve_dirs, run_guarded
from difycult.test.evaluator import evaluate_unit_tests
from difycult.test.generator import generate_unit_tests
from difycult.test.runner import inspect_code_nodes, run_unit_tests

test_app = typer.Typer(
    name="test",
    help="Generate, run, evaluate, and inspect unit tests for Code nodes.",
    no_args_is_help=True,
)


@test_app.command(
    "run",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)
def cmd_test_run(
    ctx: typer.Context,
    node: Annotated[
        Optional[List[str]],
        typer.Option("--node", help="Target Code node module, node ID, or title (repeatable)."),
    ] = None,
    workflow_dir: WorkflowDirOpt = None,
) -> None:
    """Run unit tests for Code nodes (extra flags pass through to unittest)."""
    wf_dir, _ = resolve_dirs(ctx, workflow_dir)
    run_guarded(
        lambda: run_unit_tests(
            extra_args=list(ctx.args),
            workflow_dir=wf_dir,
            nodes=list(node) if node else None,
        )
    )


@test_app.command("generate")
def cmd_test_generate(
    ctx: typer.Context,
    node: Annotated[
        Optional[List[str]],
        typer.Option("--node", help="Target Code node module, node ID, or title (repeatable)."),
    ] = None,
    replace_stubs: Annotated[
        bool,
        typer.Option("--replace-stubs", help="Upgrade minimal unpack test_callable stubs into contract tests."),
    ] = False,
    force: Annotated[
        bool,
        typer.Option("--force", help="Overwrite existing unit test files."),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Show what would be generated without writing files."),
    ] = False,
    workflow_dir: WorkflowDirOpt = None,
) -> None:
    """Generate zero-dependency unittest files for Code nodes from template.yml."""
    wf_dir, _ = resolve_dirs(ctx, workflow_dir)
    run_guarded(
        lambda: (
            generate_unit_tests(
                workflow_dir=wf_dir,
                nodes=list(node) if node else None,
                replace_stubs=replace_stubs,
                force=force,
                dry_run=dry_run,
            ),
            0,
        )[1]
    )


@test_app.command("status")
def cmd_test_status(
    ctx: typer.Context,
    as_json: Annotated[bool, typer.Option("--json", help="Output unit test status as JSON.")] = False,
    workflow_dir: WorkflowDirOpt = None,
) -> None:
    """Inspect Code nodes in template.yml and report unit test coverage (tested/stub/missing)."""
    wf_dir, _ = resolve_dirs(ctx, workflow_dir)

    def _run() -> int:
        nodes = inspect_code_nodes(workflow_dir=wf_dir)
        counts = {
            "tested": sum(1 for n in nodes if n["status"] == "tested"),
            "stub": sum(1 for n in nodes if n["status"] == "stub"),
            "missing": sum(1 for n in nodes if n["status"] == "missing"),
        }
        payload = {"workflow_dir": wf_dir, "counts": counts, "nodes": nodes}
        if as_json:
            typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0

        typer.echo(
            f"Code nodes: {len(nodes)} total "
            f"({counts['tested']} tested, {counts['stub']} stub, {counts['missing']} missing)"
        )
        for n in nodes:
            typer.echo(
                f"  [{n['status']:7}] {n['title']} (id={n['node_id']}) -> {n['test_rel_path']}"
            )
        if counts["stub"] or counts["missing"]:
            typer.echo(
                "\nHint: Run 'difycult test generate --replace-stubs' to generate/upgrade contract tests."
            )
        return 0

    run_guarded(_run)


@test_app.command("evaluate")
def cmd_test_evaluate(
    ctx: typer.Context,
    node: Annotated[
        Optional[List[str]],
        typer.Option("--node", help="Target Code node module, node ID, or title (repeatable)."),
    ] = None,
    strict: Annotated[
        bool,
        typer.Option("--strict", help="Fail if any coverage, quality, or sandbox warning is present."),
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output evaluation report as JSON.")] = False,
    workflow_dir: WorkflowDirOpt = None,
) -> None:
    """Run unit tests, audit test quality & Dify sandbox rules, and triage failures."""
    wf_dir, _ = resolve_dirs(ctx, workflow_dir)

    def _run() -> int:
        report = evaluate_unit_tests(
            workflow_dir=wf_dir,
            nodes=list(node) if node else None,
            strict=strict,
        )
        if as_json:
            typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            ex = report["execution"]
            counts = report["counts"]
            typer.echo(f"Verdict  : {report['verdict']}")
            typer.echo(
                f"Executed : {ex['passed']}/{ex['tests_run']} passed "
                f"({ex['failed']} failed, {ex['errors']} error(s), {ex['skipped']} skipped)"
            )
            typer.echo(
                f"Coverage : {counts['tested']} tested, {counts['stub']} stub, {counts['missing']} missing"
            )
            if report["warnings"]:
                typer.echo(f"\nAudit warnings ({len(report['warnings'])}):")
                for w in report["warnings"]:
                    typer.echo(f"  - {w}")
            if report["failure_clusters"]:
                typer.echo(f"\nFailure clusters ({len(report['failure_clusters'])}):")
                for cl in report["failure_clusters"]:
                    typer.echo(
                        f"  - [{cl['category']}] {cl['module']} ({cl['count']} test(s): {', '.join(cl['test_ids'])})"
                    )
                    typer.echo(f"      Sample : {cl['sample_summary']}")
                    typer.echo(f"      Fix    : {cl['recommended_action']} (skill: {cl['handoff_skill']})")
        return 1 if report["verdict"] == "FAIL" else 0

    run_guarded(_run)
