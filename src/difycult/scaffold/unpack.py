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
    is_dify_agent_v2_node,
    is_model_config_dsl,
    is_roster_agent_dsl,
    resolve_dist_dir,
)
from difycult.core.package import (
    LoadedDifySource,
    load_dify_source,
    slugify_workflow_name,
)
from difycult.core.skill_package import unpack_skill_zip
from difycult.dev.secrets import env_file_warnings
from difycult.llm.dotprompt import (
    agent_parameter,
    agent_prompt_ref,
    agent_v2_job_prompt_ref,
    dify_agent_node_to_dotprompt,
    dify_agent_v2_node_to_dotprompt,
    dify_llm_node_to_dotprompt,
    dify_model_config_to_dotprompt,
    dify_roster_agent_to_dotprompt,
    roster_agent_prompt_ref,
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
.env.*
!.env.example

# Compiled DSL / downloaded packages (may contain injected secrets)
dist/*.yml
dist/*.yaml
dist/*.ifpkg

# E2E, LLM, and Skill evaluation outputs
e2e/output/
llm_evals/output/
skill_evals/output/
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
    agent_pkgs = doc.get("agent_packages")
    if isinstance(agent_pkgs, dict):
        for ref, pkg in agent_pkgs.items():
            ref_path = roster_agent_prompt_ref(pkg)
            if ref_path:
                mapping[("agent_package", str(ref))] = ref_path
    for n in ((doc.get("workflow") or {}).get("graph") or {}).get("nodes", []):
        data = n.get("data") or {}
        if is_dify_agent_v2_node(data):
            nid = str(n.get("id", ""))
            job_ref = agent_v2_job_prompt_ref(data)
            if job_ref:
                mapping[nid] = job_ref
    return mapping


def _existing_skill_map(template_path: str) -> dict[tuple[str, str], str]:
    """Map `(package_ref, skill_name) -> existing @dir:...` path from template.yml."""
    if not os.path.isfile(template_path):
        return {}
    with open(template_path, encoding="utf-8") as f:
        doc = yaml.safe_load(f) or {}
    mapping: dict[tuple[str, str], str] = {}
    agent_pkgs = doc.get("agent_packages")
    if not isinstance(agent_pkgs, dict):
        return mapping
    for ref, pkg in agent_pkgs.items():
        if not isinstance(pkg, dict):
            continue
        soul = pkg.get("soul") if isinstance(pkg.get("soul"), dict) else {}
        for sk in soul.get("config_skills") or []:
            if isinstance(sk, dict) and sk.get("name"):
                fid = sk.get("file_id")
                if isinstance(fid, str) and fid.startswith("@dir:"):
                    mapping[(str(ref), str(sk["name"]))] = fid[len("@dir:"):].strip()
        for wsk in pkg.get("workspace_skills") or []:
            if isinstance(wsk, dict) and wsk.get("name"):
                src = wsk.get("source")
                if isinstance(src, str) and src.startswith("@dir:"):
                    mapping[(str(ref), str(wsk["name"]))] = src[len("@dir:"):].strip()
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


def _extract_roster_agent_prompt(
    workflow_dir: str,
    dsl_copy: dict,
    existing_map: dict,
    *,
    only_node_ids: Optional[set[str]] = None,
) -> tuple[int, list[str]]:
    agent_meta = dsl_copy.get("agent") if isinstance(dsl_copy.get("agent"), dict) else {}
    pkg_ref = str(agent_meta.get("package_ref") or "agent_1")
    agent_pkgs = dsl_copy.get("agent_packages") if isinstance(dsl_copy.get("agent_packages"), dict) else {}
    pkg = agent_pkgs.get(pkg_ref)
    if not isinstance(pkg, dict):
        return 0, []
    if only_node_ids is not None and pkg_ref not in only_node_ids and "agent" not in only_node_ids:
        return 0, []
    if roster_agent_prompt_ref(pkg):
        return 0, []
    soul = pkg.get("soul") if isinstance(pkg.get("soul"), dict) else {}
    prompt_cfg = soul.get("prompt") if isinstance(soul.get("prompt"), dict) else None
    if not isinstance(prompt_cfg, dict) or not isinstance(prompt_cfg.get("system_prompt"), str):
        return 0, []

    rel_path = existing_map.get(("agent_package", pkg_ref)) or "prompts/agent.prompt"
    abs_path = os.path.join(workflow_dir, rel_path.replace("/", os.sep))
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    content = dify_roster_agent_to_dotprompt(pkg, package_ref=pkg_ref)
    with open(abs_path, "w", encoding="utf-8") as pf:
        pf.write(content)
    prompt_cfg["system_prompt"] = f"@file:{rel_path}"
    return 1, [rel_path]


def _extract_agent_v2_node_prompt(
    workflow_dir: str,
    node: dict,
    agent_idx: int,
    agent_packages: dict,
    package_ref_counts: dict[str, int],
    graph_nodes: list,
    conversation_variables: Any,
    existing_map: dict,
    *,
    extract_system: bool = True,
    extract_job: bool = True,
) -> list[str]:
    """Extract an Agent V2 workflow node's `system_prompt` and/or `agent_job.workflow_prompt`."""
    data = node.get("data") or {}
    nid = str(node.get("id", ""))
    title = str(data.get("title") or f"agent_{agent_idx}")
    binding = data.get("agent_binding") if isinstance(data.get("agent_binding"), dict) else {}
    pkg_ref = binding.get("package_ref") if isinstance(binding.get("package_ref"), str) else None
    pkg = agent_packages.get(pkg_ref) if (pkg_ref and isinstance(agent_packages.get(pkg_ref), dict)) else None

    job = data.get("agent_job") if isinstance(data.get("agent_job"), dict) else {}
    wf_prompt = job.get("workflow_prompt") if isinstance(job.get("workflow_prompt"), str) else None
    sys_already_linked = bool(pkg and roster_agent_prompt_ref(pkg))
    job_already_linked = bool(agent_v2_job_prompt_ref(data))

    shared_pkg = bool(pkg_ref and package_ref_counts.get(pkg_ref, 0) > 1)
    written: list[str] = []

    if shared_pkg and pkg is not None:
        if extract_system and not sys_already_linked:
            soul = pkg.get("soul") if isinstance(pkg.get("soul"), dict) else {}
            prompt_cfg = soul.get("prompt") if isinstance(soul.get("prompt"), dict) else None
            if isinstance(prompt_cfg, dict) and isinstance(prompt_cfg.get("system_prompt"), str):
                sys_rel = existing_map.get(("agent_package", pkg_ref)) or f"prompts/agent_{slugify_workflow_name(pkg_ref) or pkg_ref}.prompt"
                abs_sys = os.path.join(workflow_dir, sys_rel.replace("/", os.sep))
                os.makedirs(os.path.dirname(abs_sys), exist_ok=True)
                content = dify_roster_agent_to_dotprompt(pkg, package_ref=pkg_ref)
                with open(abs_sys, "w", encoding="utf-8") as pf:
                    pf.write(content)
                prompt_cfg["system_prompt"] = f"@file:{sys_rel}"
                written.append(sys_rel)

        if extract_job and not job_already_linked and wf_prompt is not None and wf_prompt.strip():
            job_rel = existing_map.get(nid) or f"prompts/{agent_prompt_slug(agent_idx, title, nid)}.prompt"
            abs_job = os.path.join(workflow_dir, job_rel.replace("/", os.sep))
            os.makedirs(os.path.dirname(abs_job), exist_ok=True)
            content = dify_agent_v2_node_to_dotprompt(
                node,
                None,
                package_ref=pkg_ref,
                graph_nodes=graph_nodes,
                conversation_variables=conversation_variables,
                include_system=False,
            )
            with open(abs_job, "w", encoding="utf-8") as pf:
                pf.write(content)
            job["workflow_prompt"] = f"@file:{job_rel}"
            written.append(job_rel)
        return written

    # Single-node package_ref or roster-reference node
    if pkg is not None:
        if sys_already_linked or job_already_linked:
            return []
        soul = pkg.get("soul") if isinstance(pkg.get("soul"), dict) else {}
        prompt_cfg = soul.get("prompt") if isinstance(soul.get("prompt"), dict) else None
        has_sys_str = isinstance(prompt_cfg, dict) and isinstance(prompt_cfg.get("system_prompt"), str)
        if not has_sys_str and wf_prompt is None:
            return []
        rel_path = (
            existing_map.get(("agent_package", pkg_ref))
            or existing_map.get(nid)
            or f"prompts/{agent_prompt_slug(agent_idx, title, nid)}.prompt"
        )
        abs_path = os.path.join(workflow_dir, rel_path.replace("/", os.sep))
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)
        content = dify_agent_v2_node_to_dotprompt(
            node,
            pkg,
            package_ref=pkg_ref,
            graph_nodes=graph_nodes,
            conversation_variables=conversation_variables,
            include_system=True,
        )
        with open(abs_path, "w", encoding="utf-8") as pf:
            pf.write(content)
        ref = f"@file:{rel_path}"
        if isinstance(prompt_cfg, dict) and isinstance(prompt_cfg.get("system_prompt"), str):
            prompt_cfg["system_prompt"] = ref
        if isinstance(job, dict) and isinstance(job.get("workflow_prompt"), str):
            job["workflow_prompt"] = ref
        return [rel_path]

    # Roster reference (no inline agent_package) with inline workflow_prompt
    if not job_already_linked and wf_prompt is not None and wf_prompt.strip():
        rel_path = existing_map.get(nid) or f"prompts/{agent_prompt_slug(agent_idx, title, nid)}.prompt"
        abs_path = os.path.join(workflow_dir, rel_path.replace("/", os.sep))
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)
        content = dify_agent_v2_node_to_dotprompt(
            node,
            None,
            package_ref=pkg_ref,
            graph_nodes=graph_nodes,
            conversation_variables=conversation_variables,
            include_system=False,
        )
        with open(abs_path, "w", encoding="utf-8") as pf:
            pf.write(content)
        job["workflow_prompt"] = f"@file:{rel_path}"
        return [rel_path]

    return []


def extract_prompts_in_dsl(
    workflow_dir: str,
    dsl_copy: dict,
    existing_prompt_map: Optional[dict] = None,
    *,
    only_node_ids: Optional[set[str]] = None,
    migrate_legacy: bool = False,
) -> tuple[int, list[str]]:
    """Extract LLM, Agent, Roster Agent, and Agent V2 node prompts into Dotprompt files (`prompts/<slug>.prompt`)."""
    existing_map = existing_prompt_map or {}
    if is_roster_agent_dsl(dsl_copy):
        return _extract_roster_agent_prompt(
            workflow_dir,
            dsl_copy,
            existing_map,
            only_node_ids=only_node_ids,
        )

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
    agent_packages = dsl_copy.get("agent_packages") if isinstance(dsl_copy.get("agent_packages"), dict) else {}
    pkg_ref_counts: dict[str, int] = {}
    for node in nodes:
        data = (node.get("data") or {}) if isinstance(node, dict) else {}
        if is_dify_agent_v2_node(data):
            binding = data.get("agent_binding") if isinstance(data.get("agent_binding"), dict) else {}
            ref = binding.get("package_ref")
            if isinstance(ref, str) and ref:
                pkg_ref_counts[ref] = pkg_ref_counts.get(ref, 0) + 1

    llm_idx = 0
    agent_idx = 0
    extracted_nodes = 0
    written_paths: list[str] = []
    seen_written: set[str] = set()

    for node in nodes:
        data = node.get("data") or {}
        if data.get("type") == "agent":
            agent_idx += 1
            nid = str(node.get("id", ""))
            if only_node_ids is not None and nid not in only_node_ids:
                continue
            if is_dify_agent_v2_node(data):
                paths = _extract_agent_v2_node_prompt(
                    workflow_dir,
                    node,
                    agent_idx,
                    agent_packages,
                    pkg_ref_counts,
                    nodes,
                    wf.get("conversation_variables"),
                    existing_map,
                )
                if paths:
                    for p in paths:
                        if p not in seen_written:
                            seen_written.add(p)
                            written_paths.append(p)
                    extracted_nodes += 1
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


def _agent_slug_map_for_dsl(dsl: dict) -> dict[str, Optional[str]]:
    """Map each `agent_packages` ref to its directory slug (`None` for standalone Roster Agent)."""
    if is_roster_agent_dsl(dsl):
        pkg_ref = str((dsl.get("agent") or {}).get("package_ref") or "agent_1")
        return {pkg_ref: None}

    slugs: dict[str, Optional[str]] = {}
    nodes = ((dsl.get("workflow") or {}).get("graph") or {}).get("nodes") or []
    agent_idx = 0
    for node in nodes:
        if not isinstance(node, dict):
            continue
        data = node.get("data") or {}
        if data.get("type") != "agent":
            continue
        agent_idx += 1
        if is_dify_agent_v2_node(data):
            binding = data.get("agent_binding") if isinstance(data.get("agent_binding"), dict) else {}
            pkg_ref = binding.get("package_ref")
            if isinstance(pkg_ref, str) and pkg_ref and pkg_ref not in slugs:
                nid = str(node.get("id", ""))
                title = str(data.get("title") or f"agent_{agent_idx}")
                slugs[pkg_ref] = agent_prompt_slug(agent_idx, title, nid)

    for pkg_ref in (dsl.get("agent_packages") or {}):
        if pkg_ref not in slugs:
            slugs[str(pkg_ref)] = str(pkg_ref)
    return slugs


def extract_agent_resources(
    workflow_dir: str,
    dsl_copy: dict,
    source: LoadedDifySource,
    *,
    existing_skill_map: Optional[dict[tuple[str, str], str]] = None,
) -> dict[str, Any]:
    """Extract bundled Agent skills, config files, and icons from a `.ifpkg` source into ``workflow_dir``."""
    existing_skills = existing_skill_map or {}
    agent_packages = dsl_copy.get("agent_packages")
    if not isinstance(agent_packages, dict):
        return {"skills": [], "files": [], "icons": [], "missing_skills": []}

    slug_map = _agent_slug_map_for_dsl(dsl_copy)
    extracted_skills: list[str] = []
    extracted_files: list[str] = []
    extracted_icons: list[str] = []
    missing_skills: list[str] = []

    for pkg_ref, pkg in agent_packages.items():
        if not isinstance(pkg, dict):
            continue
        agent_slug = slug_map.get(str(pkg_ref))
        soul = pkg.get("soul") if isinstance(pkg.get("soul"), dict) else {}
        config_skills = soul.get("config_skills") if isinstance(soul.get("config_skills"), list) else []
        workspace_skills = pkg.get("workspace_skills") if isinstance(pkg.get("workspace_skills"), list) else []
        config_files = soul.get("config_files") if isinstance(soul.get("config_files"), list) else []

        by_name_cfg = {
            str(s.get("name")): s
            for s in config_skills
            if isinstance(s, dict) and s.get("name")
        }
        by_name_ws = {
            str(s.get("name")): s
            for s in workspace_skills
            if isinstance(s, dict) and s.get("name")
        }

        bundled_skills = source.agent_skills.get(str(pkg_ref)) or []
        extracted_skill_names: set[str] = set()
        for bskill in bundled_skills:
            default_rel = f"skills/{bskill.name}" if not agent_slug else f"skills/{agent_slug}/{bskill.name}"
            rel_dir = existing_skills.get((str(pkg_ref), bskill.name)) or default_rel
            abs_dir = os.path.join(workflow_dir, rel_dir.replace("/", os.sep))
            meta = unpack_skill_zip(
                bskill.zip_bytes,
                abs_dir,
                source_label=f"{source.source_path}!{bskill.path}",
            )
            sname = meta["name"] or bskill.name
            extracted_skill_names.add(sname)
            extracted_skills.append(rel_dir)

            if bskill.scope == "workspace" or (sname in by_name_ws and sname not in by_name_cfg):
                entry = by_name_ws.get(sname)
                if entry is not None:
                    entry["source"] = f"@dir:{rel_dir}"
                    if meta.get("description") and not entry.get("description"):
                        entry["description"] = meta["description"]
                    if meta.get("display_name") and not entry.get("display_name"):
                        entry["display_name"] = meta["display_name"]
            else:
                entry = by_name_cfg.get(sname)
                if entry is not None:
                    entry["file_id"] = f"@dir:{rel_dir}"
                    entry["is_missing"] = False
                    entry["size"] = meta["size"]
                    entry["hash"] = meta["sha256"]
                    if meta.get("description"):
                        entry["description"] = meta["description"]

        for s in config_skills:
            if isinstance(s, dict) and s.get("is_missing") and str(s.get("name") or "") not in extracted_skill_names:
                missing_skills.append(str(s.get("name")))
        for wsk in workspace_skills:
            if isinstance(wsk, dict) and str(wsk.get("name") or "") not in extracted_skill_names and not wsk.get("source"):
                missing_skills.append(str(wsk.get("name")))

        # Extract config_files payloads
        bundled_files = source.agent_files.get(str(pkg_ref)) or []
        by_file_id = {bf.id: bf for bf in bundled_files}
        for idx_f, bf in enumerate(bundled_files):
            matching_cfg = next(
                (cf for cf in config_files if isinstance(cf, dict) and str(cf.get("file_id") or "") == bf.id),
                None,
            )
            if not matching_cfg and idx_f < len(config_files) and isinstance(config_files[idx_f], dict):
                matching_cfg = config_files[idx_f]
            fname = os.path.basename(str((matching_cfg or {}).get("name") or bf.path))
            rel_file = f"assets/{fname}" if not agent_slug else f"assets/{agent_slug}/{fname}"
            abs_file = os.path.join(workflow_dir, rel_file.replace("/", os.sep))
            os.makedirs(os.path.dirname(abs_file), exist_ok=True)
            with open(abs_file, "wb") as f_out:
                f_out.write(bf.data_bytes)
            extracted_files.append(rel_file)
            if matching_cfg is not None:
                matching_cfg["file_id"] = f"@file:{rel_file}"
                matching_cfg["is_missing"] = False
                matching_cfg["size"] = len(bf.data_bytes)
        _ = by_file_id

    for icon in source.icons:
        rel_icon = f"assets/icons/{os.path.basename(icon.path)}"
        abs_icon = os.path.join(workflow_dir, rel_icon.replace("/", os.sep))
        os.makedirs(os.path.dirname(abs_icon), exist_ok=True)
        with open(abs_icon, "wb") as i_out:
            i_out.write(icon.data_bytes)
        extracted_icons.append(rel_icon)

    return {
        "skills": extracted_skills,
        "files": extracted_files,
        "icons": extracted_icons,
        "missing_skills": missing_skills,
    }


def _unpack_dsl_dict(
    workflow_dir: str,
    dsl: dict,
    *,
    source_label: str,
    dist_dir: Optional[str] = None,
    source: Optional[LoadedDifySource] = None,
) -> str:
    """Scaffold a single workflow directory from a parsed Dify DSL mapping."""
    dsl_copy = copy.deepcopy(dsl)
    workflow_dir = os.path.abspath(workflow_dir)
    wf_name = get_workflow_name(workflow_dir)
    resolved_dist = resolve_dist_dir(dist_dir, workflow_dir=workflow_dir)
    e2e_dir = os.path.join(workflow_dir, "e2e")
    template_path = os.path.join(workflow_dir, "template.yml")
    is_mc = is_model_config_dsl(dsl_copy)
    is_roster = is_roster_agent_dsl(dsl_copy)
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
    existing_skills = _existing_skill_map(template_path)
    idx = 0
    wf = dsl_copy.get("workflow")
    env_names = []
    resource_summary: dict[str, Any] = {"skills": [], "files": [], "icons": [], "missing_skills": []}

    if is_mc:
        os.makedirs(os.path.join(workflow_dir, "prompts"), exist_ok=True)
        llm_count, prompt_files = extract_prompts_in_dsl(
            workflow_dir,
            dsl_copy,
            existing_prompt_map=existing_prompts,
        )
    elif is_roster:
        os.makedirs(os.path.join(workflow_dir, "prompts"), exist_ok=True)
        os.makedirs(os.path.join(workflow_dir, "skills"), exist_ok=True)
        llm_count, prompt_files = extract_prompts_in_dsl(
            workflow_dir,
            dsl_copy,
            existing_prompt_map=existing_prompts,
        )
        if source is not None:
            resource_summary = extract_agent_resources(
                workflow_dir,
                dsl_copy,
                source,
                existing_skill_map=existing_skills,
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
        if source is not None and isinstance(dsl_copy.get("agent_packages"), dict):
            resource_summary = extract_agent_resources(
                workflow_dir,
                dsl_copy,
                source,
                existing_skill_map=existing_skills,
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
    for warning in env_file_warnings(workflow_dir):
        print(f"[unpack] Warning: {warning}")
    if not os.path.isfile(os.path.join(e2e_dir, "testcases.json")):
        tc_payload = {
            "workflow": wf_name,
            **({"app_mode": app_mode} if app_mode and app_mode != "workflow" else {}),
            "cases": [],
        }
        with open(os.path.join(e2e_dir, "testcases.json"), "w", encoding="utf-8") as f:
            f.write(json.dumps(tc_payload, ensure_ascii=False, indent=2) + "\n")

    skill_count = len(resource_summary["skills"])
    skill_note = f", {skill_count} skill(s)" if skill_count else ""
    if is_mc:
        print(f"[unpack] Unpacked {app_mode} app, {len(prompt_files)} prompt file(s) from {source_label} -> {workflow_dir}")
    elif is_roster:
        print(
            f"[unpack] Unpacked roster agent app, {len(prompt_files)} prompt file(s){skill_note} "
            f"from {source_label} -> {workflow_dir}"
        )
    else:
        agent_refs = {
            agent_prompt_ref(n.get("data") or {})
            for n in ((dsl_copy.get("workflow") or {}).get("graph") or {}).get("nodes") or []
            if isinstance(n, dict) and (n.get("data") or {}).get("type") == "agent" and not is_dify_agent_v2_node(n.get("data"))
        }
        agent_v2_refs = set()
        for n in ((dsl_copy.get("workflow") or {}).get("graph") or {}).get("nodes") or []:
            if not isinstance(n, dict):
                continue
            ndata = n.get("data") or {}
            if is_dify_agent_v2_node(ndata):
                jref = agent_v2_job_prompt_ref(ndata)
                if jref:
                    agent_v2_refs.add(jref)
                bref = (ndata.get("agent_binding") or {}).get("package_ref")
                pkg = (dsl_copy.get("agent_packages") or {}).get(bref) if bref else None
                sref = roster_agent_prompt_ref(pkg)
                if sref:
                    agent_v2_refs.add(sref)
        all_agent_refs = agent_refs | agent_v2_refs
        agent_files = [p for p in prompt_files if p in all_agent_refs]
        llm_files = [p for p in prompt_files if p not in all_agent_refs]
        prompt_note = f", {len(llm_files)} LLM prompt file(s)" if llm_files else ""
        if agent_files:
            prompt_note += f", {len(agent_files)} Agent prompt file(s)"
        print(f"[unpack] Unpacked {idx} code node(s){prompt_note}{skill_note} from {source_label} -> {workflow_dir}")

    if resource_summary["missing_skills"]:
        print(
            "[unpack] Note: skill(s) without archive payloads (marked missing in YAML): "
            f"{', '.join(resource_summary['missing_skills'])}"
        )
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
        source=source,
    )

    if source.source_format == "ifpkg":
        unextracted_notes = []
        if source.icon_paths and not source.icons:
            unextracted_notes.append(f"{len(source.icon_paths)} icon(s)")
        if source.agent_resource_refs and not source.agent_skills and not source.agent_files:
            unextracted_notes.append(f"{len(source.agent_resource_refs)} agent resource group(s)")
        if unextracted_notes:
            print(
                f"[unpack] Note: .ifpkg archive also contains {', '.join(unextracted_notes)} "
                "(no bundled payloads extracted)."
            )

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
