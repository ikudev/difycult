"""Run and compare pydantic-evals behavioral evaluations for Dify Agent Skills."""
from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from pydantic_evals import Dataset

from difycult.agent_skills.manager import inspect_agent_skills, match_agent_skills
from difycult.agent_skills.runtime import (
    SKILL_EVALUATOR_TYPES,
    collect_skill_records_for_eval,
    execute_skill_eval_call,
)
from difycult.core.config import load_workflow_env, require_workflow_dir
from difycult.llm.agent_eval import load_tools_fixture, tools_fixture_rel_path
from difycult.llm.prompts import inspect_llm_nodes
from difycult.llm.runner import _apply_judge_model, resolve_pydantic_model


def _compute_trigger_metrics(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    tp = 0
    fp = 0
    fn = 0
    tn = 0
    for rec in records:
        if rec.get("dry_run"):
            continue
        cat = str((rec.get("metadata") or {}).get("category") or "").strip().lower()
        target_skill = str(rec.get("skill_name") or "")
        activated = set(str(x) for x in (rec.get("activated_skills") or []))
        if not target_skill:
            continue
        if cat in ("trigger_positive", "execution"):
            if target_skill in activated:
                tp += 1
            else:
                fn += 1
        elif cat in ("trigger_negative", "disambiguation"):
            if target_skill in activated:
                fp += 1
            else:
                tn += 1

    precision = round(tp / (tp + fp), 4) if (tp + fp) > 0 else 1.0
    recall = round(tp / (tp + fn), 4) if (tp + fn) > 0 else 1.0
    f1 = round((2 * precision * recall) / (precision + recall), 4) if (precision + recall) > 0 else 0.0
    return {
        "true_positives": tp,
        "false_positives": fp,
        "false_negatives": fn,
        "true_negatives": tn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
    }


def _find_parent_agent_node(wf_dir: str, skill_info: Dict[str, Any]) -> tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    pkg_ref = skill_info.get("package_ref")
    if not pkg_ref:
        return None, None
    try:
        nodes = inspect_llm_nodes(wf_dir)
    except Exception:
        return None, None
    match = next(
        (
            n
            for n in nodes
            if n.get("source_kind") in ("roster_agent", "agent_v2_node")
            and (n.get("package_ref") == pkg_ref or n.get("node_id") == skill_info.get("node_id"))
        ),
        None,
    )
    if match is None:
        return None, None
    fixture = load_tools_fixture(os.path.join(wf_dir, tools_fixture_rel_path(match["slug"])))
    return match, fixture


def run_skill_evals(
    workflow_dir: Optional[str] = None,
    *,
    skills: Optional[List[str]] = None,
    agents: Optional[List[str]] = None,
    cases: Optional[List[str]] = None,
    model: Optional[Any] = None,
    judge_model: Optional[Any] = None,
    dry_run: bool = False,
    without_skill: bool = False,
    concurrency: Optional[int] = None,
    task_factory: Optional[Callable[[Dict[str, Any]], Callable[[Dict[str, Any]], str]]] = None,
) -> tuple[int, Dict[str, Any]]:
    """Run behavioral evaluations for one or more Dify Agent Skills."""
    wf_dir = require_workflow_dir(workflow_dir)
    load_workflow_env(wf_dir)

    all_skills = inspect_agent_skills(wf_dir)
    if not all_skills:
        raise ValueError(f"No Agent Skills found in {wf_dir}")
    selected = match_agent_skills(all_skills, skills, agents=agents)

    resolved_judge = judge_model or os.environ.get("DIFYCULT_JUDGE_MODEL", "").strip() or None
    case_filter = set(cases) if cases else None

    all_case_records: List[Dict[str, Any]] = []
    skill_summaries: List[Dict[str, Any]] = []

    for sk in selected:
        if sk.get("status") == "invalid":
            raise ValueError(
                f"Skill '{sk['name']}' failed static validation: {'; '.join(sk.get('validation_errors') or [])}"
            )
        if sk.get("status") in ("missing_dir", "remote_missing"):
            raise FileNotFoundError(
                f"Skill '{sk['name']}' has no local directory ({sk.get('skill_rel_path') or 'remote_missing'})"
            )

        eval_path = sk["eval_path"]
        if not os.path.isfile(eval_path):
            raise FileNotFoundError(
                f"Skill eval dataset not found for '{sk['name']}': {sk['eval_rel_path']}. "
                f"Run 'difycult skill eval generate --skill {sk['name']}' first."
            )

        dataset = Dataset[Dict[str, Any], str, Dict[str, Any]].from_file(
            eval_path, custom_evaluator_types=SKILL_EVALUATOR_TYPES
        )
        if case_filter is not None:
            dataset.cases = [c for c in dataset.cases if c.name in case_filter]
        if not dataset.cases:
            raise ValueError(f"No matching cases in {sk['eval_rel_path']}")

        parent_node, fixture = _find_parent_agent_node(wf_dir, sk)
        visible_records = collect_skill_records_for_eval(sk, without_skill=without_skill)

        if dry_run:
            for c in dataset.cases:
                all_case_records.append(
                    {
                        "skill_name": sk["name"],
                        "eval_slug": sk["eval_slug"],
                        "package_ref": sk.get("package_ref"),
                        "case_name": c.name,
                        "metadata": c.metadata or {},
                        "passed": True,
                        "dry_run": True,
                        "catalog_skills": [r["name"] for r in visible_records],
                        "assertions": {},
                        "scores": {},
                        "evaluator_failures": [],
                    }
                )
            skill_summaries.append(
                {
                    "skill_name": sk["name"],
                    "eval_slug": sk["eval_slug"],
                    "cases": len(dataset.cases),
                    "passed": len(dataset.cases),
                    "failed": 0,
                    "dry_run": True,
                }
            )
            print(
                f"[skill eval run] Dry run OK for {sk['name']} "
                f"({len(dataset.cases)} case(s), catalog={[r['name'] for r in visible_records]})"
            )
            continue

        if task_factory is not None:
            task_fn = task_factory(sk)
            model_spec = model or "custom-task"
        else:
            if model is not None and not isinstance(model, str):
                model_spec = model
            else:
                dify_model_cfg = (parent_node.get("model") if parent_node else None) or {}
                dp_model = (parent_node.get("dotprompt_model") if parent_node else None)
                if not dify_model_cfg.get("name") and not dp_model and not model and not os.environ.get("DIFYCULT_LLM_MODEL"):
                    dify_model_cfg = {"provider": "openai", "name": "gpt-4o-mini"}
                model_spec = resolve_pydantic_model(dify_model_cfg, override=model, dotprompt_model=dp_model)
            judge_for_evals = resolved_judge or (model_spec if isinstance(model_spec, str) else None)
            if judge_for_evals:
                dataset.evaluators = _apply_judge_model(list(dataset.evaluators), judge_for_evals)
                for c in dataset.cases:
                    c.evaluators = _apply_judge_model(list(c.evaluators), judge_for_evals)

            def _make_task(
                _sk: Dict[str, Any] = sk,
                _mspec: Any = model_spec,
                _pnode: Optional[Dict[str, Any]] = parent_node,
                _fix: Optional[Dict[str, Any]] = fixture,
                _wo: bool = without_skill,
            ) -> Callable[[Dict[str, Any]], str]:
                def _task(inputs: Dict[str, Any]) -> str:
                    return execute_skill_eval_call(
                        _sk,
                        inputs,
                        model_spec=_mspec,
                        agent_node_info=_pnode,
                        fixture=_fix,
                        without_skill=_wo,
                    )

                return _task

            task_fn = _make_task()

        report = dataset.evaluate_sync(task_fn, max_concurrency=concurrency, progress=False)
        sk_passed = 0
        sk_failed = 0

        for rc in report.cases:
            assertions = {
                k: {"value": bool(res.value), "reason": res.reason}
                for k, res in rc.assertions.items()
            }
            scores = {
                k: {"value": res.value, "reason": res.reason}
                for k, res in rc.scores.items()
            }
            eval_failures = [
                {
                    "name": ef.name,
                    "error_type": ef.error_type,
                    "error_message": ef.error_message,
                }
                for ef in rc.evaluator_failures
            ]
            case_passed = (
                bool(assertions) or not eval_failures
            ) and all(a["value"] for a in assertions.values()) and not eval_failures
            if case_passed:
                sk_passed += 1
            else:
                sk_failed += 1
            all_case_records.append(
                {
                    "skill_name": sk["name"],
                    "eval_slug": sk["eval_slug"],
                    "package_ref": sk.get("package_ref"),
                    "case_name": rc.name,
                    "metadata": rc.metadata or {},
                    "inputs": rc.inputs,
                    "output": rc.output,
                    "activated_skills": (rc.attributes or {}).get("activated_skills"),
                    "skill_files_read": (rc.attributes or {}).get("skill_files_read"),
                    "tool_calls": (rc.attributes or {}).get("tool_calls"),
                    "passed": case_passed,
                    "assertions": assertions,
                    "scores": scores,
                    "evaluator_failures": eval_failures,
                    "task_error": None,
                }
            )

        for fc in report.failures:
            sk_failed += 1
            all_case_records.append(
                {
                    "skill_name": sk["name"],
                    "eval_slug": sk["eval_slug"],
                    "package_ref": sk.get("package_ref"),
                    "case_name": fc.name,
                    "metadata": fc.metadata or {},
                    "inputs": fc.inputs,
                    "output": None,
                    "passed": False,
                    "assertions": {},
                    "scores": {},
                    "evaluator_failures": [],
                    "task_error": fc.error_message,
                }
            )

        skill_summaries.append(
            {
                "skill_name": sk["name"],
                "eval_slug": sk["eval_slug"],
                "model": str(model_spec),
                "without_skill": without_skill,
                "cases": sk_passed + sk_failed,
                "passed": sk_passed,
                "failed": sk_failed,
            }
        )
        print(f"[skill eval run] {sk['name']}: {sk_passed}/{sk_passed + sk_failed} passed")

    total = len(all_case_records)
    passed = sum(1 for r in all_case_records if r.get("passed"))
    failed = total - passed
    pass_rate = round((passed / total) * 100.0, 2) if total > 0 else 0.0
    trigger_metrics = _compute_trigger_metrics(all_case_records)

    summary_payload: Dict[str, Any] = {
        "executed_at": datetime.now().isoformat(),
        "workflow_dir": wf_dir,
        "dry_run": dry_run,
        "without_skill": without_skill,
        "passed": passed,
        "failed": failed,
        "total": total,
        "pass_rate": pass_rate,
        "trigger_metrics": trigger_metrics,
        "skills": skill_summaries,
        "results": all_case_records,
    }

    if not dry_run:
        out_root = os.path.join(wf_dir, "skill_evals", "output")
        os.makedirs(out_root, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        run_dir = os.path.join(out_root, f"run_{stamp}")
        suffix = 1
        while os.path.exists(run_dir):
            suffix += 1
            run_dir = os.path.join(out_root, f"run_{stamp}_{suffix:02d}")
        os.makedirs(run_dir, exist_ok=True)
        report_path = os.path.join(run_dir, "report.json")
        with open(report_path, "w", encoding="utf-8") as rf:
            json.dump(summary_payload, rf, ensure_ascii=False, indent=2, default=str)
        summary_payload["run_dir"] = run_dir
        summary_payload["report_path"] = report_path
        print(
            f"\n{passed}/{total} passed "
            f"(trigger P={trigger_metrics['precision']:.2f} R={trigger_metrics['recall']:.2f})  ->  {run_dir}"
        )

    return (1 if failed > 0 else 0), summary_payload


def _load_skill_report(path: str) -> Dict[str, Any]:
    abs_path = os.path.abspath(path)
    if os.path.isdir(abs_path):
        abs_path = os.path.join(abs_path, "report.json")
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"Skill eval report not found: {abs_path}")
    with open(abs_path, encoding="utf-8") as f:
        doc = json.load(f)
    if not isinstance(doc, dict) or not isinstance(doc.get("results"), list):
        raise ValueError(f"Invalid skill eval report format: {abs_path}")
    return doc


def compare_skill_reports(baseline_path: str, candidate_path: str) -> Dict[str, Any]:
    """Compare two skill eval report.json files (e.g. --without-skill vs with-skill or prompt edits)."""
    base = _load_skill_report(baseline_path)
    cand = _load_skill_report(candidate_path)

    def _case_map(doc: Dict[str, Any]) -> Dict[str, bool]:
        return {
            f"{r.get('skill_name', 'skill')}::{r.get('case_name', idx)}": bool(r.get("passed"))
            for idx, r in enumerate(doc.get("results") or [])
            if isinstance(r, dict)
        }

    bmap = _case_map(base)
    cmap = _case_map(cand)
    common = sorted(set(bmap) & set(cmap))
    fixes = [k for k in common if not bmap[k] and cmap[k]]
    regressions = [k for k in common if bmap[k] and not cmap[k]]

    base_rate = float(base.get("pass_rate") or 0.0)
    cand_rate = float(cand.get("pass_rate") or 0.0)
    b_tm = base.get("trigger_metrics") or {}
    c_tm = cand.get("trigger_metrics") or {}

    return {
        "baseline": {
            "path": os.path.abspath(baseline_path),
            "passed": int(base.get("passed") or 0),
            "total": int(base.get("total") or 0),
            "pass_rate": base_rate,
            "precision": b_tm.get("precision"),
            "recall": b_tm.get("recall"),
        },
        "candidate": {
            "path": os.path.abspath(candidate_path),
            "passed": int(cand.get("passed") or 0),
            "total": int(cand.get("total") or 0),
            "pass_rate": cand_rate,
            "precision": c_tm.get("precision"),
            "recall": c_tm.get("recall"),
        },
        "pass_rate_delta": round(cand_rate - base_rate, 2),
        "precision_delta": round(float(c_tm.get("precision") or 0.0) - float(b_tm.get("precision") or 0.0), 4),
        "recall_delta": round(float(c_tm.get("recall") or 0.0) - float(b_tm.get("recall") or 0.0), 4),
        "fixes": fixes,
        "regressions": regressions,
    }
