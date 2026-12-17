"""Unpack a Dify DSL (.yml/.yaml) or App Package (.ifpkg) file into a workflow directory."""
import copy
import json
import os
import re
from typing import Any, Optional
import yaml

from difycult.core.config import (
    BlockDumper,
    get_workflow_dir,
    get_workflow_name,
    is_model_config_dsl,
    resolve_dist_dir,
)
from difycult.core.package import (
    LoadedDifySource,
    load_dify_source,
    slugify_workflow_name,
)
from difycult.llm.dotprompt import (
    agent_parameter,
    agent_prompt_ref,
    dify_agent_node_to_dotprompt,
    dify_llm_node_to_dotprompt,
    dify_model_config_to_dotprompt,
)

# Optional overrides: Code node title -> file slug (e.g. "Pre-Process": "preprocess")
TITLE_SLUG_MAP: dict = {}

DEFAULT_GITIGNORE = """# Python
__pycache__/
*.py[cod]
*.egg-info/
.venv/
venv/

# Secrets
.env
!.env.example

# Compiled DSL / downloaded packages (may contain injected secrets)
dist/*.yml
dist/*.yaml
dist/*.ifpkg

# E2E and LLM evaluation outputs
e2e/output/
llm_evals/output/
"""

# Local-only scaffolding: plain package marker so workflow tests need no difycult dependency.
NODES_INIT_CODE = '"""Code nodes."""\n'


def _slugify(title: str, node_id: str) -> str:
    if title in TITLE_SLUG_MAP:
        return TITLE_SLUG_MAP[title]
    s = re.sub(r"[^a-zA-Z0-9_]+", "_", title).strip("_").lower()
    return s if (s and re.match(r"^[a-zA-Z_]", s)) else f"node_{node_id}"


def _existing_node_map(template_path: str) -> dict:
    if not os.path.isfile(template_path):
        return {}
    with open(template_path, encoding="utf-8") as f:
        doc = yaml.safe_load(f) or {}
    return {
        str(n.get("id", "")): n["data"]["code"][len("@file:"):].strip()
        for n in ((doc.get("workflow") or {}).get("graph") or {}).get("nodes", [])
        if isinstance((n.get("data") or {}).get("code"), str) and n["data"]["code"].startswith("@file:")
    }


def _existing_prompt_map(template_path: str) -> dict:
    """Map node_id -> existing @file:prompts/<slug>.prompt path (and legacy slugs) from template.yml."""
    if not os.path.isfile(template_path):
        return {}
    with open(template_path, encoding="utf-8") as f:
        doc = yaml.safe_load(f) or {}
    mapping: dict = {}
    for n in ((doc.get("workflow") or {}).get("graph") or {}).get("nodes", []):
        data = n.get("data") or {}
        nid = str(n.get("id", ""))
        if data.get("type") == "agent":
            agent_ref = agent_prompt_ref(data)
            if agent_ref:
                mapping[nid] = agent_ref
            continue
        if data.get("type") != "llm":
            continue
        pt = data.get("prompt_template")
        if isinstance(pt, str) and pt.startswith("@file:"):
            mapping[nid] = pt[len("@file:"):].strip()
        elif isinstance(pt, list):
            for msg in pt:
                if isinstance(msg, dict):
                    text = msg.get("text")
                    if isinstance(text, str) and text.startswith("@file:prompts/"):
                        parts = text[len("@file:"):].strip().split("/")
                        if len(parts) >= 3 and parts[1]:
                            mapping.setdefault((nid, "legacy_slug"), parts[1])
                            break
        elif isinstance(pt, dict):
            text = pt.get("text")
            if isinstance(text, str) and text.startswith("@file:prompts/"):
                parts = text[len("@file:"):].strip().split("/")
                if len(parts) >= 3 and parts[1]:
                    mapping.setdefault((nid, "legacy_slug"), parts[1])
    mc = doc.get("model_config")
    if isinstance(mc, dict):
        pre = mc.get("pre_prompt")
        if isinstance(pre, str) and pre.startswith("@file:"):
            mapping["model_config"] = pre[len("@file:"):].strip()
    return mapping


def _inline_legacy_prompt_files(workflow_dir: str, pt: Any) -> bool:
    """Resolve legacy per-message @file:prompts/<slug>/<role>.md back to inline text for migration."""
    messages = pt if isinstance(pt, list) else ([pt] if isinstance(pt, dict) else [])
    changed = False
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        text = msg.get("text")
        if isinstance(text, str) and text.startswith("@file:"):
            rel = text[len("@file:"):].strip()
            abs_path = os.path.join(workflow_dir, rel.replace("/", os.sep))
            if not os.path.isfile(abs_path):
                raise FileNotFoundError(f"Legacy prompt file missing during migration: {abs_path}")
            with open(abs_path, encoding="utf-8") as pf:
                msg["text"] = pf.read().rstrip("\n")
            changed = True
    return changed


def agent_prompt_slug(agent_idx: int, title: str, node_id: str) -> str:
    """Default `prompts/<slug>.prompt` slug for the ``agent_idx``-th (1-based) Agent node."""
    return f"a{agent_idx}_{_slugify(title, node_id)}"


def _extract_agent_prompt(
    workflow_dir: str,
    node: dict,
    agent_idx: int,
    graph_nodes: list,
    conversation_variables: Any,
    existing_rel_path: Optional[str],
) -> Optional[str]:
    """Extract an Agent node's inline instruction (and string query) into a Dotprompt file.

    Returns the written relative path, or ``None`` when the node is already linked
    or has no string instruction to extract.
    """
    data = node.get("data") or {}
    if agent_prompt_ref(data):
        return None
    instr = agent_parameter(data, "instruction")
    if not instr or not isinstance(instr.get("value"), str):
        return None

    nid = str(node.get("id", ""))
    title = str(data.get("title") or f"agent_{agent_idx}")
    rel_path = existing_rel_path or f"prompts/{agent_prompt_slug(agent_idx, title, nid)}.prompt"
    abs_path = os.path.join(workflow_dir, rel_path.replace("/", os.sep))
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    content = dify_agent_node_to_dotprompt(
        node,
        graph_nodes=graph_nodes,
        conversation_variables=conversation_variables,
    )
    with open(abs_path, "w", encoding="utf-8") as pf:
        pf.write(content)

    ref = f"@file:{rel_path}"
    instr["value"] = ref
    query = agent_parameter(data, "query")
    if query and isinstance(query.get("value"), str):
        query["value"] = ref
    return rel_path


def extract_prompts_in_dsl(
    workflow_dir: str,
    dsl_copy: dict,
    existing_prompt_map: Optional[dict] = None,
    *,
    only_node_ids: Optional[set[str]] = None,
    migrate_legacy: bool = False,
) -> tuple[int, list[str]]:
    """Extract LLM and Agent node prompts into Dotprompt files (`prompts/<slug>.prompt`)."""
    existing_map = existing_prompt_map or {}
    wf = dsl_copy.get("workflow")
    if not isinstance(wf, dict):
        mc = dsl_copy.get("model_config")
        if not isinstance(mc, dict):
            return 0, []
        if only_node_ids is not None and "model_config" not in only_node_ids:
            return 0, []
        pre = mc.get("pre_prompt")
        if isinstance(pre, str) and pre.startswith("@file:"):
            return 0, []
        if not isinstance(pre, str):
            return 0, []
        if not pre.strip() and mc.get("prompt_type", "simple") != "simple":
            return 0, []
        app_mode = str((dsl_copy.get("app") or {}).get("mode") or "chat").strip().lower()
        rel_path = existing_map.get("model_config") or "prompts/pre_prompt.prompt"
        abs_path = os.path.join(workflow_dir, rel_path.replace("/", os.sep))
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)
        dotprompt_content = dify_model_config_to_dotprompt(mc, app_mode=app_mode)
        with open(abs_path, "w", encoding="utf-8") as pf:
            pf.write(dotprompt_content)
        mc["pre_prompt"] = f"@file:{rel_path}"
        return 1, [rel_path]

    nodes = (wf.get("graph") or {}).get("nodes") or []
    llm_idx = 0
    agent_idx = 0
    extracted_nodes = 0
    written_paths: list[str] = []

    for node in nodes:
        data = node.get("data") or {}
        if data.get("type") == "agent":
            agent_idx += 1
            nid = str(node.get("id", ""))
            if only_node_ids is not None and nid not in only_node_ids:
                continue
            rel_path = _extract_agent_prompt(
                workflow_dir,
                node,
                agent_idx,
                nodes,
                wf.get("conversation_variables"),
                existing_map.get(nid),
            )
            if rel_path:
                written_paths.append(rel_path)
                extracted_nodes += 1
            continue
        if data.get("type") != "llm":
            continue
        llm_idx += 1
        nid = str(node.get("id", ""))
        if only_node_ids is not None and nid not in only_node_ids:
            continue

        pt = data.get("prompt_template")
        if isinstance(pt, str) and pt.startswith("@file:"):
            # Already extracted to a Dotprompt file
            continue

        messages = pt if isinstance(pt, list) else ([pt] if isinstance(pt, dict) else [])
        has_legacy_refs = any(
            isinstance(m, dict) and isinstance(m.get("text"), str) and m["text"].startswith("@file:")
            for m in messages
        )
        if has_legacy_refs:
            if not migrate_legacy:
                continue
            _inline_legacy_prompt_files(workflow_dir, pt)

        if not messages:
            continue

        title = str(data.get("title") or f"llm_{llm_idx}")
        slug = existing_map.get((nid, "legacy_slug")) or f"l{llm_idx}_{_slugify(title, nid)}"
        rel_path = existing_map.get(nid) or f"prompts/{slug}.prompt"
        abs_path = os.path.join(workflow_dir, rel_path.replace("/", os.sep))
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)
        dotprompt_content = dify_llm_node_to_dotprompt(
            node,
            graph_nodes=nodes,
            conversation_variables=wf.get("conversation_variables"),
        )
        with open(abs_path, "w", encoding="utf-8") as pf:
            pf.write(dotprompt_content)

        data["prompt_template"] = f"@file:{rel_path}"
        written_paths.append(rel_path)
        extracted_nodes += 1

    return extracted_nodes, written_paths


def _resolve_default_input_file(workflow_dir: str, resolved_dist: str) -> str:
    wf_name = get_workflow_name(workflow_dir)
    for ext in (".yml", ".yaml", ".ifpkg"):
        candidate = os.path.join(resolved_dist, f"{wf_name}{ext}")
        if os.path.isfile(candidate):
            return candidate
    raise FileNotFoundError(
        f"DSL or .ifpkg file not found in {resolved_dist} for '{wf_name}' (tried .yml, .yaml, .ifpkg)"
    )


def _unpack_dsl_dict(
    workflow_dir: str,
    dsl: dict,
    *,
    source_label: str,
    dist_dir: Optional[str] = None,
) -> str:
    """Scaffold a single workflow directory from a parsed Dify DSL mapping."""
    dsl_copy = copy.deepcopy(dsl)
    workflow_dir = os.path.abspath(workflow_dir)
    wf_name = get_workflow_name(workflow_dir)
    resolved_dist = resolve_dist_dir(dist_dir, workflow_dir=workflow_dir)
    e2e_dir = os.path.join(workflow_dir, "e2e")
    template_path = os.path.join(workflow_dir, "template.yml")
    is_mc = is_model_config_dsl(dsl_copy)
    app_mode = str((dsl_copy.get("app") or {}).get("mode") or "workflow").strip().lower()

    os.makedirs(resolved_dist, exist_ok=True)
    os.makedirs(os.path.join(e2e_dir, "input"), exist_ok=True)
    os.makedirs(os.path.join(e2e_dir, "output"), exist_ok=True)

    _gitignore_path = os.path.join(workflow_dir, ".gitignore")
    if not os.path.isfile(_gitignore_path):
        with open(_gitignore_path, "w", encoding="utf-8") as f:
            f.write(DEFAULT_GITIGNORE)

    existing_map = _existing_node_map(template_path)
    existing_prompts = _existing_prompt_map(template_path)
    idx = 0
    wf = dsl_copy.get("workflow")
    env_names = []

    if is_mc:
        os.makedirs(os.path.join(workflow_dir, "prompts"), exist_ok=True)
        llm_count, prompt_files = extract_prompts_in_dsl(
            workflow_dir,
            dsl_copy,
            existing_prompt_map=existing_prompts,
        )
    else:
        nodes_dir = os.path.join(workflow_dir, "nodes")
        tests_dir = os.path.join(workflow_dir, "tests")
        os.makedirs(nodes_dir, exist_ok=True)
        os.makedirs(tests_dir, exist_ok=True)
        for path, content in [
            (os.path.join(nodes_dir, "__init__.py"), NODES_INIT_CODE),
            (os.path.join(tests_dir, "__init__.py"), '"""Workflow unit tests."""\n'),
        ]:
            if not os.path.isfile(path):
                with open(path, "w", encoding="utf-8") as f:
                    f.write(content)

        if not isinstance(wf, dict):
            print(f"[unpack] Warning: app mode '{app_mode}' has no workflow graph; unpacking template.yml without nodes.")
            wf = {}

        for node in (wf.get("graph") or {}).get("nodes", []):
            data = node.get("data") or {}
            if data.get("type") != "code":
                continue
            idx += 1
            nid, title, code_str = str(node.get("id", "")), data.get("title", f"code_{idx}"), data.get("code", "")
            rel_path = existing_map.get(nid) or f"nodes/n{idx}_{_slugify(title, nid)}.py"
            mod_name = os.path.splitext(os.path.basename(rel_path))[0]

            if not code_str.startswith("@file:"):
                py_path = os.path.join(workflow_dir, rel_path.replace("/", os.sep))
                with open(py_path, "w", encoding="utf-8") as f:
                    f.write("\n".join(l.rstrip() for l in code_str.splitlines()).strip() + "\n")
            data["code"] = f"@file:{rel_path}"

            ut_path = os.path.join(tests_dir, f"test_{mod_name}.py")
            if not os.path.isfile(ut_path):
                with open(ut_path, "w", encoding="utf-8") as f:
                    f.write(
                        f'"""Unit tests for {title} ({rel_path})."""\nimport unittest\nfrom nodes.{mod_name} import main\n\n\n'
                        f"class Test_{mod_name}(unittest.TestCase):\n    def test_callable(self):\n        self.assertTrue(callable(main))\n\n\n"
                        'if __name__ == "__main__":\n    unittest.main()\n'
                    )

        llm_count, prompt_files = extract_prompts_in_dsl(
            workflow_dir,
            dsl_copy,
            existing_prompt_map=existing_prompts,
        )

        for ev in wf.get("environment_variables") or []:
            if isinstance(ev, dict) and ev.get("name"):
                env_names.append(ev["name"])
                ev["value"] = ""

    with open(template_path, "w", encoding="utf-8") as f:
        yaml.dump(dsl_copy, f, Dumper=BlockDumper, allow_unicode=True, sort_keys=False, width=120)

    env_lines = [
        "DIFY_BASE_URL=https://api.dify.ai/v1",
        "DIFY_CONSOLE_API_URL=https://cloud.dify.ai/console/api",
        "DIFY_APP_ID=",
        "DIFY_CONSOLE_TOKEN=",
        "DIFY_WORKFLOW_API_KEY=",
    ] + [f"{name}=" for name in env_names]
    env_text = "\n".join(env_lines) + "\n"

    with open(os.path.join(workflow_dir, ".env.example"), "w", encoding="utf-8") as f:
        f.write(env_text)
    if not os.path.isfile(os.path.join(workflow_dir, ".env")):
        with open(os.path.join(workflow_dir, ".env"), "w", encoding="utf-8") as f:
            f.write(env_text)
    if not os.path.isfile(os.path.join(e2e_dir, "testcases.json")):
        tc_payload = {
            "workflow": wf_name,
            **({"app_mode": app_mode} if app_mode and app_mode != "workflow" else {}),
            "cases": [],
        }
        with open(os.path.join(e2e_dir, "testcases.json"), "w", encoding="utf-8") as f:
            f.write(json.dumps(tc_payload, ensure_ascii=False, indent=2) + "\n")

    if is_mc:
        print(f"[unpack] Unpacked {app_mode} app, {len(prompt_files)} prompt file(s) from {source_label} -> {workflow_dir}")
    else:
        agent_refs = {
            agent_prompt_ref(n.get("data") or {})
            for n in ((dsl_copy.get("workflow") or {}).get("graph") or {}).get("nodes") or []
            if isinstance(n, dict) and (n.get("data") or {}).get("type") == "agent"
        }
        agent_files = [p for p in prompt_files if p in agent_refs]
        llm_files = [p for p in prompt_files if p not in agent_refs]
        prompt_note = f", {len(llm_files)} LLM prompt file(s)" if llm_files else ""
        if agent_files:
            prompt_note += f", {len(agent_files)} Agent prompt file(s)"
        print(f"[unpack] Unpacked {idx} code node(s){prompt_note} from {source_label} -> {workflow_dir}")
    return workflow_dir


def _dedupe_workflow_name(candidate: str, used_names: set[str], fallback_suffix: str) -> str:
    if candidate not in used_names:
        return candidate
    with_suffix = f"{candidate}_{fallback_suffix}" if fallback_suffix else candidate
    if with_suffix not in used_names:
        return with_suffix
    counter = 2
    while f"{candidate}_{counter}" in used_names:
        counter += 1
    return f"{candidate}_{counter}"


def _unpack_loaded_source(
    workflow_dir: str,
    source: LoadedDifySource,
    *,
    dist_dir: Optional[str] = None,
    include_tools: bool = False,
) -> str:
    for warning in source.warnings:
        print(f"[unpack] Warning: {warning}")

    source_label = (
        f"{source.source_path}!{source.app_member_path}"
        if source.app_member_path
        else source.source_path
    )
    resolved_wf_dir = _unpack_dsl_dict(
        workflow_dir,
        source.dsl,
        source_label=source_label,
        dist_dir=dist_dir,
    )

    if source.source_format == "ifpkg":
        notes = []
        if source.icon_paths:
            notes.append(f"{len(source.icon_paths)} icon(s)")
        if source.agent_resource_refs:
            notes.append(f"{len(source.agent_resource_refs)} agent resource group(s)")
        if notes:
            print(f"[unpack] Note: .ifpkg archive also contains {', '.join(notes)} (not extracted into template.yml).")

        if source.workflow_tools:
            if include_tools:
                tools_root = os.path.join(resolved_wf_dir, "tools")
                used_names: set[str] = set()
                for tool in source.workflow_tools:
                    candidate = (
                        slugify_workflow_name(tool.name)
                        or slugify_workflow_name(str((tool.dsl.get("app") or {}).get("name") or ""))
                        or slugify_workflow_name(tool.id)
                        or "workflow_tool"
                    )
                    tool_wf_name = _dedupe_workflow_name(
                        candidate,
                        used_names,
                        slugify_workflow_name(tool.id),
                    )
                    used_names.add(tool_wf_name)
                    tool_dir = os.path.join(tools_root, tool_wf_name)
                    _unpack_dsl_dict(
                        tool_dir,
                        tool.dsl,
                        source_label=f"{source.source_path}!{tool.path}",
                    )
                    print(f"[unpack] Unpacked bundled workflow tool '{tool.name}' ({tool.path}) -> {tool_dir}")
            else:
                names = ", ".join(t.name or t.id for t in source.workflow_tools)
                print(
                    f"[unpack] Package bundles {len(source.workflow_tools)} workflow tool(s) ({names}). "
                    "Re-run with --include-tools to unpack them under tools/."
                )

    return resolved_wf_dir


def unpack_dsl(
    file_path: Optional[str] = None,
    workflow_dir: Optional[str] = None,
    dist_dir: Optional[str] = None,
    include_tools: bool = False,
) -> str:
    """Split an exported Dify DSL (.yml/.yaml) or .ifpkg archive into template.yml, nodes/*.py, tests/, e2e/, and .env."""
    target_wf_dir = get_workflow_dir(workflow_dir)
    resolved_dist = resolve_dist_dir(dist_dir, workflow_dir=target_wf_dir)
    src_path = os.path.abspath(file_path) if file_path else _resolve_default_input_file(target_wf_dir, resolved_dist)
    source = load_dify_source(src_path)
    return _unpack_loaded_source(
        target_wf_dir,
        source,
        dist_dir=dist_dir,
        include_tools=include_tools,
    )
