"""Analyze LLM node evaluation reports and cluster failures for prompt fixing."""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

from difycult.core.config import require_workflow_dir


def resolve_llm_report_path(target: Optional[str] = None, workflow_dir: Optional[str] = None) -> str:
    """Resolve an llm_evals report.json from a file, run dir, or latest run_* folder."""
    if target:
        abs_target = os.path.abspath(target)
        if os.path.isdir(abs_target):
            candidate = os.path.join(abs_target, "report.json")
            if not os.path.isfile(candidate):
                raise FileNotFoundError(f"report.json not found in directory: {abs_target}")
            return candidate
        if not os.path.isfile(abs_target):
            raise FileNotFoundError(f"LLM eval report not found: {abs_target}")
        return abs_target

    wf_dir = require_workflow_dir(workflow_dir)
    output_dir = os.path.join(wf_dir, "llm_evals", "output")
    if not os.path.isdir(output_dir):
        raise FileNotFoundError(f"No LLM eval output directory found: {output_dir}")

    run_dirs = [
        os.path.join(output_dir, name)
        for name in sorted(os.listdir(output_dir), reverse=True)
        if name.startswith("run_") and os.path.isfile(os.path.join(output_dir, name, "report.json"))
    ]
    if not run_dirs:
        raise FileNotFoundError(
            f"No LLM eval reports found under {output_dir}. Run 'difycult eval run' first."
        )
    return os.path.join(run_dirs[0], "report.json")


def _classify_llm_case(rec: Dict[str, Any]) -> Dict[str, Any]:
    task_error = rec.get("task_error")
    eval_failures = rec.get("evaluator_failures") or []
    assertions = rec.get("assertions") or {}

    failed_assertions = [
        (name, info)
        for name, info in assertions.items()
        if isinstance(info, dict) and not info.get("value")
    ]

    if task_error:
        msg = str(task_error)
        if "request_limit" in msg or "UsageLimitExceeded" in msg:
            category = "agent_iteration_limit"
            ev_name = "model_call"
            action = (
                "The Agent node hit agent_parameters.maximum_iterations: tighten the tool-use guidance in "
                "prompts/<slug>.prompt, check that tool mocks return usable results, or raise the limit."
            )
        elif "Missing input" in msg or "Missing prompt file" in msg or "Invalid Dotprompt" in msg:
            category = "prompt_render_error"
            ev_name = "prompt_render"
            action = (
                "Check prompts/<slug>.prompt frontmatter (dify.inputs, input.schema, Handlebars blocks) "
                "and case inputs in llm_evals/eval_<slug>.yaml."
            )
        else:
            category = "model_api_error"
            ev_name = "model_call"
            action = "Check model provider extras (difycult[openai|google|anthropic]), API keys in .env, or --model override."
        reason = msg
    elif eval_failures:
        ef = eval_failures[0]
        category = "model_api_error"
        ev_name = str(ef.get("name") or "evaluator")
        reason = f"{ef.get('error_type', 'Error')}: {ef.get('error_message', '')}"
        action = "Configure --judge-model / DIFYCULT_JUDGE_MODEL and provider API key in .env, or install provider extras."
    elif failed_assertions:
        schema_fail = next(
            ((n, info) for n, info in failed_assertions if "ValidJsonSchema" in n),
            None,
        )
        judge_fail = next(
            ((n, info) for n, info in failed_assertions if "LLMJudge" in n or "Judge" in n),
            None,
        )
        mock_fail = next(((n, info) for n, info in failed_assertions if "ToolMocksCovered" in n), None)
        tool_fail = next(((n, info) for n, info in failed_assertions if "ToolCalls" in n), None)
        if mock_fail is not None:
            category = "tool_mock_missing"
            ev_name, info = mock_fail
            reason = str(info.get("reason") or "Unmocked tool call")
            action = (
                "Add a matching entry under mocks.<tool> in llm_evals/tools_<slug>.yaml (or the case's "
                "_tool_mocks), or tighten the instruction if the call itself is wrong."
            )
        elif tool_fail is not None:
            category = "tool_call_mismatch"
            ev_name, info = tool_fail
            reason = str(info.get("reason") or "Tool-call sequence mismatch")
            action = (
                "Refine tool-use guidance (when/which tools, arguments, stop conditions) in the Agent "
                "instruction in prompts/<slug>.prompt, or correct the ToolCalls expectation."
            )
        elif schema_fail is not None:
            category = "schema_validation_error"
            ev_name, info = schema_fail
            reason = str(info.get("reason") or "JSON schema validation failed")
            action = (
                "Update prompts/<slug>.prompt ({{role \"system\"}}/output.schema) to enforce exact "
                "JSON structure and required keys without markdown fences."
            )
        elif judge_fail is not None:
            category = "llm_judge_failed"
            ev_name, info = judge_fail
            reason = str(info.get("reason") or "LLMJudge rubric failed")
            action = (
                "Refine instructions, constraints, config, or few-shot examples in prompts/<slug>.prompt "
                "to address the judge rationale."
            )
        else:
            ev_name, info = failed_assertions[0]
            category = "deterministic_assertion_failed"
            reason = str(info.get("reason") or f"Evaluator '{ev_name}' returned False")
            action = "Inspect prompt output vs deterministic evaluator expectation and tighten prompt instructions."
    else:
        category = "deterministic_assertion_failed"
        ev_name = "unknown"
        reason = "Case marked failed"
        action = "Inspect case output and evaluator assertions in report.json."

    return {
        "node_slug": rec.get("node_slug"),
        "node_title": rec.get("node_title"),
        "case_name": rec.get("case_name"),
        "category": category,
        "evaluator_name": ev_name,
        "reason": reason,
        "recommended_action": action,
        "handoff_skill": "difycult-eval-llm",
    }


def analyze_llm_run(target: Optional[str] = None, workflow_dir: Optional[str] = None) -> Dict[str, Any]:
    """Analyze an LLM evaluation report.json and cluster failures by root cause."""
    report_path = resolve_llm_report_path(target=target, workflow_dir=workflow_dir)
    run_dir = os.path.dirname(report_path)

    with open(report_path, encoding="utf-8") as f:
        report = json.load(f)
    if not isinstance(report, dict) or not isinstance(report.get("results"), list):
        raise ValueError(f"Invalid LLM eval report format: {report_path}")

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
        classified = _classify_llm_case(rec)
        failing_cases.append(classified)

        ckey = (
            classified["category"],
            str(classified.get("node_slug") or "llm"),
            classified["evaluator_name"],
        )
        if ckey not in cluster_map:
            cluster_map[ckey] = {
                "category": classified["category"],
                "node_slug": classified.get("node_slug"),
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
        key=lambda c: (-c["count"], c["category"], str(c.get("node_slug") or "")),
    )

    return {
        "report_path": report_path,
        "run_dir": run_dir,
        "executed_at": report.get("executed_at"),
        "passed": passed,
        "failed": failed,
        "total": total,
        "pass_rate": pass_rate,
        "clusters": clusters,
        "failing_cases": failing_cases,
    }
