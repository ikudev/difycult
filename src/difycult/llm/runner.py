"""Run and compare pydantic-evals evaluations for Dify LLM nodes."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from pydantic_evals import Dataset
from pydantic_evals.evaluators import EvaluationReason, Evaluator, EvaluatorContext, LLMJudge

from difycult.core.config import load_workflow_env, require_workflow_dir
from difycult.llm.prompts import inspect_llm_nodes, match_llm_nodes, render_llm_messages

_DIFY_PROVIDER_PREFIX = {
    "openai": "openai",
    "langgenius/openai/openai": "openai",
    "google": "google-gla",
    "gemini": "google-gla",
    "langgenius/gemini/google": "google-gla",
    "anthropic": "anthropic",
    "langgenius/anthropic/anthropic": "anthropic",
    "groq": "groq",
    "mistral": "mistral",
    "cohere": "cohere",
}


def resolve_pydantic_model(dify_model_cfg: Dict[str, Any], override: Optional[str] = None) -> str:
    """Resolve a pydantic-ai model identifier from CLI override, env, or Dify DSL config."""
    if override and override.strip():
        return override.strip()
    env_model = os.environ.get("DIFYCULT_LLM_MODEL", "").strip()
    if env_model:
        return env_model

    provider = str(dify_model_cfg.get("provider") or "").strip().lower()
    name = str(dify_model_cfg.get("name") or "").strip()
    if not name:
        raise ValueError(
            "LLM node has no model.name in template.yml; pass --model (e.g. openai:gpt-4o-mini) or set DIFYCULT_LLM_MODEL."
        )
    if ":" in name:
        return name
    prefix = _DIFY_PROVIDER_PREFIX.get(provider)
    if prefix is None:
        for key, mapped in _DIFY_PROVIDER_PREFIX.items():
            if key in provider:
                prefix = mapped
                break
    if prefix:
        return f"{prefix}:{name}"
    raise ValueError(
        f"Cannot map Dify model provider '{provider}' ({name}) automatically; "
        "pass --model <provider>:<model> or set DIFYCULT_LLM_MODEL."
    )


def _strip_json_fence(raw: str) -> str:
    s = (raw or "").strip()
    if s.startswith("```"):
        lines = s.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return s


def _matches_json_schema_type(value: Any, schema_type: str) -> bool:
    t = schema_type.lower()
    if t == "string":
        return isinstance(value, str)
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if t == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if t == "boolean":
        return isinstance(value, bool)
    if t == "array":
        return isinstance(value, list)
    if t == "object":
        return isinstance(value, dict)
    if t == "null":
        return value is None
    return True


@dataclass
class ValidJsonSchemaEvaluator(Evaluator[dict[str, Any], str, dict[str, Any]]):
    """Verify LLM output parses as JSON and matches a node's structured_output schema."""

    schema: Dict[str, Any]

    def evaluate(
        self, ctx: EvaluatorContext[dict[str, Any], str, dict[str, Any]]
    ) -> EvaluationReason:
        raw = str(ctx.output or "")
        try:
            parsed = json.loads(_strip_json_fence(raw))
        except (json.JSONDecodeError, TypeError) as exc:
            return EvaluationReason(value=False, reason=f"Invalid JSON output: {exc}")

        expected_type = self.schema.get("type")
        if isinstance(expected_type, str) and not _matches_json_schema_type(parsed, expected_type):
            return EvaluationReason(
                value=False,
                reason=f"Expected JSON type '{expected_type}', got {type(parsed).__name__}",
            )
        if isinstance(parsed, dict):
            required = self.schema.get("required") or []
            missing = [k for k in required if k not in parsed]
            if missing:
                return EvaluationReason(
                    value=False,
                    reason=f"Missing required JSON fields: {', '.join(missing)}",
                )
            props = self.schema.get("properties") or {}
            for prop_name, prop_schema in props.items():
                if prop_name in parsed and isinstance(prop_schema, dict):
                    ptype = prop_schema.get("type")
                    if isinstance(ptype, str) and not _matches_json_schema_type(parsed[prop_name], ptype):
                        return EvaluationReason(
                            value=False,
                            reason=f"Field '{prop_name}' expected '{ptype}', got {type(parsed[prop_name]).__name__}",
                        )
        return EvaluationReason(value=True, reason="Valid JSON matching structured_output schema")


def _execute_llm_node_call(
    node_info: Dict[str, Any],
    inputs: Dict[str, Any],
    *,
    model_spec: str,
) -> str:
    """Render Dify prompt messages and execute a single LLM call via pydantic-ai."""
    from pydantic_ai import Agent

    messages = render_llm_messages(node_info, inputs)
    system_parts = [m["text"] for m in messages if m["role"] == "system" and m["text"]]
    non_system = [m["text"] for m in messages if m["role"] != "system" and m["text"]]
    user_prompt = "\n\n".join(non_system) if non_system else ""

    params = (node_info.get("model") or {}).get("completion_params") or {}
    model_settings: Dict[str, Any] = {}
    for src_key, dst_key in (("temperature", "temperature"), ("max_tokens", "max_tokens"), ("top_p", "top_p")):
        if src_key in params and params[src_key] is not None:
            model_settings[dst_key] = params[src_key]

    try:
        agent = Agent(
            model=model_spec,
            instructions="\n\n".join(system_parts) if system_parts else None,
            model_settings=model_settings or None,
        )
        result = agent.run_sync(user_prompt)
    except ImportError as exc:
        raise RuntimeError(
            f"Missing LLM provider SDK for '{model_spec}'. Install e.g. 'difycult[openai]', "
            f"'difycult[google]', or 'difycult[all-llm]'. ({exc})"
        ) from exc
    return str(result.output)


def _apply_judge_model(evaluators: list[Any], judge_model: Optional[str]) -> list[Any]:
    if not judge_model:
        return evaluators
    updated: list[Any] = []
    for ev in evaluators:
        if isinstance(ev, LLMJudge):
            updated.append(replace(ev, model=judge_model))
        else:
            updated.append(ev)
    return updated


def run_llm_evals(
    workflow_dir: Optional[str] = None,
    *,
    nodes: Optional[List[str]] = None,
    cases: Optional[List[str]] = None,
    model: Optional[str] = None,
    judge_model: Optional[str] = None,
    dry_run: bool = False,
    concurrency: Optional[int] = None,
    task_factory: Optional[Callable[[Dict[str, Any]], Callable[[Dict[str, Any]], str]]] = None,
) -> tuple[int, Dict[str, Any]]:
    """Run pydantic-evals datasets for one or more Dify LLM nodes."""
    wf_dir = require_workflow_dir(workflow_dir)
    load_workflow_env(wf_dir)

    all_llm = inspect_llm_nodes(wf_dir)
    if not all_llm:
        raise ValueError(f"No LLM nodes found in {wf_dir}")
    selected = match_llm_nodes(all_llm, nodes) if nodes else all_llm

    resolved_judge = judge_model or os.environ.get("DIFYCULT_JUDGE_MODEL", "").strip() or None
    case_filter = set(cases) if cases else None

    all_case_records: List[Dict[str, Any]] = []
    node_summaries: List[Dict[str, Any]] = []

    for node_info in selected:
        eval_path = node_info["eval_path"]
        if not os.path.isfile(eval_path):
            raise FileNotFoundError(
                f"LLM eval dataset not found for '{node_info['title']}': {node_info['eval_rel_path']}. "
                f"Run 'difycult llm generate --node {node_info['slug']}' first."
            )

        dataset = Dataset[dict[str, Any], str, dict[str, Any]].from_file(eval_path)
        if case_filter is not None:
            dataset.cases = [c for c in dataset.cases if c.name in case_filter]
        if not dataset.cases:
            raise ValueError(f"No matching cases in {node_info['eval_rel_path']}")

        if dry_run:
            for c in dataset.cases:
                rendered = render_llm_messages(node_info, c.inputs)
                all_case_records.append(
                    {
                        "node_slug": node_info["slug"],
                        "node_title": node_info["title"],
                        "case_name": c.name,
                        "passed": True,
                        "dry_run": True,
                        "rendered_messages": len(rendered),
                        "assertions": {},
                        "scores": {},
                        "evaluator_failures": [],
                    }
                )
            node_summaries.append(
                {
                    "node_slug": node_info["slug"],
                    "node_title": node_info["title"],
                    "cases": len(dataset.cases),
                    "passed": len(dataset.cases),
                    "failed": 0,
                }
            )
            print(f"[llm run] Dry run OK: {node_info['slug']} ({len(dataset.cases)} case(s))")
            continue

        if task_factory is not None:
            task_fn = task_factory(node_info)
            model_used = model or "custom-task"
        else:
            model_used = resolve_pydantic_model(node_info["model"], override=model)
            task_fn = lambda inputs, _ni=node_info, _ms=model_used: _execute_llm_node_call(
                _ni, inputs, model_spec=_ms
            )

        dataset.evaluators = _apply_judge_model(list(dataset.evaluators), resolved_judge)
        for c in dataset.cases:
            c.evaluators = _apply_judge_model(list(c.evaluators), resolved_judge)

        if node_info.get("structured_output_enabled") and isinstance(node_info.get("structured_output_schema"), dict):
            dataset.evaluators.append(ValidJsonSchemaEvaluator(schema=node_info["structured_output_schema"]))

        report = dataset.evaluate_sync(task_fn, max_concurrency=concurrency, progress=False)

        node_passed = 0
        node_failed = 0

        for cr in report.cases:
            assertions_json = {
                k: {"value": bool(v.value), "reason": v.reason}
                for k, v in cr.assertions.items()
            }
            scores_json = {
                k: {"value": v.value, "reason": v.reason}
                for k, v in cr.scores.items()
            }
            eval_failures = [
                {
                    "name": ef.name,
                    "error_type": ef.error_type,
                    "error_message": ef.error_message,
                }
                for ef in cr.evaluator_failures
            ]
            passed = (
                not eval_failures
                and all(bool(a["value"]) for a in assertions_json.values())
            )
            if passed:
                node_passed += 1
            else:
                node_failed += 1

            all_case_records.append(
                {
                    "node_slug": node_info["slug"],
                    "node_title": node_info["title"],
                    "case_name": cr.name,
                    "inputs": cr.inputs,
                    "output": cr.output,
                    "passed": passed,
                    "task_duration": cr.task_duration,
                    "assertions": assertions_json,
                    "scores": scores_json,
                    "evaluator_failures": eval_failures,
                    "task_error": None,
                }
            )

        for fail in report.failures:
            node_failed += 1
            all_case_records.append(
                {
                    "node_slug": node_info["slug"],
                    "node_title": node_info["title"],
                    "case_name": fail.name,
                    "inputs": fail.inputs,
                    "output": None,
                    "passed": False,
                    "task_duration": None,
                    "assertions": {},
                    "scores": {},
                    "evaluator_failures": [],
                    "task_error": fail.error_message,
                }
            )

        node_summaries.append(
            {
                "node_slug": node_info["slug"],
                "node_title": node_info["title"],
                "model": model_used,
                "cases": node_passed + node_failed,
                "passed": node_passed,
                "failed": node_failed,
            }
        )
        print(f"[llm run] {node_info['slug']}: {node_passed}/{node_passed + node_failed} passed")

    total = len(all_case_records)
    passed_total = sum(1 for r in all_case_records if r["passed"])
    failed_total = total - passed_total

    report_payload: Dict[str, Any] = {
        "workflow_dir": wf_dir,
        "executed_at": datetime.now().isoformat(timespec="seconds"),
        "dry_run": dry_run,
        "passed": passed_total,
        "failed": failed_total,
        "total": total,
        "nodes": node_summaries,
        "results": all_case_records,
    }

    if not dry_run:
        run_dir = os.path.join(
            wf_dir, "llm_evals", "output", f"run_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        )
        os.makedirs(run_dir, exist_ok=True)
        report_path = os.path.join(run_dir, "report.json")
        with open(report_path, "w", encoding="utf-8") as f:
            json.dump(report_payload, f, ensure_ascii=False, indent=2, default=str)
        report_payload["report_path"] = report_path
        report_payload["run_dir"] = run_dir
        print(f"\n{passed_total}/{total} passed  ->  {run_dir}")

    return (0 if failed_total == 0 else 1), report_payload


def _load_llm_report(path: str) -> Dict[str, Any]:
    abs_path = os.path.abspath(path)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"LLM eval report not found: {abs_path}")
    with open(abs_path, encoding="utf-8") as f:
        doc = json.load(f)
    if not isinstance(doc, dict) or not isinstance(doc.get("results"), list):
        raise ValueError(f"Invalid LLM eval report JSON: {abs_path}")
    return doc


def compare_llm_reports(baseline_path: str, candidate_path: str) -> Dict[str, Any]:
    """Compare two llm_evals report.json files for regressions, fixes, and pass-rate delta."""
    base_doc = _load_llm_report(baseline_path)
    cand_doc = _load_llm_report(candidate_path)

    def _key(rec: Dict[str, Any]) -> str:
        return f"{rec.get('node_slug', 'llm')}:{rec.get('case_name', '')}"

    base_map = {_key(r): r for r in base_doc["results"] if isinstance(r, dict)}
    cand_map = {_key(r): r for r in cand_doc["results"] if isinstance(r, dict)}

    b_passed = sum(1 for r in base_map.values() if r.get("passed"))
    b_total = len(base_map)
    c_passed = sum(1 for r in cand_map.values() if r.get("passed"))
    c_total = len(cand_map)

    b_rate = round((b_passed / b_total) * 100.0, 2) if b_total else 0.0
    c_rate = round((c_passed / c_total) * 100.0, 2) if c_total else 0.0

    regressions: List[str] = []
    fixes: List[str] = []
    added: List[str] = []
    removed: List[str] = []

    for key in sorted(set(base_map) | set(cand_map)):
        b = base_map.get(key)
        c = cand_map.get(key)
        if b is None:
            added.append(key)
            continue
        if c is None:
            removed.append(key)
            continue
        b_ok = bool(b.get("passed"))
        c_ok = bool(c.get("passed"))
        if b_ok and not c_ok:
            regressions.append(key)
        elif not b_ok and c_ok:
            fixes.append(key)

    return {
        "baseline": {
            "path": os.path.abspath(baseline_path),
            "passed": b_passed,
            "total": b_total,
            "pass_rate": b_rate,
        },
        "candidate": {
            "path": os.path.abspath(candidate_path),
            "passed": c_passed,
            "total": c_total,
            "pass_rate": c_rate,
        },
        "pass_rate_delta": round(c_rate - b_rate, 2),
        "regressions": regressions,
        "fixes": fixes,
        "added": added,
        "removed": removed,
    }
