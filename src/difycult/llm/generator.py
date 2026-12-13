"""Generate native pydantic-evals YAML datasets for Dify LLM nodes."""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from pydantic_evals import Case, Dataset
from pydantic_evals.evaluators import IsInstance, LLMJudge

from difycult.core.config import require_workflow_dir
from difycult.llm.prompts import inspect_llm_nodes, match_llm_nodes


def generate_llm_evals(
    workflow_dir: Optional[str] = None,
    *,
    nodes: Optional[List[str]] = None,
    force: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Generate ``llm_evals/eval_<slug>.yaml`` pydantic-evals datasets for LLM nodes."""
    wf_dir = require_workflow_dir(workflow_dir)
    all_llm = inspect_llm_nodes(wf_dir)
    if not all_llm:
        raise ValueError(f"No LLM nodes found in {wf_dir}")

    selected = match_llm_nodes(all_llm, nodes) if nodes else all_llm
    evals_dir = os.path.join(wf_dir, "llm_evals")
    output_dir = os.path.join(evals_dir, "output")

    created: List[str] = []
    skipped: List[str] = []
    would_write: List[str] = []

    if not dry_run:
        os.makedirs(output_dir, exist_ok=True)

    for node_info in selected:
        rel_path = node_info["eval_rel_path"]
        abs_path = node_info["eval_path"]
        if os.path.isfile(abs_path) and not force:
            skipped.append(rel_path)
            print(f"[llm generate] Skip {rel_path}: already exists (pass --force to overwrite)")
            continue

        if dry_run:
            would_write.append(rel_path)
            print(f"[llm generate] Would create {rel_path} (dry-run)")
            continue

        input_vars = node_info.get("input_vars") or []
        happy_inputs = {v["alias"]: f"Sample {v['alias']}" for v in input_vars}
        edge_inputs = {v["alias"]: "" for v in input_vars}
        meta_base = {"node_id": node_info["node_id"], "node_title": node_info["title"]}

        cases = [
            Case(
                name="N-01_happy_path",
                inputs=happy_inputs,
                metadata={**meta_base, "category": "normal"},
            ),
            Case(
                name="E-01_edge_empty_input",
                inputs=edge_inputs,
                metadata={**meta_base, "category": "edge"},
            ),
        ]
        evaluators: list[Any] = [
            IsInstance(type_name="str"),
            LLMJudge(
                rubric=(
                    f"Response accurately follows the prompt instructions for '{node_info['title']}' "
                    "and stays grounded in the given inputs without hallucinated claims."
                ),
                include_input=True,
            ),
        ]

        dataset = Dataset[dict[str, Any], str, dict[str, Any]](
            name=f"eval_{node_info['slug']}",
            cases=cases,
            evaluators=evaluators,
        )
        dataset.to_file(abs_path, fmt="yaml", schema_path=None)
        created.append(rel_path)
        print(f"[llm generate] Created {rel_path}")

    return {
        "created": created,
        "skipped": skipped,
        "would_write": would_write,
        "dry_run": dry_run,
    }
