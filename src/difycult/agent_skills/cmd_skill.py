"""Typer commands for `difycult skill` (`status`, `create`, `validate`, `pack`, `eval`)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, List, Optional

import typer

from difycult._cli_helpers import WorkflowDirOpt, resolve_dirs, run_guarded
from difycult.agent_skills.analyzer import analyze_skill_run
from difycult.agent_skills.generator import generate_skill_evals
from difycult.agent_skills.manager import (
    create_agent_skill,
    inspect_agent_skills,
    pack_project_skill,
    validate_project_skills,
)
from difycult.agent_skills.runner import compare_skill_reports, run_skill_evals

skill_app = typer.Typer(
    name="skill",
    help="Author, validate, pack, and evaluate Dify Agent Skills (SKILL.md).",
    no_args_is_help=True,
)
skill_eval_app = typer.Typer(
    name="eval",
    help="Generate, run, analyze, and compare progressive-disclosure evaluations for Agent Skills.",
    no_args_is_help=True,
)
skill_app.add_typer(skill_eval_app, name="eval")


def _status_impl(ctx: typer.Context, as_json: bool, workflow_dir: Optional[Path]) -> None:
    wf_dir, _ = resolve_dirs(ctx, workflow_dir)

    def _run() -> int:
        skills = inspect_agent_skills(workflow_dir=wf_dir)
        payload = {
            "workflow_dir": wf_dir,
            "skill_count": len(skills),
            "skills": [
                {
                    "name": s["name"],
                    "display_name": s["display_name"],
                    "scope": s["scope"],
                    "package_ref": s["package_ref"],
                    "agent_slug": s["agent_slug"],
                    "agent_title": s["agent_title"],
                    "wired": s["wired"],
                    "status": s["status"],
                    "skill_rel_path": s["skill_rel_path"],
                    "files": s["files"],
                    "eval_rel_path": s["eval_rel_path"],
                    "eval_status": s["eval_status"],
                    "eval_case_count": s["eval_case_count"],
                }
                for s in skills
            ],
        }
        if as_json:
            typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0
        if not skills:
            typer.echo("No Dify Agent Skills found.")
            return 0
        typer.echo(f"Agent Skills: {len(skills)} total")
        for s in payload["skills"]:
            ag_note = f"agent={s['agent_slug']}" if s["agent_slug"] else "unwired"
            typer.echo(
                f"  [{s['scope']:12} | {s['status']:10} | eval:{s['eval_status']:7}] "
                f"{s['name']} ({ag_note}, path={s['skill_rel_path'] or '-'})"
            )
        return 0

    run_guarded(_run)


@skill_app.command("status")
def cmd_skill_status(
    ctx: typer.Context,
    as_json: Annotated[bool, typer.Option("--json", help="Output skill status as JSON.")] = False,
    workflow_dir: WorkflowDirOpt = None,
) -> None:
    """List Dify Agent Skills in the workflow directory, their validation status, and eval readiness."""
    _status_impl(ctx, as_json, workflow_dir)


@skill_app.command("list")
def cmd_skill_list(
    ctx: typer.Context,
    as_json: Annotated[bool, typer.Option("--json", help="Output skill list as JSON.")] = False,
    workflow_dir: WorkflowDirOpt = None,
) -> None:
    """Alias for `difycult skill status`."""
    _status_impl(ctx, as_json, workflow_dir)


@skill_app.command("create")
def cmd_skill_create(
    ctx: typer.Context,
    name: Annotated[str, typer.Argument(help="Kebab-case skill name (e.g. refund-requests).")],
    agent: Annotated[
        Optional[str],
        typer.Option("--agent", help="Target agent slug, node ID, or package_ref when multiple agents exist."),
    ] = None,
    description: Annotated[
        Optional[str],
        typer.Option("--description", "-d", help="Trigger description for SKILL.md frontmatter (<=1024 chars)."),
    ] = None,
    display_name: Annotated[
        Optional[str],
        typer.Option("--display-name", help="Human-readable skill title."),
    ] = None,
    scope: Annotated[
        str,
        typer.Option("--scope", help="Skill scope in template.yml: agent_config (default) or workspace."),
    ] = "agent_config",
    with_references: Annotated[
        bool,
        typer.Option("--with-references", help="Create a starter references/guide.md file."),
    ] = False,
    with_scripts: Annotated[
        bool,
        typer.Option("--with-scripts", help="Create a starter scripts/helper.py file."),
    ] = False,
    standalone: Annotated[
        bool,
        typer.Option("--standalone", help="Create under skills/<name> without wiring into template.yml."),
    ] = False,
    workflow_dir: WorkflowDirOpt = None,
) -> None:
    """Scaffold a Dify-compliant Agent Skill (SKILL.md) and wire it into template.yml."""
    wf_dir, _ = resolve_dirs(ctx, workflow_dir)
    run_guarded(
        lambda: (
            create_agent_skill(
                name,
                workflow_dir=wf_dir,
                agent=agent,
                description=description,
                display_name=display_name,
                scope=scope,
                with_references=with_references,
                with_scripts=with_scripts,
                standalone=standalone,
            ),
            0,
        )[1]
    )


@skill_app.command("validate")
def cmd_skill_validate(
    ctx: typer.Context,
    path: Annotated[
        Optional[Path],
        typer.Option("--path", help="Validate a single standalone skill directory instead of scanning the workflow."),
    ] = None,
    strict: Annotated[bool, typer.Option("--strict", help="Treat warnings as errors.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output validation results as JSON.")] = False,
    workflow_dir: WorkflowDirOpt = None,
) -> None:
    """Validate Dify Skill compliance (`SKILL.md`, frontmatter, zip-safety, references, scripts, overlap)."""
    wf_dir, _ = resolve_dirs(ctx, workflow_dir)

    def _run() -> int:
        res = validate_project_skills(
            workflow_dir=wf_dir,
            skill_path=str(path) if path else None,
            strict=strict,
        )
        if as_json:
            typer.echo(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            for w in res["warnings"]:
                typer.echo(f"[WARN] {w}")
            for e in res["errors"]:
                typer.echo(f"[ERROR] {e}")
            typer.echo(
                f"[skill validate] {len(res['skills'])} skill(s) checked: "
                f"{len(res['errors'])} error(s), {len(res['warnings'])} warning(s)"
            )
        return 0 if res["passed"] else 1

    run_guarded(_run)


@skill_app.command("pack")
def cmd_skill_pack(
    ctx: typer.Context,
    skill: Annotated[
        Optional[str],
        typer.Argument(help="Skill name or slug to pack (optional when only one skill exists)."),
    ] = None,
    path: Annotated[
        Optional[Path],
        typer.Option("--path", help="Pack an explicit skill directory directly."),
    ] = None,
    out: Annotated[
        Optional[Path],
        typer.Option("--out", help="Output .zip path (default: dist/<name>.zip)."),
    ] = None,
    workflow_dir: WorkflowDirOpt = None,
) -> None:
    """Pack a skill directory into a Dify-normalized .zip archive."""
    wf_dir, _ = resolve_dirs(ctx, workflow_dir)
    run_guarded(
        lambda: (
            pack_project_skill(
                skill,
                workflow_dir=wf_dir,
                skill_path=str(path) if path else None,
                out_path=str(out) if out else None,
            ),
            0,
        )[1]
    )


@skill_eval_app.command("generate")
def cmd_skill_eval_generate(
    ctx: typer.Context,
    skill: Annotated[
        Optional[List[str]],
        typer.Option("--skill", help="Target skill name or slug (repeatable)."),
    ] = None,
    agent: Annotated[
        Optional[List[str]],
        typer.Option("--agent", help="Filter skills by agent slug, node ID, or package_ref (repeatable)."),
    ] = None,
    force: Annotated[bool, typer.Option("--force", help="Overwrite existing skill_evals/eval_<slug>.yaml files.")] = False,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Preview dataset generation without writing files.")] = False,
    workflow_dir: WorkflowDirOpt = None,
) -> None:
    """Generate starter pydantic-evals datasets (trigger + execution + disambiguation) for Agent Skills."""
    wf_dir, _ = resolve_dirs(ctx, workflow_dir)
    run_guarded(
        lambda: (
            generate_skill_evals(
                workflow_dir=wf_dir,
                skills=list(skill) if skill else None,
                agents=list(agent) if agent else None,
                force=force,
                dry_run=dry_run,
            ),
            0,
        )[1]
    )


@skill_eval_app.command("run")
def cmd_skill_eval_run(
    ctx: typer.Context,
    skill: Annotated[
        Optional[List[str]],
        typer.Option("--skill", help="Target skill name or slug (repeatable)."),
    ] = None,
    agent: Annotated[
        Optional[List[str]],
        typer.Option("--agent", help="Filter skills by agent slug, node ID, or package_ref (repeatable)."),
    ] = None,
    case: Annotated[
        Optional[List[str]],
        typer.Option("--case", help="Run only specific case name(s) (repeatable)."),
    ] = None,
    model: Annotated[
        Optional[str],
        typer.Option("--model", help="Model override (e.g. openai:gpt-4o-mini)."),
    ] = None,
    judge_model: Annotated[
        Optional[str],
        typer.Option("--judge-model", help="Model override for LLMJudge evaluators."),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Validate skill datasets and progressive-disclosure catalog offline."),
    ] = False,
    without_skill: Annotated[
        bool,
        typer.Option("--without-skill", help="Hide the target skill from the catalog to measure baseline (A/B)."),
    ] = False,
    concurrency: Annotated[
        Optional[int],
        typer.Option("--concurrency", help="Max concurrent case evaluations."),
    ] = None,
    workflow_dir: WorkflowDirOpt = None,
) -> None:
    """Run progressive-disclosure behavioral evaluations for Agent Skills."""
    wf_dir, _ = resolve_dirs(ctx, workflow_dir)
    run_guarded(
        lambda: run_skill_evals(
            workflow_dir=wf_dir,
            skills=list(skill) if skill else None,
            agents=list(agent) if agent else None,
            cases=list(case) if case else None,
            model=model,
            judge_model=judge_model,
            dry_run=dry_run,
            without_skill=without_skill,
            concurrency=concurrency,
        )[0]
    )


@skill_eval_app.command("analyze")
def cmd_skill_eval_analyze(
    ctx: typer.Context,
    target: Annotated[
        Optional[Path],
        typer.Argument(help="Path to report.json or run_<timestamp>/ dir (default: latest under skill_evals/output/)."),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Output analysis as JSON.")] = False,
    workflow_dir: WorkflowDirOpt = None,
) -> None:
    """Analyze a skill eval run report and cluster failures (under/over-trigger, routing, unread refs)."""
    wf_dir, _ = resolve_dirs(ctx, workflow_dir)

    def _run() -> int:
        summary = analyze_skill_run(target=str(target) if target else None, workflow_dir=wf_dir)
        if as_json:
            typer.echo(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            tm = summary.get("trigger_metrics") or {}
            typer.echo(
                f"Run      : {summary['passed']}/{summary['total']} passed ({summary['pass_rate']:.2f}%)  "
                f"[P={tm.get('precision', 1.0):.2f} R={tm.get('recall', 1.0):.2f}]  [{summary['run_dir']}]"
            )
            if not summary["clusters"]:
                typer.echo("Failures : none")
            else:
                typer.echo(f"\nFailure clusters ({len(summary['clusters'])}):")
                for cl in summary["clusters"]:
                    typer.echo(
                        f"  - [{cl['category']}] {cl['skill_name']} / {cl['evaluator_name']} "
                        f"({cl['count']} case(s): {', '.join(cl['cases'])})"
                    )
                    typer.echo(f"      Reason : {cl['sample_reason']}")
                    typer.echo(f"      Action : {cl['recommended_action']} (skill: {cl['handoff_skill']})")
        return 1 if summary["failed"] > 0 else 0

    run_guarded(_run)


@skill_eval_app.command("compare")
def cmd_skill_eval_compare(
    baseline: Annotated[Path, typer.Argument(help="Baseline skill_evals report.json path.")],
    candidate: Annotated[Path, typer.Argument(help="Candidate skill_evals report.json path.")],
    as_json: Annotated[bool, typer.Option("--json", help="Output comparison as JSON.")] = False,
) -> None:
    """Compare two skill eval report.json files (e.g. --without-skill baseline vs with-skill)."""

    def _run() -> int:
        summary = compare_skill_reports(str(baseline), str(candidate))
        if as_json:
            typer.echo(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            b = summary["baseline"]
            c = summary["candidate"]
            delta = summary["pass_rate_delta"]
            sign = "+" if delta > 0 else ""
            typer.echo(f"Baseline : {b['passed']}/{b['total']} ({b['pass_rate']:.2f}%)  [{b['path']}]")
            typer.echo(f"Candidate: {c['passed']}/{c['total']} ({c['pass_rate']:.2f}%)  [{c['path']}]")
            typer.echo(
                f"Delta    : {sign}{delta:.2f}% "
                f"(P={summary['precision_delta']:+.2f}, R={summary['recall_delta']:+.2f})"
            )
            if summary["fixes"]:
                typer.echo(f"Fixed    : {', '.join(summary['fixes'])}")
            if summary["regressions"]:
                typer.echo(f"Regressed: {', '.join(summary['regressions'])}")
        return 1 if summary["regressions"] else 0

    run_guarded(_run)
