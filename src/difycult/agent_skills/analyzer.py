"""Analyze skill eval reports and cluster failures by trigger/execution root cause."""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

from difycult.core.config import require_workflow_dir


def resolve_skill_report_path(target: Optional[str] = None, workflow_dir: Optional[str] = None) -> str:
    """Resolve a `skill_evals` report.json from a file, run dir, or latest run_* folder."""
    if target:
        abs_target = os.path.abspath(target)
        if os.path.isdir(abs_target):
            candidate = os.path.join(abs_target, "report.json")
            if not os.path.isfile(candidate):
                raise FileNotFoundError(f"report.json not found in directory: {abs_target}")
            return candidate
        if not os.path.isfile(abs_target):
            raise FileNotFoundError(f"Skill eval report not found: {abs_target}")
        return abs_target

    wf_dir = require_workflow_dir(workflow_dir)
    output_dir = os.path.join(wf_dir, "skill_evals", "output")
    if not os.path.isdir(output_dir):
        raise FileNotFoundError(f"No skill eval output directory found: {output_dir}")

    run_dirs = [
        os.path.join(output_dir, name)
        for name in sorted(os.listdir(output_dir), reverse=True)
        if name.startswith("run_") and os.path.isfile(os.path.join(output_dir, name, "report.json"))
    ]
    if not run_dirs:
        raise FileNotFoundError(
            f"No skill eval reports found under {output_dir}. Run 'difycult skill eval run' first."
        )
    return os.path.join(run_dirs[0], "report.json")


def _classify_skill_case(rec: Dict[str, Any]) -> Dict[str, Any]:
    task_error = rec.get("task_error")
    eval_failures = rec.get("evaluator_failures") or []
    assertions = rec.get("assertions") or {}
    metadata = rec.get("metadata") or {}
    case_cat = str(metadata.get("category") or "").strip().lower()

    failed_assertions = [
        (name, info)
        for name, info in assertions.items()
        if isinstance(info, dict) and not info.get("value")
    ]

    if task_error:
        category = "model_api_error"
        ev_name = "model_call"
        reason = str(task_error)
        action = "Check model provider extras (difycult[openai|google|anthropic]), API keys in .env, or --model override."
    elif eval_failures:
        ef = eval_failures[0]
        category = "model_api_error"
        ev_name = str(ef.get("name") or "evaluator")
        reason = f"{ef.get('error_type', 'Error')}: {ef.get('error_message', '')}"
        action = "Configure --judge-model / DIFYCULT_JUDGE_MODEL and API keys in .env."
    elif failed_assertions:
        skill_fail = next(
            ((n, info) for n, info in failed_assertions if "SkillActivated" in n),
            None,
        )
        mock_fail = next(
            ((n, info) for n, info in failed_assertions if "ToolMocksCovered" in n),
            None,
        )
        tool_fail = next(
            ((n, info) for n, info in failed_assertions if "ToolCalls" in n),
            None,
        )
        if skill_fail is not None:
            ev_name, info = skill_fail
            reason = str(info.get("reason") or "Skill activation mismatch")
            if "expected skill file(s) not read" in reason and "not activated" not in reason and "forbidden" not in reason:
                category = "skill_reference_unread"
                action = (
                    "Make the reference file callout explicit in SKILL.md (e.g. 'Read references/<file> before answering')."
                )
            elif "forbidden skill(s) activated" in reason and (
                case_cat == "disambiguation" or "not activated" in reason
            ):
                category = "skill_wrong_routing"
                action = (
                    "Sharpen contrasting trigger boundaries in SKILL.md `description` between this skill and its sibling(s)."
                )
            elif "forbidden skill(s) activated" in reason:
                category = "skill_over_triggered"
                action = (
                    "Narrow the `description` in SKILL.md and add explicit negative/non-trigger boundaries."
                )
            else:
                category = "skill_under_triggered"
                action = (
                    "Rewrite SKILL.md `description` to state concrete user intents, keywords, and 'Use when...' triggers."
                )
        elif mock_fail is not None:
            category = "tool_mock_missing"
            ev_name, info = mock_fail
            reason = str(info.get("reason") or "Unmocked tool call")
            action = "Add matching entries in llm_evals/tools_<agent>.yaml or case _tool_mocks."
        elif tool_fail is not None:
            category = "tool_call_mismatch"
            ev_name, info = tool_fail
            reason = str(info.get("reason") or "Tool call mismatch")
            action = "Clarify tool names, arguments, and stop conditions inside SKILL.md."
        else:
            ev_name, info = failed_assertions[0]
            category = "skill_procedure_failed"
            reason = str(info.get("reason") or f"Evaluator '{ev_name}' failed")
            action = (
                "Refine the step-by-step instructions, constraints, or examples in SKILL.md (and referenced files)."
            )
    else:
        category = "skill_procedure_failed"
        ev_name = "unknown"
        reason = "Case marked failed"
        action = "Inspect case output and evaluator assertions in report.json."

    return {
        "skill_name": rec.get("skill_name"),
        "case_name": rec.get("case_name"),
        "category": category,
        "evaluator_name": ev_name,
        "reason": reason,
        "recommended_action": action,
        "handoff_skill": "difycult-skill",
    }


def analyze_skill_run(target: Optional[str] = None, workflow_dir: Optional[str] = None) -> Dict[str, Any]:
    """Analyze a `skill_evals` report.json and cluster failures by root cause."""
    report_path = resolve_skill_report_path(target=target, workflow_dir=workflow_dir)
    run_dir = os.path.dirname(report_path)

    with open(report_path, encoding="utf-8") as f:
        report = json.load(f)
    if not isinstance(report, dict) or not isinstance(report.get("results"), list):
        raise ValueError(f"Invalid skill eval report format: {report_path}")

    results = [r for r in report["results"] if isinstance(r, dict)]
    total = len(results)
    passed = sum(1 for r in results if r.get("passed"))
    failed = total - passed
    pass_rate = round((passed / total) * 100.0, 2) if total > 0 else 0.0

    failing_cases: List[Dict[str, Any]] = []
    cluster_map: Dict[tuple[str, str, str], Dict[str, Any]] = {}

    for rec in results:
        if rec.get("passed"):
            continue
        classified = _classify_skill_case(rec)
        failing_cases.append(classified)
        ckey = (
            classified["category"],
            str(classified.get("skill_name") or "skill"),
            classified["evaluator_name"],
        )
        if ckey not in cluster_map:
            cluster_map[ckey] = {
                "category": classified["category"],
                "skill_name": classified.get("skill_name"),
                "evaluator_name": classified["evaluator_name"],
                "count": 0,
                "cases": [],
                "sample_reason": classified["reason"],
                "recommended_action": classified["recommended_action"],
                "handoff_skill": classified["handoff_skill"],
            }
        cluster_map[ckey]["count"] += 1
        cluster_map[ckey]["cases"].append(str(classified.get("case_name")))

    clusters = sorted(
        cluster_map.values(),
        key=lambda c: (-c["count"], c["category"], str(c.get("skill_name") or "")),
    )

    return {
        "report_path": report_path,
        "run_dir": run_dir,
        "executed_at": report.get("executed_at"),
        "passed": passed,
        "failed": failed,
        "total": total,
        "pass_rate": pass_rate,
        "trigger_metrics": report.get("trigger_metrics") or {},
        "clusters": clusters,
        "failing_cases": failing_cases,
    }
