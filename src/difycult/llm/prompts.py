"""Inspect, extract, and render Dify LLM node prompts and placeholders."""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional

import yaml

from difycult.core.config import BlockDumper, require_workflow_dir
from difycult.scaffold.unpack import _existing_prompt_map, _slugify, extract_prompts_in_dsl
from difycult.test.runner import find_template_file

TEMPLATE_REF = re.compile(r"\{\{#([A-Za-z0-9_\-]+)\.([A-Za-z0-9_.\-]+)#\}\}")


def _extract_placeholders(messages: List[Dict[str, Any]], context_cfg: Any) -> List[Dict[str, Any]]:
    """Extract unique {{#root.var#}} placeholders from rendered messages + context selector."""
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


def inspect_llm_nodes(workflow_dir: Optional[str] = None) -> List[Dict[str, Any]]:
    """Inspect all Dify LLM nodes in template.yml, their prompt files, and eval datasets."""
    wf_dir = require_workflow_dir(workflow_dir)
    template_path = find_template_file(wf_dir)
    with open(template_path, encoding="utf-8") as f:
        dsl = yaml.safe_load(f) or {}

    nodes_raw = ((dsl.get("workflow") or {}).get("graph") or {}).get("nodes") or []
    results: List[Dict[str, Any]] = []
    llm_idx = 0

    for node in nodes_raw:
        if not isinstance(node, dict):
            continue
        data = node.get("data") or {}
        if data.get("type") != "llm":
            continue
        llm_idx += 1
        nid = str(node.get("id", ""))
        title = str(data.get("title") or f"llm_{llm_idx}")

        pt = data.get("prompt_template")
        raw_messages = pt if isinstance(pt, list) else ([pt] if isinstance(pt, dict) else [])

        slug = None
        messages: List[Dict[str, Any]] = []
        extracted_count = 0
        inline_count = 0
        missing_files: List[str] = []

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

        placeholders = _extract_placeholders(messages, data.get("context"))
        input_vars = [p for p in placeholders if not p["is_env"]]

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

        structured_enabled = bool(data.get("structured_output_enabled"))
        structured_schema = ((data.get("structured_output") or {}).get("schema")) if structured_enabled else None

        results.append(
            {
                "node_id": nid,
                "title": title,
                "slug": slug,
                "prompt_status": prompt_status,
                "missing_files": missing_files,
                "messages": messages,
                "placeholders": placeholders,
                "input_vars": input_vars,
                "model": data.get("model") or {},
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
    """Resolve user selectors (slug, node ID, or case-insensitive title) to LLM node dicts."""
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
            raise ValueError(f"No LLM node matches '{raw}'. Available: {available}")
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
    """Extract inline LLM prompts in template.yml into prompts/<slug>/<role>.md files."""
    wf_dir = require_workflow_dir(workflow_dir)
    template_path = find_template_file(wf_dir)
    all_llm = inspect_llm_nodes(wf_dir)
    if not all_llm:
        raise ValueError(f"No LLM nodes found in {wf_dir}")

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
            for idx, msg in enumerate(n["messages"], start=1):
                if msg["source"] == "inline":
                    role = re.sub(r"[^a-zA-Z0-9_]+", "_", msg["role"]).strip("_").lower() or f"msg_{idx}"
                    planned.append(f"prompts/{n['slug']}/{role}.md")
        print(f"[llm extract] Dry run: would extract {len(planned)} prompt file(s).")
        return {"extracted_nodes": 0, "written_files": planned, "dry_run": True}

    existing_prompts = _existing_prompt_map(template_path)
    extracted_nodes, written_files = extract_prompts_in_dsl(
        wf_dir,
        dsl,
        existing_prompt_map=existing_prompts,
        only_node_ids=only_ids,
    )
    if written_files:
        with open(template_path, "w", encoding="utf-8") as f:
            yaml.dump(dsl, f, Dumper=BlockDumper, allow_unicode=True, sort_keys=False, width=120)
        print(f"[llm extract] Extracted {len(written_files)} prompt file(s) across {extracted_nodes} node(s).")
    else:
        print("[llm extract] All selected LLM prompts are already extracted.")

    return {"extracted_nodes": extracted_nodes, "written_files": written_files, "dry_run": False}


def render_llm_messages(node_info: Dict[str, Any], inputs: Any) -> List[Dict[str, str]]:
    """Substitute {{#root.var#}} placeholders in an LLM node's messages using ``inputs``."""
    if node_info.get("missing_files"):
        raise FileNotFoundError(
            f"Missing prompt file(s) for [{node_info['node_id']}] '{node_info['title']}': "
            f"{', '.join(node_info['missing_files'])}"
        )

    input_map: Dict[str, Any] = inputs if isinstance(inputs, dict) else {"input": inputs}
    lookup: Dict[str, str] = {}
    missing: List[str] = []

    for ph in node_info.get("placeholders") or []:
        if ph["is_env"]:
            env_name = ph["var"]
            lookup[ph["token"]] = os.environ.get(env_name, "")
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
        raise ValueError(
            f"Missing input(s) for LLM node '{node_info['title']}': {', '.join(missing)}"
        )

    rendered: List[Dict[str, str]] = []
    for msg in node_info.get("messages") or []:
        text = msg.get("text") or ""
        for token, val in lookup.items():
            text = text.replace(token, val)
        rendered.append({"role": msg.get("role", "user"), "text": text})
    return rendered
