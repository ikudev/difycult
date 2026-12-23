"""Analyze E2E run reports and per-case node execution traces to triage failures."""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

from difycult.core.config import MODEL_CONFIG_APP_MODES, require_workflow_dir


def resolve_report_path(target: Optional[str] = None, workflow_dir: Optional[str] = None) -> str:
    """Resolve a report.json path from a file, run directory, or latest e2e/output/run_*."""
    if target:
        abs_target = os.path.abspath(target)
        if os.path.isdir(abs_target):
            candidate = os.path.join(abs_target, "report.json")
            if not os.path.isfile(candidate):
                raise FileNotFoundError(f"report.json not found in directory: {abs_target}")
            return candidate
        if not os.path.isfile(abs_target):
            raise FileNotFoundError(f"Evaluation report not found: {abs_target}")
        return abs_target

    wf_dir = require_workflow_dir(workflow_dir)
    output_dir = os.path.join(wf_dir, "e2e", "output")
    if not os.path.isdir(output_dir):
        raise FileNotFoundError(f"No E2E output directory found: {output_dir}")

    run_dirs = [
        os.path.join(output_dir, name)
        for name in sorted(os.listdir(output_dir), reverse=True)
        if name.startswith("run_") and os.path.isfile(os.path.join(output_dir, name, "report.json"))
    ]
    if not run_dirs:
        raise FileNotFoundError(
            f"No E2E run reports found under {output_dir}. Run 'difycult e2e run' first."
        )
    return os.path.join(run_dirs[0], "report.json")


def _recommended_action(
    category: str,
    key: str,
    node_type: Optional[str] = None,
    app_mode: Optional[str] = None,
) -> tuple[str, str]:
    if category == "stale_published_app":
        return (
            "Published Dify app is stale (missing expected node). Build/upload via 'difycult deploy' or ask the user to Import DSL & Publish in Dify Studio.",
            "difycult-deploy",
        )
    if category == "mock_reply_error":
        return (
            f"Add or correct the reply for '{key}' under \"mocks\" in e2e/testcases.json, then rerun with --local.",
            "difycult-eval-workflow",
        )
    if category == "node_error":
        if node_type == "llm":
            return (
                f"Inspect LLM node '{key}' inputs/error in the trace, refine prompts/<slug>.prompt (difycult-prompt), and evaluate in isolation via 'difycult eval run' (difycult-eval-llm).",
                "difycult-eval-llm",
            )
        return (
            f"Inspect node '{key}' inputs/error in the trace, add a unit regression test (difycult-test), and fix the node or template (difycult-develop).",
            "difycult-test",
        )
    if category == "tool_assertion_mismatch":
        return (
            f"Agent tool assertion failed for '{key}'. Inspect agent_thoughts in case logs, refine prompts/pre_prompt.prompt or model_config.agent_mode.tools, and evaluate via 'difycult eval run'.",
            "difycult-eval-llm",
        )
    if category == "branch_mismatch":
        return (
            f"Unexpected branch executed ('{key}'). Check if-else / question-classifier conditions and edge handles in template.yml.",
            "difycult-develop",
        )
    if category == "output_assertion_mismatch":
        if app_mode in MODEL_CONFIG_APP_MODES:
            return (
                f"Output mismatch on '{key}'. Refine prompts/pre_prompt.prompt and evaluate via 'difycult eval run' (difycult-eval-llm).",
                "difycult-eval-llm",
            )
        return (
            f"Check End/Answer output mapping or upstream Code/LLM logic affecting '{key}', or check for LLM nondeterminism across reruns.",
            "difycult-develop",
        )
    return (
        "Check .env API credentials, Dify base URL, Start/user_input_form schema, or runner exception details.",
        "difycult-eval-workflow",
    )


def _classify_case(
    case_record: Dict[str, Any],
    detail: Optional[Dict[str, Any]],
    *,
    app_mode: Optional[str] = None,
    local: bool = False,
) -> Dict[str, Any]:
    failures = [str(f) for f in (case_record.get("failures") or [])]
    node_execs = (detail or {}).get("node_executions") or []

    first_failing_node: Optional[Dict[str, Any]] = None
    for n in node_execs:
        if not isinstance(n, dict):
            continue
        if n.get("status") != "succeeded" or n.get("error"):
            first_failing_node = {
                "title": n.get("title"),
                "node_id": n.get("node_id"),
                "node_type": n.get("node_type"),
                "status": n.get("status"),
                "error": n.get("error"),
                "inputs": n.get("inputs"),
                "outputs": n.get("outputs"),
            }
            break

    stale_hit = next((f for f in failures if "did not run" in f), None)
    tool_hit = next(
        (f for f in failures if "was not called" in f or "was called but should not have" in f),
        None,
    )
    branch_hit = next((f for f in failures if "ran but should not have" in f), None)
    output_hit = next(
        (
            f
            for f in failures
            if f.startswith("outputs.")
            or f.startswith("answer:")
            or "] answer:" in f
            or "] outputs." in f
        ),
        None,
    )

    mock_hit = next((f for f in failures if "mock reply" in f or "mocks:" in f), None) if local else None

    if mock_hit:
        category = "mock_reply_error"
        key = mock_hit.split("'")[1] if "'" in mock_hit else "mocks"
    elif stale_hit and not local:
        category = "stale_published_app"
        key = stale_hit.split("'")[1] if "'" in stale_hit else "unknown_node"
    elif first_failing_node is not None:
        category = "node_error"
        key = str(first_failing_node.get("title") or first_failing_node.get("node_id") or "unknown_node")
    elif tool_hit:
        category = "tool_assertion_mismatch"
        key = tool_hit.split("'")[1] if "'" in tool_hit else "unknown_tool"
    elif branch_hit or stale_hit:
        category = "branch_mismatch"
        key = (branch_hit or stale_hit).split("'")[1] if "'" in (branch_hit or stale_hit) else "unexpected_branch"
    elif output_hit:
        category = "output_assertion_mismatch"
        key = output_hit.split(":", 1)[0]
    else:
        category = "runner_or_api_error"
        key = (failures[0].split(":", 1)[0] if failures else "unknown_error")[:60]

    node_type = str(first_failing_node.get("node_type") or "").lower() if first_failing_node else None
    action, skill = _recommended_action(category, key, node_type=node_type, app_mode=app_mode)
    return {
        "case_id": case_record.get("case_id"),
        "description": case_record.get("description", ""),
        "category": category,
        "cluster_key": key,
        "failures": failures,
        "workflow_run_id": case_record.get("workflow_run_id"),
        "status": case_record.get("status"),
        "error": case_record.get("error"),
        "first_failing_node": first_failing_node,
        "recommended_action": action,
        "handoff_skill": skill,
    }


def analyze_run(target: Optional[str] = None, workflow_dir: Optional[str] = None) -> Dict[str, Any]:
    """Analyze a Dify E2E run report and cluster failing cases by root cause."""
    report_path = resolve_report_path(target=target, workflow_dir=workflow_dir)
    run_dir = os.path.dirname(report_path)

    with open(report_path, encoding="utf-8") as f:
        report = json.load(f)
    if not isinstance(report, dict) or not isinstance(report.get("results"), list):
        raise ValueError(f"Invalid report.json format: {report_path}")

    results = [r for r in report["results"] if isinstance(r, dict)]
    total = len(results)
    passed = sum(1 for r in results if r.get("passed"))
    failed = total - passed
    pass_rate = round((passed / total) * 100.0, 2) if total > 0 else 0.0

    failing_cases: List[Dict[str, Any]] = []
    cluster_map: Dict[tuple[str, str], Dict[str, Any]] = {}

    for rec in results:
        if rec.get("passed"):
            continue
        cid = str(rec.get("case_id") or "")
        detail: Optional[Dict[str, Any]] = None
        detail_path = os.path.join(run_dir, f"{cid}.json")
        if cid and os.path.isfile(detail_path):
            try:
                with open(detail_path, encoding="utf-8") as df:
                    detail = json.load(df)
            except Exception:
                detail = None

        classified = _classify_case(
            rec, detail, app_mode=report.get("app_mode"), local=report.get("runner") == "local"
        )
        failing_cases.append(classified)

        ckey = (classified["category"], classified["cluster_key"])
        if ckey not in cluster_map:
            cluster_map[ckey] = {
                "category": classified["category"],
                "key": classified["cluster_key"],
                "count": 0,
                "case_ids": [],
                "sample_failure": classified["failures"][0] if classified["failures"] else "",
                "recommended_action": classified["recommended_action"],
                "handoff_skill": classified["handoff_skill"],
            }
        cluster_map[ckey]["count"] += 1
        cluster_map[ckey]["case_ids"].append(cid)

    clusters = sorted(cluster_map.values(), key=lambda c: (-c["count"], c["category"], c["key"]))

    return {
        "report_path": report_path,
        "run_dir": run_dir,
        "workflow": report.get("workflow"),
        "executed_at": report.get("executed_at"),
        "passed": passed,
        "failed": failed,
        "total": total,
        "pass_rate": pass_rate,
        "clusters": clusters,
        "failing_cases": failing_cases,
    }
