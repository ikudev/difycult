"""Inspect, extract, and render Dify LLM and Agent node Dotprompt files and placeholders."""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional

import yaml

from difycult.core.config import (
    BlockDumper,
    extract_user_input_form_vars,
    is_dify_agent_v2_node,
    is_model_config_dsl,
    is_roster_agent_dsl,
    require_workflow_dir,
)
from difycult.llm.agent_eval import (
    agent_max_iterations,
    agent_tool_definitions,
    agent_v2_tool_definitions,
)
from difycult.llm.dotprompt import (
    DotpromptError,
    FrontmatterError,
    agent_model_to_dify_model,
    agent_parameter,
    agent_prompt_ref,
    agent_v2_job_prompt_ref,
    agent_v2_model_to_dify_model,
    dotprompt_model_to_dify,
    extract_template_vars_and_env,
    parse_dotprompt_source,
    render_dotprompt_messages,
    roster_agent_prompt_ref,
)
from difycult.scaffold.unpack import _existing_prompt_map, _slugify, agent_prompt_slug, extract_prompts_in_dsl
from difycult.test.runner import find_template_file

TEMPLATE_REF = re.compile(r"\{\{#([A-Za-z0-9_\-]+)\.([A-Za-z0-9_.\-]+)#\}\}")


def _extract_placeholders(messages: List[Dict[str, Any]], context_cfg: Any) -> List[Dict[str, Any]]:
    """Extract unique {{#root.var#}} placeholders from legacy/inline messages + context selector."""
    raw_refs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    for msg in messages:
        text = msg.get("text") or ""
        for root, var in TEMPLATE_REF.findall(text):
            if (root, var) not in seen:
                seen.add((root, var))
                raw_refs.append((root, var))

    if isinstance(context_cfg, dict) and context_cfg.get("enabled"):
        sel = context_cfg.get("variable_selector")
        if isinstance(sel, list) and len(sel) >= 2:
            pair = (str(sel[0]), str(sel[1]))
            if pair not in seen:
                seen.add(pair)
                raw_refs.append(pair)

    non_env = [(r, v) for r, v in raw_refs if r != "env"]
    var_counts: dict[str, int] = {}
    for _, v in non_env:
        leaf = v.replace(".", "_")
        var_counts[leaf] = var_counts.get(leaf, 0) + 1

    placeholders: List[Dict[str, Any]] = []
    for root, var in raw_refs:
        if root == "env":
            alias = f"env_{var}"
        else:
            leaf = var.replace(".", "_")
            alias = leaf if var_counts.get(leaf, 0) == 1 else f"n{root}_{leaf}"
        placeholders.append(
            {
                "root": root,
                "var": var,
                "selector": f"{root}.{var}",
                "token": f"{{{{#{root}.{var}#}}}}",
                "alias": alias,
                "is_env": root == "env",
            }
        )
    return placeholders


def _inspect_eval_dataset(wf_dir: str, slug: str) -> tuple[str, str, str, int]:
    eval_rel = f"llm_evals/eval_{slug}.yaml"
    eval_path = os.path.join(wf_dir, "llm_evals", f"eval_{slug}.yaml")
    eval_case_count = 0
    if not os.path.isfile(eval_path):
        eval_status = "missing"
    else:
        try:
            with open(eval_path, encoding="utf-8") as ef:
                edoc = yaml.safe_load(ef) or {}
            cases = edoc.get("cases") if isinstance(edoc, dict) else []
            eval_case_count = len(cases) if isinstance(cases, list) else 0
            eval_status = "ready" if eval_case_count > 0 else "empty"
        except Exception:
            eval_status = "invalid"
    return eval_rel, eval_path, eval_status, eval_case_count


def _dotprompt_input_vars(dp_info: Dict[str, Any]) -> List[Dict[str, Any]]:
    input_schema = dp_info.get("input_schema") or {}
    props = input_schema.get("properties") if isinstance(input_schema.get("properties"), dict) else {}
    required = set(str(k) for k in (input_schema.get("required") or []))
    dify_inputs = dp_info.get("dify_inputs") or {}

    ordered_keys: list[str] = []
    for k in list(props.keys()) + list(dify_inputs.keys()) + list(dp_info.get("template_vars") or []):
        if k not in ordered_keys:
            ordered_keys.append(k)

    out: List[Dict[str, Any]] = []
    for alias in ordered_keys:
        selector = dify_inputs.get(alias, alias)
        root, var = selector.split(".", 1) if "." in selector else (selector, selector)
        out.append(
            {
                "root": root,
                "var": var,
                "selector": selector,
                "token": f"{{{{{alias}}}}}",
                "alias": alias,
                "is_env": False,
                "required": (alias in required) if props else True,
            }
        )
    return out


_USER_ROLE_TAG = re.compile(r"""\{\{\s*role\s+["']user["']\s*\}\}""")


def _agent_inline_query_text(node_data: Dict[str, Any]) -> Optional[str]:
    """An Agent node's inline ``query`` as Dify template text (a variable selector becomes ``{{#node.var#}}``)."""
    value = (agent_parameter(node_data, "query") or {}).get("value")
    if isinstance(value, str):
        return None if value.startswith("@file:") else value
    if isinstance(value, list) and len(value) >= 2 and all(isinstance(v, str) for v in value):
        return f"{{{{#{value[0]}.{'.'.join(value[1:])}#}}}}"
    return None


def _inspect_agent_node(wf_dir: str, node: Dict[str, Any], agent_idx: int) -> Dict[str, Any]:
    """Describe an Agent node (instruction/query prompt, model, tools) in the same shape as LLM nodes."""
    data = node.get("data") or {}
    nid = str(node.get("id", ""))
    title = str(data.get("title") or f"agent_{agent_idx}")
    dsl_model = agent_model_to_dify_model((agent_parameter(data, "model") or {}).get("value"))
    rel = agent_prompt_ref(data)

    common: Dict[str, Any] = {
        "node_id": nid,
        "source_kind": "agent_node",
        "title": title,
        "tools": agent_tool_definitions(data),
        "max_iterations": agent_max_iterations(data),
        "structured_output_enabled": False,
        "structured_output_schema": None,
    }

    if rel:
        slug = os.path.splitext(os.path.basename(rel))[0] or agent_prompt_slug(agent_idx, title, nid)
        abs_path = os.path.join(wf_dir, rel.replace("/", os.sep))
        dp_info: Dict[str, Any] = {}
        dp_error: Optional[str] = None
        prompt_source = ""
        missing_files: List[str] = []
        if not os.path.isfile(abs_path):
            prompt_status = "missing_file"
            missing_files.append(rel)
        else:
            with open(abs_path, encoding="utf-8") as pf:
                prompt_source = pf.read()
            try:
                dp_info = parse_dotprompt_source(prompt_source, source_name=rel)
                prompt_status = "extracted"
            except (DotpromptError, FrontmatterError, ValueError, yaml.YAMLError) as exc:
                prompt_status = "invalid"
                dp_error = str(exc)

        eff_model = dict(dsl_model)
        if dp_info:
            eff_model = dotprompt_model_to_dify(
                dp_info.get("model"),
                eff_model,
                dify_provider=dp_info.get("dify_provider"),
                dify_mode=dp_info.get("dify_mode"),
                dp_config=dp_info.get("config"),
            )
        input_vars = _dotprompt_input_vars(dp_info) if dp_info else []
        # A system-only .prompt may leave the query inline in template.yml; render it as the user turn.
        inline_query = None
        parsed = dp_info.get("parsed") if dp_info else None
        query_text = _agent_inline_query_text(data)
        if parsed is not None and query_text is not None and not _USER_ROLE_TAG.search(parsed.template):
            query_placeholders = _extract_placeholders([{"text": query_text}], None)
            inline_query = {"text": query_text, "placeholders": query_placeholders}
            known = {v["alias"] for v in input_vars}
            input_vars = input_vars + [p for p in query_placeholders if not p["is_env"] and p["alias"] not in known]
        eval_rel, eval_path, eval_status, eval_case_count = _inspect_eval_dataset(wf_dir, slug)
        return {
            **common,
            "inline_query": inline_query,
            "slug": slug,
            "prompt_format": "dotprompt",
            "prompt_status": prompt_status,
            "prompt_file": rel,
            "prompt_source": prompt_source,
            "dotprompt": dp_info,
            "dotprompt_error": dp_error,
            "dotprompt_model": dp_info.get("model"),
            "input_schema": dp_info.get("input_schema"),
            "input_default": dp_info.get("input_default"),
            "output_format": dp_info.get("output_format"),
            "missing_files": missing_files,
            "messages": [
                {
                    "role": "dotprompt",
                    "source": f"@file:{rel}",
                    "file_rel": rel,
                    "text": (dp_info.get("parsed").template if dp_info.get("parsed") else prompt_source),
                }
            ],
            "placeholders": input_vars,
            "input_vars": input_vars,
            "model": eff_model,
            "eval_rel_path": eval_rel,
            "eval_path": eval_path,
            "eval_status": eval_status,
            "eval_case_count": eval_case_count,
        }

    slug = agent_prompt_slug(agent_idx, title, nid)
    messages: List[Dict[str, Any]] = []
    instr_value = (agent_parameter(data, "instruction") or {}).get("value")
    if isinstance(instr_value, str):
        messages.append({"role": "system", "source": "inline", "file_rel": None, "text": instr_value})
    query_text = _agent_inline_query_text(data)
    if query_text is not None:
        messages.append({"role": "user", "source": "inline", "file_rel": None, "text": query_text})
    placeholders = _extract_placeholders(messages, None)
    eval_rel, eval_path, eval_status, eval_case_count = _inspect_eval_dataset(wf_dir, slug)
    return {
        **common,
        "slug": slug,
        "prompt_format": "inline",
        "prompt_status": "inline",
        "prompt_file": None,
        "prompt_source": None,
        "dotprompt": {},
        "dotprompt_error": None,
        "dotprompt_model": None,
        "input_schema": None,
        "input_default": None,
        "output_format": None,
        "missing_files": [],
        "messages": messages,
        "placeholders": placeholders,
        "input_vars": [p for p in placeholders if not p["is_env"]],
        "model": dsl_model,
        "eval_rel_path": eval_rel,
        "eval_path": eval_path,
        "eval_status": eval_status,
        "eval_case_count": eval_case_count,
    }


def _agent_package_skills_meta(wf_dir: str, agent_package: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not isinstance(agent_package, dict):
        return []
    soul = agent_package.get("soul") if isinstance(agent_package.get("soul"), dict) else {}
    out: List[Dict[str, Any]] = []
    for scope, entries, key in (
        ("agent_config", soul.get("config_skills") or [], "file_id"),
        ("workspace", agent_package.get("workspace_skills") or [], "source"),
    ):
        for entry in entries:
            if not isinstance(entry, dict) or not entry.get("name"):
                continue
            ref = entry.get(key)
            rel_dir = ref[len("@dir:"):].strip() if isinstance(ref, str) and ref.startswith("@dir:") else None
            abs_dir = os.path.join(wf_dir, rel_dir.replace("/", os.sep)) if rel_dir else None
            out.append(
                {
                    "name": str(entry["name"]),
                    "scope": scope,
                    "skill_rel_path": rel_dir,
                    "skill_dir": abs_dir,
                }
            )
    return out


def _inspect_roster_agent_dsl(wf_dir: str, dsl: Dict[str, Any]) -> List[Dict[str, Any]]:
    agent_meta = dsl.get("agent") if isinstance(dsl.get("agent"), dict) else {}
    pkg_ref = str(agent_meta.get("package_ref") or "agent_1")
    pkg = (dsl.get("agent_packages") or {}).get(pkg_ref)
    if not isinstance(pkg, dict):
        return []
    app_block = dsl.get("app") or {}
    title = str(app_block.get("name") or (pkg.get("metadata") or {}).get("name") or "Roster Agent").strip()
    soul = pkg.get("soul") if isinstance(pkg.get("soul"), dict) else {}
    dsl_model = agent_v2_model_to_dify_model(soul.get("model"))
    rel = roster_agent_prompt_ref(pkg)
    tools = agent_v2_tool_definitions(pkg)
    skills = _agent_package_skills_meta(wf_dir, pkg)

    if rel:
        slug = os.path.splitext(os.path.basename(rel))[0] or "agent"
        abs_path = os.path.join(wf_dir, rel.replace("/", os.sep))
        dp_info: Dict[str, Any] = {}
        dp_error: Optional[str] = None
        prompt_source = ""
        missing_files: List[str] = []
        if not os.path.isfile(abs_path):
            prompt_status = "missing_file"
            missing_files.append(rel)
        else:
            with open(abs_path, encoding="utf-8") as pf:
                prompt_source = pf.read()
            try:
                dp_info = parse_dotprompt_source(prompt_source, source_name=rel)
                prompt_status = "extracted"
            except (DotpromptError, FrontmatterError, ValueError, yaml.YAMLError) as exc:
                prompt_status = "invalid"
                dp_error = str(exc)

        eff_model = dict(dsl_model)
        if dp_info:
            eff_model = dotprompt_model_to_dify(
                dp_info.get("model"),
                eff_model,
                dify_provider=dp_info.get("dify_provider"),
                dify_mode=dp_info.get("dify_mode"),
                dp_config=dp_info.get("config"),
            )
        input_vars = _dotprompt_input_vars(dp_info) if dp_info else []
        eval_rel, eval_path, eval_status, eval_case_count = _inspect_eval_dataset(wf_dir, slug)
        return [
            {
                "node_id": pkg_ref,
                "source_kind": "roster_agent",
                "package_ref": pkg_ref,
                "app_mode": "agent",
                "title": title,
                "slug": slug,
                "tools": tools,
                "skills": skills,
                "max_iterations": None,
                "prompt_format": "dotprompt",
                "prompt_status": prompt_status,
                "prompt_file": rel,
                "prompt_source": prompt_source,
                "dotprompt": dp_info,
                "dotprompt_error": dp_error,
                "dotprompt_model": dp_info.get("model"),
                "input_schema": dp_info.get("input_schema"),
                "input_default": dp_info.get("input_default"),
                "output_format": dp_info.get("output_format"),
                "missing_files": missing_files,
                "messages": [
                    {
                        "role": "dotprompt",
                        "source": f"@file:{rel}",
                        "file_rel": rel,
                        "text": (dp_info.get("parsed").template if dp_info.get("parsed") else prompt_source),
                    }
                ],
                "placeholders": input_vars,
                "input_vars": input_vars,
                "model": eff_model,
                "structured_output_enabled": False,
                "structured_output_schema": None,
                "eval_rel_path": eval_rel,
                "eval_path": eval_path,
                "eval_status": eval_status,
                "eval_case_count": eval_case_count,
            }
        ]

    sys_text = str(((soul.get("prompt") or {}).get("system_prompt")) or "")
    slug = "agent"
    eval_rel, eval_path, eval_status, eval_case_count = _inspect_eval_dataset(wf_dir, slug)
    return [
        {
            "node_id": pkg_ref,
            "source_kind": "roster_agent",
            "package_ref": pkg_ref,
            "app_mode": "agent",
            "title": title,
            "slug": slug,
            "tools": tools,
            "skills": skills,
            "max_iterations": None,
            "prompt_format": "inline",
            "prompt_status": "inline",
            "prompt_file": None,
            "prompt_source": None,
            "dotprompt": {},
            "dotprompt_error": None,
            "dotprompt_model": None,
            "input_schema": None,
            "input_default": None,
            "output_format": None,
            "missing_files": [],
            "messages": [{"role": "system", "source": "inline", "file_rel": None, "text": sys_text}],
            "placeholders": [],
            "input_vars": [],
            "model": dsl_model,
            "structured_output_enabled": False,
            "structured_output_schema": None,
            "eval_rel_path": eval_rel,
            "eval_path": eval_path,
            "eval_status": eval_status,
            "eval_case_count": eval_case_count,
        }
    ]


def _inspect_agent_v2_node(
    wf_dir: str,
    node: Dict[str, Any],
    agent_idx: int,
    agent_packages: Dict[str, Any],
) -> Dict[str, Any]:
    data = node.get("data") or {}
    nid = str(node.get("id", ""))
    title = str(data.get("title") or f"agent_{agent_idx}")
    binding = data.get("agent_binding") if isinstance(data.get("agent_binding"), dict) else {}
    pkg_ref = binding.get("package_ref") if isinstance(binding.get("package_ref"), str) else None
    pkg = agent_packages.get(pkg_ref) if (pkg_ref and isinstance(agent_packages.get(pkg_ref), dict)) else None
    soul = (pkg.get("soul") if isinstance(pkg.get("soul"), dict) else {}) if pkg else {}
    dsl_model = agent_v2_model_to_dify_model(soul.get("model"))
    tools = agent_v2_tool_definitions(pkg)
    skills = _agent_package_skills_meta(wf_dir, pkg)

    sys_ref = roster_agent_prompt_ref(pkg) if pkg else None
    job_ref = agent_v2_job_prompt_ref(data)
    rel = job_ref or sys_ref
    job = data.get("agent_job") if isinstance(data.get("agent_job"), dict) else {}
    wf_prompt = job.get("workflow_prompt") if isinstance(job.get("workflow_prompt"), str) else None

    common: Dict[str, Any] = {
        "node_id": nid,
        "source_kind": "agent_v2_node",
        "package_ref": pkg_ref,
        "title": title,
        "tools": tools,
        "skills": skills,
        "max_iterations": None,
        "structured_output_enabled": False,
        "structured_output_schema": None,
    }

    if rel:
        slug = os.path.splitext(os.path.basename(rel))[0] or agent_prompt_slug(agent_idx, title, nid)
        abs_path = os.path.join(wf_dir, rel.replace("/", os.sep))
        dp_info: Dict[str, Any] = {}
        dp_error: Optional[str] = None
        prompt_source = ""
        missing_files: List[str] = []
        if not os.path.isfile(abs_path):
            prompt_status = "missing_file"
            missing_files.append(rel)
        else:
            with open(abs_path, encoding="utf-8") as pf:
                prompt_source = pf.read()
            try:
                dp_info = parse_dotprompt_source(prompt_source, source_name=rel)
                prompt_status = "extracted"
            except (DotpromptError, FrontmatterError, ValueError, yaml.YAMLError) as exc:
                prompt_status = "invalid"
                dp_error = str(exc)

        eff_model = dict(dsl_model)
        if dp_info:
            eff_model = dotprompt_model_to_dify(
                dp_info.get("model"),
                eff_model,
                dify_provider=dp_info.get("dify_provider"),
                dify_mode=dp_info.get("dify_mode"),
                dp_config=dp_info.get("config"),
            )
        input_vars = _dotprompt_input_vars(dp_info) if dp_info else []
        separate_system_prompt: Optional[Dict[str, Any]] = None
        if job_ref:
            if sys_ref and sys_ref != job_ref:
                sys_abs = os.path.join(wf_dir, sys_ref.replace("/", os.sep))
                if not os.path.isfile(sys_abs):
                    missing_files.append(sys_ref)
                    if prompt_status == "extracted":
                        prompt_status = "missing_file"
                else:
                    with open(sys_abs, encoding="utf-8") as sf:
                        sys_source = sf.read()
                    sys_dp_error: Optional[str] = None
                    sys_dp_info: Dict[str, Any] = {}
                    try:
                        sys_dp_info = parse_dotprompt_source(sys_source, source_name=sys_ref)
                    except (DotpromptError, FrontmatterError, ValueError, yaml.YAMLError) as exc:
                        sys_dp_error = str(exc)
                        if not dp_error:
                            dp_error = sys_dp_error
                        prompt_status = "invalid"
                    separate_system_prompt = {
                        "format": "dotprompt",
                        "file_rel": sys_ref,
                        "source": sys_source,
                        "error": sys_dp_error,
                    }
                    if sys_dp_info:
                        known = {v["alias"] for v in input_vars}
                        sys_vars = _dotprompt_input_vars(sys_dp_info)
                        input_vars = [v for v in sys_vars if v["alias"] not in known] + input_vars
            elif not sys_ref:
                raw_sys = ((soul.get("prompt") or {}).get("system_prompt")) if isinstance(soul.get("prompt"), dict) else None
                if isinstance(raw_sys, str) and raw_sys:
                    sys_phs = _extract_placeholders([{"text": raw_sys}], None)
                    separate_system_prompt = {
                        "format": "inline",
                        "text": raw_sys,
                        "placeholders": sys_phs,
                    }
                    known = {v["alias"] for v in input_vars}
                    input_vars = [p for p in sys_phs if not p["is_env"] and p["alias"] not in known] + input_vars

        inline_query = None
        parsed = dp_info.get("parsed") if dp_info else None
        if parsed is not None and wf_prompt and not wf_prompt.startswith("@file:") and not _USER_ROLE_TAG.search(parsed.template):
            q_phs = _extract_placeholders([{"text": wf_prompt}], None)
            inline_query = {"text": wf_prompt, "placeholders": q_phs}
            known = {v["alias"] for v in input_vars}
            input_vars = input_vars + [p for p in q_phs if not p["is_env"] and p["alias"] not in known]

        eval_rel, eval_path, eval_status, eval_case_count = _inspect_eval_dataset(wf_dir, slug)
        return {
            **common,
            "inline_query": inline_query,
            "separate_system_prompt": separate_system_prompt,
            "slug": slug,
            "prompt_format": "dotprompt",
            "prompt_status": prompt_status,
            "prompt_file": rel,
            "prompt_source": prompt_source,
            "dotprompt": dp_info,
            "dotprompt_error": dp_error,
            "dotprompt_model": dp_info.get("model"),
            "input_schema": dp_info.get("input_schema"),
            "input_default": dp_info.get("input_default"),
            "output_format": dp_info.get("output_format"),
            "missing_files": missing_files,
            "messages": [
                {
                    "role": "dotprompt",
                    "source": f"@file:{rel}",
                    "file_rel": rel,
                    "text": (dp_info.get("parsed").template if dp_info.get("parsed") else prompt_source),
                }
            ],
            "placeholders": input_vars,
            "input_vars": input_vars,
            "model": eff_model,
            "eval_rel_path": eval_rel,
            "eval_path": eval_path,
            "eval_status": eval_status,
            "eval_case_count": eval_case_count,
        }

    slug = agent_prompt_slug(agent_idx, title, nid)
    messages: List[Dict[str, Any]] = []
    sys_text = str(((soul.get("prompt") or {}).get("system_prompt")) or "")
    if sys_text:
        messages.append({"role": "system", "source": "inline", "file_rel": None, "text": sys_text})
    if wf_prompt:
        messages.append({"role": "user", "source": "inline", "file_rel": None, "text": wf_prompt})
    placeholders = _extract_placeholders(messages, None)
    eval_rel, eval_path, eval_status, eval_case_count = _inspect_eval_dataset(wf_dir, slug)
    return {
        **common,
        "slug": slug,
        "prompt_format": "inline",
        "prompt_status": "inline",
        "prompt_file": None,
        "prompt_source": None,
        "dotprompt": {},
        "dotprompt_error": None,
        "dotprompt_model": None,
        "input_schema": None,
        "input_default": None,
        "output_format": None,
        "missing_files": [],
        "messages": messages,
        "placeholders": placeholders,
        "input_vars": [p for p in placeholders if not p["is_env"]],
        "model": dsl_model,
        "eval_rel_path": eval_rel,
        "eval_path": eval_path,
        "eval_status": eval_status,
        "eval_case_count": eval_case_count,
    }


def inspect_llm_nodes(workflow_dir: Optional[str] = None) -> List[Dict[str, Any]]:
    """Inspect all Dify LLM and Agent nodes in template.yml, their Dotprompt/prompt files, and eval datasets."""
    wf_dir = require_workflow_dir(workflow_dir)
    template_path = find_template_file(wf_dir)
    with open(template_path, encoding="utf-8") as f:
        dsl = yaml.safe_load(f) or {}

    if is_roster_agent_dsl(dsl):
        return _inspect_roster_agent_dsl(wf_dir, dsl)

    if is_model_config_dsl(dsl) and isinstance(dsl.get("model_config"), dict):
        mc = dsl["model_config"]
        app_block = dsl.get("app") or {}
        app_mode = str(app_block.get("mode") or "chat").strip().lower()
        title = str(app_block.get("name") or "").strip() or "Pre-Prompt"
        pre = mc.get("pre_prompt")
        dsl_model = mc.get("model") if isinstance(mc.get("model"), dict) else {}

        if isinstance(pre, str) and pre.startswith("@file:"):
            rel = pre[len("@file:"):].strip()
            slug = os.path.splitext(os.path.basename(rel))[0] or "pre_prompt"
            abs_path = os.path.join(wf_dir, rel.replace("/", os.sep))

            dp_info: Dict[str, Any] = {}
            dp_error: Optional[str] = None
            prompt_source = ""
            missing_files: List[str] = []

            if not os.path.isfile(abs_path):
                prompt_status = "missing_file"
                missing_files.append(rel)
            else:
                with open(abs_path, encoding="utf-8") as pf:
                    prompt_source = pf.read()
                try:
                    dp_info = parse_dotprompt_source(prompt_source, source_name=rel)
                    prompt_status = "extracted"
                except (DotpromptError, FrontmatterError, ValueError, yaml.YAMLError) as exc:
                    prompt_status = "invalid"
                    dp_error = str(exc)

            eff_model = dict(dsl_model)
            if dp_info:
                eff_model = dotprompt_model_to_dify(
                    dp_info.get("model"),
                    eff_model,
                    dify_provider=dp_info.get("dify_provider"),
                    dify_mode=dp_info.get("dify_mode"),
                    dp_config=dp_info.get("config"),
                )

            input_vars = _dotprompt_input_vars(dp_info) if dp_info else []
            eval_rel, eval_path, eval_status, eval_case_count = _inspect_eval_dataset(wf_dir, slug)
            return [
                {
                    "node_id": "model_config",
                    "source_kind": "model_config",
                    "app_mode": app_mode,
                    "title": title,
                    "slug": slug,
                    "prompt_format": "dotprompt",
                    "prompt_status": prompt_status,
                    "prompt_file": rel,
                    "prompt_source": prompt_source,
                    "dotprompt": dp_info,
                    "dotprompt_error": dp_error,
                    "dotprompt_model": dp_info.get("model"),
                    "input_schema": dp_info.get("input_schema"),
                    "input_default": dp_info.get("input_default"),
                    "output_format": dp_info.get("output_format"),
                    "missing_files": missing_files,
                    "messages": [
                        {
                            "role": "dotprompt",
                            "source": pre,
                            "file_rel": rel,
                            "text": (dp_info.get("parsed").template if dp_info.get("parsed") else prompt_source),
                        }
                    ],
                    "placeholders": input_vars,
                    "input_vars": input_vars,
                    "model": eff_model,
                    "structured_output_enabled": False,
                    "structured_output_schema": None,
                    "eval_rel_path": eval_rel,
                    "eval_path": eval_path,
                    "eval_status": eval_status,
                    "eval_case_count": eval_case_count,
                }
            ]

        pre_text = str(pre) if isinstance(pre, str) else ""
        slug = "pre_prompt"
        role = "system" if app_mode in ("chat", "agent-chat") else "user"
        placeholders: List[Dict[str, Any]] = []
        seen_aliases: set[str] = set()
        for fv in extract_user_input_form_vars(mc):
            var_name = str(fv.get("variable") or "")
            if var_name and var_name not in seen_aliases:
                seen_aliases.add(var_name)
                placeholders.append(
                    {
                        "root": var_name,
                        "var": var_name,
                        "selector": var_name,
                        "token": f"{{{{{var_name}}}}}",
                        "alias": var_name,
                        "is_env": False,
                    }
                )
        tvars, _, _ = extract_template_vars_and_env(pre_text.replace("{{#context#}}", ""))
        for tvar in tvars:
            if tvar not in seen_aliases:
                seen_aliases.add(tvar)
                placeholders.append(
                    {
                        "root": tvar,
                        "var": tvar,
                        "selector": tvar,
                        "token": f"{{{{{tvar}}}}}",
                        "alias": tvar,
                        "is_env": False,
                    }
                )
        eval_rel, eval_path, eval_status, eval_case_count = _inspect_eval_dataset(wf_dir, slug)
        return [
            {
                "node_id": "model_config",
                "source_kind": "model_config",
                "app_mode": app_mode,
                "title": title,
                "slug": slug,
                "prompt_format": "inline",
                "prompt_status": "inline",
                "prompt_file": None,
                "prompt_source": None,
                "dotprompt": {},
                "dotprompt_error": None,
                "dotprompt_model": None,
                "input_schema": None,
                "input_default": None,
                "output_format": None,
                "missing_files": [],
                "messages": [{"role": role, "source": "inline", "file_rel": None, "text": pre_text}],
                "placeholders": placeholders,
                "input_vars": list(placeholders),
                "model": dsl_model,
                "structured_output_enabled": False,
                "structured_output_schema": None,
                "eval_rel_path": eval_rel,
                "eval_path": eval_path,
                "eval_status": eval_status,
                "eval_case_count": eval_case_count,
            }
        ]

    nodes_raw = ((dsl.get("workflow") or {}).get("graph") or {}).get("nodes") or []
    agent_packages = dsl.get("agent_packages") if isinstance(dsl.get("agent_packages"), dict) else {}
    results: List[Dict[str, Any]] = []
    llm_idx = 0
    agent_idx = 0

    for node in nodes_raw:
        if not isinstance(node, dict):
            continue
        data = node.get("data") or {}
        if data.get("type") == "agent":
            agent_idx += 1
            if is_dify_agent_v2_node(data):
                results.append(_inspect_agent_v2_node(wf_dir, node, agent_idx, agent_packages))
            else:
                results.append(_inspect_agent_node(wf_dir, node, agent_idx))
            continue
        if data.get("type") != "llm":
            continue
        llm_idx += 1
        nid = str(node.get("id", ""))
        title = str(data.get("title") or f"llm_{llm_idx}")
        pt = data.get("prompt_template")
        dsl_model = data.get("model") if isinstance(data.get("model"), dict) else {}
        structured_enabled = bool(data.get("structured_output_enabled"))
        structured_schema = ((data.get("structured_output") or {}).get("schema")) if structured_enabled else None

        if isinstance(pt, str) and pt.startswith("@file:"):
            rel = pt[len("@file:"):].strip()
            slug = os.path.splitext(os.path.basename(rel))[0] or f"l{llm_idx}_{_slugify(title, nid)}"
            abs_path = os.path.join(wf_dir, rel.replace("/", os.sep))

            dp_info: Dict[str, Any] = {}
            dp_error: Optional[str] = None
            prompt_source = ""
            missing_files: List[str] = []

            if not os.path.isfile(abs_path):
                prompt_status = "missing_file"
                missing_files.append(rel)
            else:
                with open(abs_path, encoding="utf-8") as pf:
                    prompt_source = pf.read()
                try:
                    dp_info = parse_dotprompt_source(prompt_source, source_name=rel)
                    prompt_status = "extracted"
                except (DotpromptError, FrontmatterError, ValueError, yaml.YAMLError) as exc:
                    prompt_status = "invalid"
                    dp_error = str(exc)

            eff_model = dict(dsl_model)
            if dp_info:
                eff_model = dotprompt_model_to_dify(
                    dp_info.get("model"),
                    eff_model,
                    dify_provider=dp_info.get("dify_provider"),
                    dify_mode=dp_info.get("dify_mode"),
                    dp_config=dp_info.get("config"),
                )
                out_fmt = dp_info.get("output_format")
                out_schema = dp_info.get("output_schema")
                if isinstance(out_schema, dict) and out_fmt in (None, "json"):
                    structured_enabled = True
                    structured_schema = out_schema
                elif out_fmt == "text":
                    structured_enabled = False
                    structured_schema = None

            input_vars = _dotprompt_input_vars(dp_info) if dp_info else []
            eval_rel, eval_path, eval_status, eval_case_count = _inspect_eval_dataset(wf_dir, slug)

            results.append(
                {
                    "node_id": nid,
                    "title": title,
                    "slug": slug,
                    "prompt_format": "dotprompt",
                    "prompt_status": prompt_status,
                    "prompt_file": rel,
                    "prompt_source": prompt_source,
                    "dotprompt": dp_info,
                    "dotprompt_error": dp_error,
                    "dotprompt_model": dp_info.get("model"),
                    "input_schema": dp_info.get("input_schema"),
                    "input_default": dp_info.get("input_default"),
                    "output_format": dp_info.get("output_format") or ("json" if structured_enabled else None),
                    "missing_files": missing_files,
                    "messages": [
                        {
                            "role": "dotprompt",
                            "source": pt,
                            "file_rel": rel,
                            "text": (dp_info.get("parsed").template if dp_info.get("parsed") else prompt_source),
                        }
                    ],
                    "placeholders": input_vars,
                    "input_vars": input_vars,
                    "model": eff_model,
                    "structured_output_enabled": structured_enabled,
                    "structured_output_schema": structured_schema,
                    "eval_rel_path": eval_rel,
                    "eval_path": eval_path,
                    "eval_status": eval_status,
                    "eval_case_count": eval_case_count,
                }
            )
            continue

        raw_messages = pt if isinstance(pt, list) else ([pt] if isinstance(pt, dict) else [])
        slug = None
        messages: List[Dict[str, Any]] = []
        extracted_count = 0
        inline_count = 0
        missing_files = []

        for msg in raw_messages:
            if not isinstance(msg, dict):
                continue
            role = str(msg.get("role") or "user")
            raw_text = msg.get("text")
            if isinstance(raw_text, str) and raw_text.startswith("@file:"):
                rel = raw_text[len("@file:"):].strip()
                if slug is None and rel.startswith("prompts/"):
                    parts = rel.split("/")
                    if len(parts) >= 3 and parts[1]:
                        slug = parts[1]
                abs_path = os.path.join(wf_dir, rel.replace("/", os.sep))
                if os.path.isfile(abs_path):
                    with open(abs_path, encoding="utf-8") as pf:
                        rendered = pf.read().rstrip("\n")
                    extracted_count += 1
                else:
                    rendered = ""
                    missing_files.append(rel)
                messages.append(
                    {
                        "role": role,
                        "source": raw_text,
                        "file_rel": rel,
                        "text": rendered,
                    }
                )
            else:
                text_str = str(raw_text) if raw_text is not None else ""
                if text_str.strip():
                    inline_count += 1
                messages.append(
                    {
                        "role": role,
                        "source": "inline",
                        "file_rel": None,
                        "text": text_str,
                    }
                )

        if slug is None:
            slug = f"l{llm_idx}_{_slugify(title, nid)}"

        if missing_files:
            prompt_status = "missing_file"
        elif extracted_count > 0 and inline_count == 0:
            prompt_status = "extracted"
        elif extracted_count > 0:
            prompt_status = "partial"
        else:
            prompt_status = "inline"

        prompt_format = "legacy_md" if extracted_count > 0 else "inline"
        placeholders = _extract_placeholders(messages, data.get("context"))
        input_vars = [p for p in placeholders if not p["is_env"]]
        eval_rel, eval_path, eval_status, eval_case_count = _inspect_eval_dataset(wf_dir, slug)

        results.append(
            {
                "node_id": nid,
                "title": title,
                "slug": slug,
                "prompt_format": prompt_format,
                "prompt_status": prompt_status,
                "prompt_file": None,
                "prompt_source": None,
                "dotprompt": {},
                "dotprompt_error": None,
                "dotprompt_model": None,
                "input_schema": None,
                "input_default": None,
                "output_format": "json" if structured_enabled else None,
                "missing_files": missing_files,
                "messages": messages,
                "placeholders": placeholders,
                "input_vars": input_vars,
                "model": dsl_model,
                "structured_output_enabled": structured_enabled,
                "structured_output_schema": structured_schema,
                "eval_rel_path": eval_rel,
                "eval_path": eval_path,
                "eval_status": eval_status,
                "eval_case_count": eval_case_count,
            }
        )

    return results


def match_llm_nodes(nodes: List[Dict[str, Any]], selectors: List[str]) -> List[Dict[str, Any]]:
    """Resolve user selectors (slug, node ID, or case-insensitive title) to LLM/Agent node dicts."""
    matched: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()
    for raw in selectors:
        sel = raw.strip()
        hits = [
            n
            for n in nodes
            if sel in (n["slug"], n["node_id"]) or sel.lower() == n["title"].lower()
        ]
        if not hits:
            available = ", ".join(f"{n['slug']} ({n['title']})" for n in nodes) or "(none)"
            raise ValueError(f"No LLM or Agent node matches '{raw}'. Available: {available}")
        for hit in hits:
            if hit["node_id"] not in seen_ids:
                seen_ids.add(hit["node_id"])
                matched.append(hit)
    return matched


def extract_llm_prompts(
    workflow_dir: Optional[str] = None,
    *,
    nodes: Optional[List[str]] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Extract inline or legacy LLM and Agent node prompts in template.yml into `prompts/<slug>.prompt` files."""
    wf_dir = require_workflow_dir(workflow_dir)
    template_path = find_template_file(wf_dir)
    all_llm = inspect_llm_nodes(wf_dir)
    if not all_llm:
        raise ValueError(f"No LLM or Agent nodes found in {wf_dir}")

    only_ids: Optional[set[str]] = None
    if nodes:
        selected = match_llm_nodes(all_llm, nodes)
        only_ids = {n["node_id"] for n in selected}

    with open(template_path, encoding="utf-8") as f:
        dsl = yaml.safe_load(f) or {}

    if dry_run:
        planned: list[str] = []
        for n in all_llm:
            if only_ids is not None and n["node_id"] not in only_ids:
                continue
            if n.get("prompt_format") != "dotprompt":
                planned.append(f"prompts/{n['slug']}.prompt")
        print(f"[eval extract] Dry run: would extract {len(planned)} Dotprompt file(s).")
        return {"extracted_nodes": 0, "written_files": planned, "dry_run": True}

    existing_prompts = _existing_prompt_map(template_path)
    extracted_nodes, written_files = extract_prompts_in_dsl(
        wf_dir,
        dsl,
        existing_prompt_map=existing_prompts,
        only_node_ids=only_ids,
        migrate_legacy=True,
    )
    if written_files:
        with open(template_path, "w", encoding="utf-8") as f:
            yaml.dump(dsl, f, Dumper=BlockDumper, allow_unicode=True, sort_keys=False, width=120)
        print(f"[eval extract] Extracted {len(written_files)} Dotprompt file(s) across {extracted_nodes} node(s).")
    else:
        print("[eval extract] All selected LLM/Agent prompts are already extracted as Dotprompt files.")

    return {"extracted_nodes": extracted_nodes, "written_files": written_files, "dry_run": False}


def _resolve_placeholders(
    node_info: Dict[str, Any],
    placeholders: List[Dict[str, Any]],
    input_map: Dict[str, Any],
) -> Dict[str, str]:
    """Map each ``{{#root.var#}}`` placeholder token to its value from ``input_map`` (or the environment)."""
    lookup: Dict[str, str] = {}
    missing: List[str] = []
    for ph in placeholders:
        if ph["is_env"]:
            lookup[ph["token"]] = os.environ.get(ph["var"], "")
            continue
        selector = ph["selector"]
        alias = ph["alias"]
        if selector in input_map:
            val = input_map[selector]
        elif alias in input_map:
            val = input_map[alias]
        elif len(node_info.get("input_vars") or []) == 1 and len(input_map) == 1:
            val = next(iter(input_map.values()))
        else:
            missing.append(f"{alias} ({selector})")
            continue
        lookup[ph["token"]] = "" if val is None else str(val)
    if missing:
        kind = "Agent" if node_info.get("source_kind") in ("agent_node", "agent_v2_node", "roster_agent") else "LLM"
        raise ValueError(f"Missing input(s) for {kind} node '{node_info['title']}': {', '.join(missing)}")
    return lookup


def render_llm_messages(node_info: Dict[str, Any], inputs: Any) -> List[Dict[str, str]]:
    """Render a node's Dotprompt or legacy/inline prompt messages using ``inputs``."""
    if node_info.get("missing_files"):
        raise FileNotFoundError(
            f"Missing prompt file(s) for [{node_info['node_id']}] '{node_info['title']}': "
            f"{', '.join(node_info['missing_files'])}"
        )

    if node_info.get("prompt_format") == "dotprompt":
        if node_info.get("dotprompt_error"):
            raise ValueError(
                f"Invalid Dotprompt file '{node_info.get('prompt_file')}': {node_info['dotprompt_error']}"
            )
        rendered = render_dotprompt_messages(
            node_info["prompt_source"],
            inputs,
            source_name=node_info.get("prompt_file"),
        )
        sep_sys = node_info.get("separate_system_prompt")
        if isinstance(sep_sys, dict):
            if sep_sys.get("format") == "dotprompt":
                if sep_sys.get("error"):
                    raise ValueError(
                        f"Invalid Dotprompt file '{sep_sys.get('file_rel')}': {sep_sys['error']}"
                    )
                sys_msgs = render_dotprompt_messages(
                    sep_sys["source"],
                    inputs,
                    source_name=sep_sys.get("file_rel"),
                )
                rendered = sys_msgs + rendered
            elif sep_sys.get("format") == "inline":
                input_map = inputs if isinstance(inputs, dict) else {"input": inputs}
                lookup = _resolve_placeholders(node_info, sep_sys.get("placeholders") or [], input_map)
                text = sep_sys["text"]
                for token, val in lookup.items():
                    text = text.replace(token, val)
                rendered = [{"role": "system", "text": text}] + rendered
        inline_query = node_info.get("inline_query")
        if inline_query:
            input_map = inputs if isinstance(inputs, dict) else {"input": inputs}
            lookup = _resolve_placeholders(node_info, inline_query["placeholders"], input_map)
            text = inline_query["text"]
            for token, val in lookup.items():
                text = text.replace(token, val)
            rendered.append({"role": "user", "text": text})
        if (
            (
                (node_info.get("source_kind") == "model_config" and node_info.get("app_mode") in ("chat", "agent-chat"))
                or node_info.get("source_kind") == "roster_agent"
            )
            and isinstance(inputs, dict)
            and "query" in inputs
            and not any(m.get("role") == "user" for m in rendered)
        ):
            rendered.append({"role": "user", "text": str(inputs["query"])})
        return rendered

    input_map: Dict[str, Any] = inputs if isinstance(inputs, dict) else {"input": inputs}
    lookup = _resolve_placeholders(node_info, node_info.get("placeholders") or [], input_map)

    rendered: List[Dict[str, str]] = []
    for msg in node_info.get("messages") or []:
        text = msg.get("text") or ""
        for token, val in lookup.items():
            text = text.replace(token, val)
        rendered.append({"role": msg.get("role", "user"), "text": text})
    if (
        (
            (node_info.get("source_kind") == "model_config" and node_info.get("app_mode") in ("chat", "agent-chat"))
            or node_info.get("source_kind") == "roster_agent"
        )
        and "query" in input_map
        and not any(m.get("role") == "user" for m in rendered)
    ):
        rendered.append({"role": "user", "text": str(input_map["query"])})
    return rendered
