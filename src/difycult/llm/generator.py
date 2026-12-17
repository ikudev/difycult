"""Generate native pydantic-evals YAML datasets for Dify LLM and Agent nodes."""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from pydantic_evals import Case, Dataset
import yaml
from pydantic_evals.evaluators import IsInstance, LLMJudge

from difycult.core.config import BlockDumper, require_workflow_dir
from difycult.llm.agent_eval import CUSTOM_EVALUATOR_TYPES, ToolCalls, tools_fixture_rel_path
from difycult.llm.prompts import inspect_llm_nodes, match_llm_nodes


def _primary_schema_type(prop_schema: Any) -> str:
    if not isinstance(prop_schema, dict):
        return "string"
    raw_type = prop_schema.get("type")
    if isinstance(raw_type, list):
        for t in raw_type:
            if t != "null":
                return str(t).lower()
        return "string"
    if isinstance(raw_type, str):
        return raw_type.lower()
    return "string"


def _sample_value(name: str, prop_schema: Any, defaults: Dict[str, Any], *, edge: bool) -> Any:
    if not edge and name in defaults:
        return defaults[name]
    if isinstance(prop_schema, dict) and isinstance(prop_schema.get("enum"), list):
        choices = [c for c in prop_schema["enum"] if c is not None]
        if choices:
            return choices[0]

    ptype = _primary_schema_type(prop_schema)
    if ptype == "integer":
        return 0 if edge else 1
    if ptype == "number":
        return 0.0 if edge else 1.0
    if ptype == "boolean":
        return False if edge else True
    if ptype == "array":
        if edge:
            return []
        item_schema = prop_schema.get("items") if isinstance(prop_schema, dict) else None
        return [_sample_value(f"{name}_item", item_schema, {}, edge=False)]
    if ptype == "object":
        return {}
    return "" if edge else f"Sample {name}"


def _tools_fixture_skeleton(node_info: Dict[str, Any]) -> str:
    """Starter ``llm_evals/tools_<slug>.yaml`` with a placeholder mock per Agent node tool."""
    mocks: Dict[str, Any] = {}
    for tool in node_info.get("tools") or []:
        mocks[tool["name"]] = [{"result": f"TODO: recorded result of {tool['name']}"}]
    header = (
        f"# Tool mocks for Agent node '{node_info['title']}' (difycult eval run).\n"
        "# mocks.<tool>: entries tried in order; the first whose `match` (subset of the call\n"
        "# arguments) fits returns its `result` (string or JSON) or `error`. A case can override\n"
        "# them with `_tool_mocks` in its inputs. For `eval run --live-tools`, list MCP servers:\n"
        "# mcp_servers:\n"
        "#   - url: http://127.0.0.1:8000/mcp\n"
        "#     bearer_token_env: MCP_TOKEN   # optional; read from the environment / .env\n"
    )
    return header + yaml.dump(
        {"mocks": mocks}, Dumper=BlockDumper, allow_unicode=True, sort_keys=False, width=120
    )


def generate_llm_evals(
    workflow_dir: Optional[str] = None,
    *,
    nodes: Optional[List[str]] = None,
    force: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Generate ``llm_evals/eval_<slug>.yaml`` pydantic-evals datasets for LLM and Agent nodes.

    Agent nodes with tools also get an ``llm_evals/tools_<slug>.yaml`` mock skeleton.
    """
    wf_dir = require_workflow_dir(workflow_dir)
    all_llm = inspect_llm_nodes(wf_dir)
    if not all_llm:
        raise ValueError(f"No LLM or Agent nodes found in {wf_dir}")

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
            print(f"[eval generate] Skip {rel_path}: already exists (pass --force to overwrite)")
            continue

        if dry_run:
            would_write.append(rel_path)
            print(f"[eval generate] Would create {rel_path} (dry-run)")
            if node_info.get("source_kind") == "agent_node" and node_info.get("tools"):
                fixture_rel = tools_fixture_rel_path(node_info["slug"])
                if force or not os.path.isfile(os.path.join(wf_dir, fixture_rel.replace("/", os.sep))):
                    would_write.append(fixture_rel)
                    print(f"[eval generate] Would create {fixture_rel} (dry-run)")
            continue

        input_schema = node_info.get("input_schema") or {}
        schema_props = input_schema.get("properties") if isinstance(input_schema.get("properties"), dict) else {}
        defaults = node_info.get("input_default") or {}
        input_vars = node_info.get("input_vars") or []

        happy_inputs: Dict[str, Any] = {}
        edge_inputs: Dict[str, Any] = {}
        for v in input_vars:
            alias = v["alias"]
            prop_schema = schema_props.get(alias)
            happy_inputs[alias] = _sample_value(alias, prop_schema, defaults, edge=False)
            edge_inputs[alias] = _sample_value(alias, prop_schema, defaults, edge=True)

        if node_info.get("source_kind") == "model_config" and node_info.get("app_mode") in ("chat", "agent-chat"):
            happy_inputs.setdefault("query", "Hello, please help me with a sample request.")
            edge_inputs.setdefault("query", "hi")

        meta_base = {"node_id": node_info["node_id"], "node_title": node_info["title"]}
        agent_tools = (node_info.get("tools") or []) if node_info.get("source_kind") == "agent_node" else []
        happy_evaluators: list[Any] = []
        if agent_tools:
            # Starter expectation: the happy path uses the first tool; edit to the real sequence.
            happy_evaluators.append(ToolCalls(calls=[agent_tools[0]["name"]]))

        cases = [
            Case(
                name="N-01_happy_path",
                inputs=happy_inputs,
                metadata={**meta_base, "category": "normal"},
                evaluators=happy_evaluators,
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
        dataset.to_file(abs_path, fmt="yaml", schema_path=None, custom_evaluator_types=CUSTOM_EVALUATOR_TYPES)
        created.append(rel_path)
        print(f"[eval generate] Created {rel_path}")

        if agent_tools:
            fixture_rel = tools_fixture_rel_path(node_info["slug"])
            fixture_abs = os.path.join(wf_dir, fixture_rel.replace("/", os.sep))
            if os.path.isfile(fixture_abs) and not force:
                skipped.append(fixture_rel)
                print(f"[eval generate] Skip {fixture_rel}: already exists (pass --force to overwrite)")
            else:
                with open(fixture_abs, "w", encoding="utf-8") as f:
                    f.write(_tools_fixture_skeleton(node_info))
                created.append(fixture_rel)
                print(f"[eval generate] Created {fixture_rel}")

    return {
        "created": created,
        "skipped": skipped,
        "would_write": would_write,
        "dry_run": dry_run,
    }
