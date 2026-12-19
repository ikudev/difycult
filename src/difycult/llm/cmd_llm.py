"""Typer commands for `difycult eval` (`status`, `extract`, `generate`, `run`, `analyze`, `compare`)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, List, Optional

import typer

from difycult._cli_helpers import WorkflowDirOpt, resolve_dirs, run_guarded
from difycult.llm.analyzer import analyze_llm_run
from difycult.llm.generator import generate_llm_evals
from difycult.llm.prompts import extract_llm_prompts, inspect_llm_nodes
from difycult.llm.runner import compare_llm_reports, run_llm_evals

eval_app = typer.Typer(
    name="eval",
    help="Extract LLM/Agent node Dotprompts and generate, run, analyze, and compare their evaluations (pydantic-evals).",
    no_args_is_help=True,
)


@eval_app.command("status")
def cmd_llm_status(
    ctx: typer.Context,
    as_json: Annotated[bool, typer.Option("--json", help="Output LLM/Agent node status as JSON.")] = False,
    workflow_dir: WorkflowDirOpt = None,
) -> None:
    """Inspect LLM and Agent nodes in template.yml, their prompt extraction status, and eval datasets."""
    wf_dir, _ = resolve_dirs(ctx, workflow_dir)

    def _run() -> int:
        nodes = inspect_llm_nodes(workflow_dir=wf_dir)
        payload = {
            "workflow_dir": wf_dir,
            "llm_node_count": sum(
                1 for n in nodes if n.get("source_kind") not in ("agent_node", "agent_v2_node", "roster_agent")
            ),
            "agent_node_count": sum(
                1 for n in nodes if n.get("source_kind") in ("agent_node", "agent_v2_node", "roster_agent")
            ),
            "nodes": [
                {
                    "node_id": n["node_id"],
                    "kind": "agent"
                    if n.get("source_kind") in ("agent_node", "agent_v2_node", "roster_agent")
                    else "llm",
                    "title": n["title"],
                    "slug": n["slug"],
                    "prompt_format": n.get("prompt_format"),
                    "prompt_status": n["prompt_status"],
                    "prompt_file": n.get("prompt_file"),
                    "prompt_files": [m["file_rel"] or "inline" for m in n["messages"]],
                    "input_vars": [v["alias"] for v in n["input_vars"]],
                    "model": n.get("dotprompt_model") or f"{n['model'].get('provider', '')}:{n['model'].get('name', '')}".strip(":"),
                    "structured_output": n["structured_output_enabled"],
                    "output_format": n.get("output_format"),
                    "eval_rel_path": n["eval_rel_path"],
                    "eval_status": n["eval_status"],
                    "eval_case_count": n["eval_case_count"],
                    **(
                        {
                            "tools": [t["name"] for t in n.get("tools") or []],
                            **({"skills": [s["name"] for s in n.get("skills") or []]} if n.get("skills") else {}),
                        }
                        if n.get("source_kind") in ("agent_node", "agent_v2_node", "roster_agent")
                        else {}
                    ),
                }
                for n in nodes
            ],
        }
        if as_json:
            typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0

        if not nodes:
            typer.echo("No LLM or Agent nodes found in template.yml.")
            return 0

        typer.echo(f"LLM/Agent nodes: {len(nodes)} total")
        for n in payload["nodes"]:
            tools_note = f", tools={n['tools']}" if "tools" in n else ""
            skills_note = f", skills={n['skills']}" if "skills" in n else ""
            typer.echo(
                f"  [{n['kind']:5} | {n['prompt_status']:9} | eval:{n['eval_status']:7}] "
                f"{n['title']} (slug={n['slug']}, id={n['node_id']}, inputs={n['input_vars']}{tools_note}{skills_note})"
            )
        return 0

    run_guarded(_run)


@eval_app.command("extract")
def cmd_llm_extract(
    ctx: typer.Context,
    node: Annotated[
        Optional[List[str]],
        typer.Option("--node", help="Target LLM/Agent node slug, node ID, or title (repeatable)."),
    ] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Preview extraction without writing files.")] = False,
    workflow_dir: WorkflowDirOpt = None,
) -> None:
    """Extract inline LLM prompts and Agent instructions from template.yml into Dotprompt files (prompts/<slug>.prompt)."""
    wf_dir, _ = resolve_dirs(ctx, workflow_dir)
    run_guarded(
        lambda: (
            extract_llm_prompts(
                workflow_dir=wf_dir,
                nodes=list(node) if node else None,
                dry_run=dry_run,
            ),
            0,
        )[1]
    )


@eval_app.command("generate")
def cmd_llm_generate(
    ctx: typer.Context,
    node: Annotated[
        Optional[List[str]],
        typer.Option("--node", help="Target LLM/Agent node slug, node ID, or title (repeatable)."),
    ] = None,
    force: Annotated[bool, typer.Option("--force", help="Overwrite existing llm_evals/eval_<slug>.yaml files.")] = False,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Preview dataset generation without writing files.")] = False,
    workflow_dir: WorkflowDirOpt = None,
) -> None:
    """Generate starter pydantic-evals datasets (llm_evals/eval_<slug>.yaml) for LLM/Agent nodes (plus Agent tool mocks)."""
    wf_dir, _ = resolve_dirs(ctx, workflow_dir)
    run_guarded(
        lambda: (
            generate_llm_evals(
                workflow_dir=wf_dir,
                nodes=list(node) if node else None,
                force=force,
                dry_run=dry_run,
            ),
            0,
        )[1]
    )


@eval_app.command("run")
def cmd_llm_run(
    ctx: typer.Context,
    node: Annotated[
        Optional[List[str]],
        typer.Option("--node", help="Target LLM/Agent node slug, node ID, or title (repeatable)."),
    ] = None,
    case: Annotated[
        Optional[List[str]],
        typer.Option("--case", help="Run only specific case name(s) (repeatable)."),
    ] = None,
    model: Annotated[
        Optional[str],
        typer.Option("--model", help="Model override for prompt execution (e.g. openai:gpt-4o-mini)."),
    ] = None,
    judge_model: Annotated[
        Optional[str],
        typer.Option("--judge-model", help="Model override for LLMJudge evaluators."),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Render prompts and validate case placeholders offline without LLM calls."),
    ] = False,
    concurrency: Annotated[
        Optional[int],
        typer.Option("--concurrency", help="Max concurrent pydantic-evals case evaluations."),
    ] = None,
    live_tools: Annotated[
        bool,
        typer.Option(
            "--live-tools",
            help="Agent nodes: call the MCP servers in llm_evals/tools_<slug>.yaml instead of mocked tools.",
        ),
    ] = False,
    workflow_dir: WorkflowDirOpt = None,
) -> None:
    """Run pydantic-evals evaluations for extracted/inline LLM and Agent nodes."""
    wf_dir, _ = resolve_dirs(ctx, workflow_dir)
    run_guarded(
        lambda: run_llm_evals(
            workflow_dir=wf_dir,
            nodes=list(node) if node else None,
            cases=list(case) if case else None,
            model=model,
            judge_model=judge_model,
            dry_run=dry_run,
            concurrency=concurrency,
            live_tools=live_tools,
        )[0]
    )


@eval_app.command("analyze")
def cmd_llm_analyze(
    ctx: typer.Context,
    target: Annotated[
        Optional[Path],
        typer.Argument(help="Path to report.json or run_<timestamp>/ dir (default: latest run under llm_evals/output/)."),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Output analysis as JSON.")] = False,
    workflow_dir: WorkflowDirOpt = None,
) -> None:
    """Analyze an LLM eval run report and cluster failures by root cause."""
    wf_dir, _ = resolve_dirs(ctx, workflow_dir)

    def _run() -> int:
        summary = analyze_llm_run(target=str(target) if target else None, workflow_dir=wf_dir)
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
                    typer.echo(
                        f"  - [{cl['category']}] {cl['node_slug']} / {cl['evaluator_name']} "
                        f"({cl['count']} case(s): {', '.join(cl['cases'])})"
                    )
                    typer.echo(f"      Reason : {cl['sample_reason']}")
                    typer.echo(f"      Action : {cl['recommended_action']} (skill: {cl['handoff_skill']})")
        return 1 if summary["failed"] > 0 else 0

    run_guarded(_run)


@eval_app.command("compare")
def cmd_llm_compare(
    baseline: Annotated[Path, typer.Argument(help="Baseline llm_evals report.json path.")],
    candidate: Annotated[Path, typer.Argument(help="Candidate llm_evals report.json path.")],
    as_json: Annotated[bool, typer.Option("--json", help="Output comparison as JSON.")] = False,
) -> None:
    """Compare two LLM eval report.json files for regressions or fixes."""

    def _run() -> int:
        summary = compare_llm_reports(str(baseline), str(candidate))
        if as_json:
            typer.echo(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            b = summary["baseline"]
            c = summary["candidate"]
            delta = summary["pass_rate_delta"]
            sign = "+" if delta > 0 else ""
            typer.echo(f"Baseline : {b['passed']}/{b['total']} ({b['pass_rate']:.2f}%)  [{b['path']}]")
            typer.echo(f"Candidate: {c['passed']}/{c['total']} ({c['pass_rate']:.2f}%)  [{c['path']}]")
            typer.echo(f"Delta    : {sign}{delta:.2f}%")
            if summary["fixes"]:
                typer.echo(f"Fixed    : {', '.join(summary['fixes'])}")
            if summary["regressions"]:
                typer.echo(f"Regressed: {', '.join(summary['regressions'])}")
        return 1 if summary["regressions"] else 0

    run_guarded(_run)
