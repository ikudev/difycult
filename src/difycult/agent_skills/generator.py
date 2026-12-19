"""Generate pydantic-evals behavioral test datasets (`skill_evals/eval_<slug>.yaml`) for Agent Skills."""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from pydantic_evals import Case, Dataset
from pydantic_evals.evaluators import IsInstance, LLMJudge

from difycult.agent_skills.manager import inspect_agent_skills, match_agent_skills
from difycult.agent_skills.runtime import SKILL_EVALUATOR_TYPES, SkillActivated
from difycult.core.config import require_workflow_dir
from difycult.core.skill_package import SKILL_MD_NAME


def _write_skill_eval_dataset(skill_info: Dict[str, Any], abs_path: str) -> None:
    name = skill_info["name"]
    desc = (skill_info.get("description") or name).strip()
    meta_base = {
        "skill_name": name,
        "package_ref": skill_info.get("package_ref"),
        "agent_slug": skill_info.get("agent_slug"),
    }

    bundled_refs = [
        f
        for f in (skill_info.get("files") or [])
        if f != SKILL_MD_NAME and f.startswith(("references/", "scripts/", "assets/"))
    ]

    cases: List[Case[Dict[str, Any], str, Dict[str, Any]]] = [
        Case(
            name="T-01_positive_trigger",
            inputs={"query": f"Please help me with {name.replace('-', ' ')}: handle a standard request."},
            metadata={**meta_base, "category": "trigger_positive"},
            evaluators=[
                SkillActivated(expected=[name]),
                LLMJudge(
                    rubric=(
                        f"Response accurately applies the '{name}' skill procedure described as '{desc}' "
                        "and stays grounded without fabricating facts."
                    ),
                    include_input=True,
                ),
            ],
        ),
        Case(
            name="T-02_negative_trigger",
            inputs={"query": "What is 2 + 2? Please answer with just the number."},
            metadata={**meta_base, "category": "trigger_negative"},
            evaluators=[
                SkillActivated(forbidden=[name]),
            ],
        ),
        Case(
            name="T-03_execution_and_refs",
            inputs={
                "query": (
                    f"Run the full {name.replace('-', ' ')} procedure carefully, "
                    "checking all rules and edge cases."
                )
            },
            metadata={**meta_base, "category": "execution"},
            evaluators=[
                SkillActivated(
                    expected=[name],
                    files_read=[bundled_refs[0]] if bundled_refs else None,
                ),
                LLMJudge(
                    rubric=(
                        f"Response completes the '{name}' skill procedure cleanly, covers constraints, "
                        "and follows the skill's output format."
                    ),
                    include_input=True,
                ),
            ],
        ),
    ]

    siblings = skill_info.get("siblings") or []
    if siblings:
        sib = siblings[0]
        sib_name = sib["name"]
        cases.append(
            Case(
                name="T-04_sibling_disambiguation",
                inputs={
                    "query": f"Please handle a request specifically for {sib_name.replace('-', ' ')}."
                },
                metadata={**meta_base, "category": "disambiguation", "target_sibling": sib_name},
                evaluators=[
                    SkillActivated(expected=[sib_name], forbidden=[name]),
                ],
            )
        )

    dataset = Dataset[Dict[str, Any], str, Dict[str, Any]](
        name=f"skill_{skill_info['eval_slug']}",
        cases=cases,
        evaluators=[IsInstance(type_name="str")],
    )
    dataset.to_file(abs_path, fmt="yaml", schema_path=None, custom_evaluator_types=SKILL_EVALUATOR_TYPES)


def generate_skill_evals(
    workflow_dir: Optional[str] = None,
    *,
    skills: Optional[List[str]] = None,
    agents: Optional[List[str]] = None,
    force: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Generate starter ``skill_evals/eval_<slug>.yaml`` datasets for Dify Agent Skills."""
    wf_dir = require_workflow_dir(workflow_dir)
    all_skills = inspect_agent_skills(wf_dir)
    if not all_skills:
        raise ValueError(f"No Agent Skills found in {wf_dir}")

    selected = match_agent_skills(all_skills, skills, agents=agents)
    evals_dir = os.path.join(wf_dir, "skill_evals")
    output_dir = os.path.join(evals_dir, "output")

    created: list[str] = []
    skipped: list[str] = []
    would_write: list[str] = []

    if not dry_run:
        os.makedirs(output_dir, exist_ok=True)

    for sk in selected:
        rel_path = sk["eval_rel_path"]
        abs_path = sk["eval_path"]
        if os.path.isfile(abs_path) and not force:
            skipped.append(rel_path)
            print(f"[skill eval generate] Skip {rel_path}: already exists (pass --force to overwrite)")
            continue
        if dry_run:
            would_write.append(rel_path)
            print(f"[skill eval generate] Would create {rel_path} (dry-run)")
            continue
        _write_skill_eval_dataset(sk, abs_path)
        created.append(rel_path)
        print(f"[skill eval generate] Created {rel_path}")

    return {
        "created": created,
        "skipped": skipped,
        "would_write": would_write,
        "dry_run": dry_run,
    }
