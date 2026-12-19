"""Discover, create, validate, and pack Dify Agent Skills in a workflow directory."""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional

import yaml

from difycult.core.config import (
    BlockDumper,
    is_dify_agent_v2_node,
    is_roster_agent_dsl,
    require_workflow_dir,
)
from difycult.core.skill_package import (
    SKILL_MD_NAME,
    SKILL_NAME_RE,
    pack_skill_dir,
    parse_skill_md,
    validate_skill_directory,
)
from difycult.scaffold.unpack import _slugify, agent_prompt_slug

_STARTER_REFERENCE_MD = """# Reference Guide

## Domain Rules
- Document exact constraints, edge cases, and output formats here so `SKILL.md` stays concise.
- Reference this file from `SKILL.md` using `references/guide.md`.
"""

_STARTER_SCRIPT_PY = '''"""Helper script for this skill."""


def main() -> None:
    print("ok")


if __name__ == "__main__":
    main()
'''


def _find_template_if_exists(wf_dir: str) -> Optional[str]:
    for fname in ("template.yml", "workflow.t.yml"):
        cand = os.path.join(wf_dir, fname)
        if os.path.isfile(cand):
            return cand
    return None


def _inspect_eval_dataset(
    wf_dir: str,
    eval_slug: str,
    *,
    fallback_slugs: Optional[list[str]] = None,
) -> tuple[str, str, str, int]:
    candidates = [eval_slug]
    for fb in fallback_slugs or []:
        if fb and fb not in candidates:
            candidates.append(fb)

    chosen_slug = eval_slug
    for cand in candidates:
        cand_path = os.path.join(wf_dir, "skill_evals", f"eval_{cand}.yaml")
        if os.path.isfile(cand_path):
            chosen_slug = cand
            break

    eval_rel = f"skill_evals/eval_{chosen_slug}.yaml"
    eval_path = os.path.join(wf_dir, "skill_evals", f"eval_{chosen_slug}.yaml")
    case_count = 0
    if not os.path.isfile(eval_path):
        status = "missing"
    else:
        try:
            with open(eval_path, encoding="utf-8") as ef:
                doc = yaml.safe_load(ef) or {}
            cases = doc.get("cases") if isinstance(doc, dict) else []
            case_count = len(cases) if isinstance(cases, list) else 0
            status = "ready" if case_count > 0 else "empty"
        except Exception:
            status = "invalid"
    return eval_rel, eval_path, status, case_count


def _agent_entries_from_dsl(dsl: dict) -> list[dict[str, Any]]:
    """Return normalized agent package descriptors `{package_ref, agent_slug, agent_title, node_id, pkg}`."""
    agent_pkgs = dsl.get("agent_packages")
    if not isinstance(agent_pkgs, dict):
        return []

    if is_roster_agent_dsl(dsl):
        pkg_ref = str((dsl.get("agent") or {}).get("package_ref") or "agent_1")
        pkg = agent_pkgs.get(pkg_ref)
        if isinstance(pkg, dict):
            meta = pkg.get("metadata") if isinstance(pkg.get("metadata"), dict) else {}
            title = str(meta.get("name") or (dsl.get("app") or {}).get("name") or "Agent")
            return [
                {
                    "package_ref": pkg_ref,
                    "agent_slug": "agent",
                    "agent_title": title,
                    "node_id": "agent",
                    "is_roster": True,
                    "pkg": pkg,
                }
            ]
        return []

    nodes = ((dsl.get("workflow") or {}).get("graph") or {}).get("nodes") or []
    entries: list[dict[str, Any]] = []
    seen_refs: set[str] = set()
    agent_idx = 0
    for node in nodes:
        if not isinstance(node, dict):
            continue
        data = node.get("data") or {}
        if data.get("type") != "agent":
            continue
        agent_idx += 1
        if not is_dify_agent_v2_node(data):
            continue
        binding = data.get("agent_binding") if isinstance(data.get("agent_binding"), dict) else {}
        pkg_ref = binding.get("package_ref")
        if not isinstance(pkg_ref, str) or not pkg_ref or pkg_ref in seen_refs:
            continue
        pkg = agent_pkgs.get(pkg_ref)
        if not isinstance(pkg, dict):
            continue
        seen_refs.add(pkg_ref)
        nid = str(node.get("id", ""))
        title = str(data.get("title") or f"agent_{agent_idx}")
        entries.append(
            {
                "package_ref": pkg_ref,
                "agent_slug": agent_prompt_slug(agent_idx, title, nid),
                "agent_title": title,
                "node_id": nid,
                "is_roster": False,
                "pkg": pkg,
            }
        )

    for pkg_ref, pkg in agent_pkgs.items():
        if str(pkg_ref) in seen_refs or not isinstance(pkg, dict):
            continue
        meta = pkg.get("metadata") if isinstance(pkg.get("metadata"), dict) else {}
        entries.append(
            {
                "package_ref": str(pkg_ref),
                "agent_slug": str(pkg_ref),
                "agent_title": str(meta.get("name") or pkg_ref),
                "node_id": str(pkg_ref),
                "is_roster": False,
                "pkg": pkg,
            }
        )
    return entries


def _eval_slug(agent_slug: Optional[str], skill_name: str, *, multi_agent: bool) -> str:
    safe_skill = re.sub(r"[^a-zA-Z0-9_]+", "_", skill_name).strip("_").lower() or "skill"
    if multi_agent and agent_slug:
        safe_agent = re.sub(r"[^a-zA-Z0-9_]+", "_", agent_slug).strip("_").lower()
        return f"{safe_agent}__{safe_skill}"
    return safe_skill


def inspect_agent_skills(workflow_dir: Optional[str] = None) -> List[Dict[str, Any]]:
    """Inspect all wired and standalone Dify Agent Skills in ``workflow_dir``."""
    wf_dir = require_workflow_dir(workflow_dir)
    template_path = _find_template_if_exists(wf_dir)
    dsl: dict = {}
    if template_path:
        with open(template_path, encoding="utf-8") as f:
            dsl = yaml.safe_load(f) or {}

    agents = _agent_entries_from_dsl(dsl) if isinstance(dsl, dict) else []
    skill_agent_owners: dict[str, set[str]] = {}
    for ag in agents:
        pkg = ag["pkg"]
        soul = pkg.get("soul") if isinstance(pkg.get("soul"), dict) else {}
        for entry in (soul.get("config_skills") or []):
            if isinstance(entry, dict):
                raw_name = str(entry.get("name") or "").strip()
                if raw_name:
                    safe_name = re.sub(r"[^a-zA-Z0-9_]+", "_", raw_name).strip("_").lower() or "skill"
                    skill_agent_owners.setdefault(safe_name, set()).add(str(ag["agent_slug"]))
        for entry in (pkg.get("workspace_skills") or []):
            if isinstance(entry, dict):
                raw_name = str(entry.get("name") or "").strip()
                if raw_name:
                    safe_name = re.sub(r"[^a-zA-Z0-9_]+", "_", raw_name).strip("_").lower() or "skill"
                    skill_agent_owners.setdefault(safe_name, set()).add(str(ag["agent_slug"]))
    results: List[Dict[str, Any]] = []
    wired_dirs: set[str] = set()

    for ag in agents:
        pkg = ag["pkg"]
        soul = pkg.get("soul") if isinstance(pkg.get("soul"), dict) else {}
        config_skills = soul.get("config_skills") if isinstance(soul.get("config_skills"), list) else []
        workspace_skills = pkg.get("workspace_skills") if isinstance(pkg.get("workspace_skills"), list) else []
        tools_cfg = soul.get("tools") if isinstance(soul.get("tools"), dict) else {}
        avail_tools = {
            str(t.get("tool_name"))
            for t in (tools_cfg.get("dify_tools") or [])
            if isinstance(t, dict) and t.get("enabled", True) and t.get("tool_name")
        }

        raw_entries: list[tuple[str, dict, str]] = []
        for cs in config_skills:
            if isinstance(cs, dict):
                raw_entries.append(("agent_config", cs, "file_id"))
        for wsk in workspace_skills:
            if isinstance(wsk, dict):
                raw_entries.append(("workspace", wsk, "source"))

        pkg_skills: list[dict[str, Any]] = []
        for scope, entry, dir_key in raw_entries:
            sname = str(entry.get("name") or "").strip()
            ref_val = entry.get(dir_key)
            rel_dir: Optional[str] = None
            abs_dir: Optional[str] = None
            if isinstance(ref_val, str) and ref_val.startswith("@dir:"):
                rel_dir = ref_val[len("@dir:"):].strip()
                abs_dir = os.path.abspath(os.path.join(wf_dir, rel_dir.replace("/", os.sep)))
                wired_dirs.add(abs_dir)

            fm: dict[str, Any] = {}
            body = ""
            files: list[str] = []
            errors: list[str] = []
            warnings: list[str] = []
            status = "missing_dir"
            description = str(entry.get("description") or "").strip()
            display_name = str(entry.get("display_name") or "").strip()

            if abs_dir and os.path.isdir(abs_dir):
                errors, warnings, meta = validate_skill_directory(
                    abs_dir,
                    expected_name=sname or None,
                    available_tools=avail_tools,
                )
                fm = meta.get("frontmatter") or {}
                body = meta.get("body") or ""
                files = meta.get("files") or []
                if meta.get("description"):
                    description = str(meta["description"])
                if meta.get("display_name"):
                    display_name = str(meta["display_name"])
                status = "invalid" if errors else "ready"
            elif not rel_dir and entry.get("is_missing"):
                status = "remote_missing"

            skill_key_name = sname or str(fm.get("name") or "skill")
            safe_skill_key = re.sub(r"[^a-zA-Z0-9_]+", "_", skill_key_name).strip("_").lower() or "skill"
            has_collision = len(skill_agent_owners.get(safe_skill_key, set())) > 1
            eval_slug = _eval_slug(ag["agent_slug"], skill_key_name, multi_agent=has_collision)
            scoped_slug = _eval_slug(ag["agent_slug"], skill_key_name, multi_agent=True)
            fallbacks = [scoped_slug] if not has_collision else []
            eval_rel, eval_path, eval_status, eval_cases = _inspect_eval_dataset(
                wf_dir,
                eval_slug,
                fallback_slugs=fallbacks,
            )

            item = {
                "name": sname or str(fm.get("name") or ""),
                "display_name": display_name,
                "description": description,
                "body": body,
                "frontmatter": fm,
                "scope": scope,
                "package_ref": ag["package_ref"],
                "agent_slug": ag["agent_slug"],
                "agent_title": ag["agent_title"],
                "node_id": ag["node_id"],
                "is_roster": ag["is_roster"],
                "wired": True,
                "skill_rel_path": rel_dir,
                "skill_dir": abs_dir,
                "files": files,
                "status": status,
                "validation_errors": errors,
                "validation_warnings": warnings,
                "eval_slug": eval_slug,
                "eval_rel_path": eval_rel,
                "eval_path": eval_path,
                "eval_status": eval_status,
                "eval_case_count": eval_cases,
                "siblings": [],
            }
            pkg_skills.append(item)

        for item in pkg_skills:
            item["siblings"] = [
                {
                    "name": other["name"],
                    "description": other["description"],
                    "skill_dir": other["skill_dir"],
                    "skill_rel_path": other["skill_rel_path"],
                    "body": other["body"],
                    "files": other["files"],
                }
                for other in pkg_skills
                if other["name"] != item["name"]
            ]
        results.extend(pkg_skills)

    # Also discover any standalone / unwired skills under <wf_dir>/skills/**/SKILL.md
    skills_root = os.path.join(wf_dir, "skills")
    if os.path.isdir(skills_root):
        unwired_items: list[dict[str, Any]] = []
        for root, dirs, files in os.walk(skills_root):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d != "__pycache__")
            if SKILL_MD_NAME not in files:
                continue
            abs_dir = os.path.abspath(root)
            if abs_dir in wired_dirs:
                continue
            rel_dir = os.path.relpath(abs_dir, wf_dir).replace(os.sep, "/")
            errors, warnings, meta = validate_skill_directory(abs_dir)
            sname = str(meta.get("name") or os.path.basename(abs_dir))
            eval_slug = _eval_slug(None, sname, multi_agent=False)
            eval_rel, eval_path, eval_status, eval_cases = _inspect_eval_dataset(wf_dir, eval_slug)
            unwired_items.append(
                {
                    "name": sname,
                    "display_name": str(meta.get("display_name") or ""),
                    "description": str(meta.get("description") or ""),
                    "body": meta.get("body") or "",
                    "frontmatter": meta.get("frontmatter") or {},
                    "scope": "standalone",
                    "package_ref": None,
                    "agent_slug": None,
                    "agent_title": None,
                    "node_id": None,
                    "is_roster": False,
                    "wired": False,
                    "skill_rel_path": rel_dir,
                    "skill_dir": abs_dir,
                    "files": meta.get("files") or [],
                    "status": "invalid" if errors else "ready",
                    "validation_errors": errors,
                    "validation_warnings": warnings,
                    "eval_slug": eval_slug,
                    "eval_rel_path": eval_rel,
                    "eval_path": eval_path,
                    "eval_status": eval_status,
                    "eval_case_count": eval_cases,
                    "siblings": [],
                }
            )
        results.extend(unwired_items)

    return results


def match_agent_skills(
    skills: List[Dict[str, Any]],
    selectors: Optional[List[str]] = None,
    *,
    agents: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """Filter skills by optional ``--agent`` and ``--skill`` selectors."""
    pool = list(skills)
    if agents:
        agent_filters = {a.strip().lower() for a in agents if a.strip()}
        filtered: list[dict[str, Any]] = []
        for sk in pool:
            candidates = {
                str(sk.get(k) or "").strip().lower()
                for k in ("agent_slug", "agent_title", "node_id", "package_ref")
                if sk.get(k)
            }
            if candidates & agent_filters:
                filtered.append(sk)
        if not filtered:
            avail_agents = sorted(
                {str(s.get("agent_slug") or s.get("package_ref") or "") for s in skills if s.get("package_ref")}
            )
            raise ValueError(f"No skills match agent filter {agents}. Available agents: {avail_agents or ['(none)']}")
        pool = filtered

    if not selectors:
        return pool

    matched: List[Dict[str, Any]] = []
    seen_keys: set[tuple[Optional[str], str]] = set()
    for raw in selectors:
        sel = raw.strip()
        hits = [
            s
            for s in pool
            if sel in (s["name"], s.get("eval_slug"), s.get("skill_rel_path") or "")
            or (s.get("agent_slug") and sel == f"{s['agent_slug']}/{s['name']}")
        ]
        if not hits:
            avail = ", ".join(
                f"{s['agent_slug']}/{s['name']}" if s.get("agent_slug") else s["name"] for s in pool
            ) or "(none)"
            raise ValueError(f"No skill matches '{raw}'. Available: {avail}")
        for hit in hits:
            key = (hit.get("package_ref"), hit["name"])
            if key not in seen_keys:
                seen_keys.add(key)
                matched.append(hit)
    return matched


def _resolve_target_agent(dsl: dict, agent_selector: Optional[str]) -> dict[str, Any]:
    agents = _agent_entries_from_dsl(dsl)
    if not agents:
        raise ValueError(
            "No Agent V2 node or Roster Agent found in template.yml. "
            "Create one with `difycult create --mode agent-v2` or add an Agent V2 node first."
        )
    if agent_selector:
        sel = agent_selector.strip().lower()
        hits = [
            ag
            for ag in agents
            if sel in (
                ag["package_ref"].lower(),
                ag["agent_slug"].lower(),
                ag["agent_title"].lower(),
                ag["node_id"].lower(),
            )
        ]
        if not hits:
            avail = ", ".join(f"{ag['agent_slug']} ({ag['package_ref']})" for ag in agents)
            raise ValueError(f"No agent matches '{agent_selector}'. Available: {avail}")
        return hits[0]
    if len(agents) > 1:
        avail = ", ".join(f"{ag['agent_slug']} ({ag['package_ref']})" for ag in agents)
        raise ValueError(f"Multiple agents exist in template.yml; specify --agent from: {avail}")
    return agents[0]


def create_agent_skill(
    name: str,
    *,
    workflow_dir: Optional[str] = None,
    agent: Optional[str] = None,
    description: Optional[str] = None,
    display_name: Optional[str] = None,
    scope: str = "agent_config",
    with_references: bool = False,
    with_scripts: bool = False,
    standalone: bool = False,
) -> Dict[str, Any]:
    """Scaffold a Dify-compliant skill directory and wire it into `template.yml` when present."""
    clean_name = name.strip()
    if not clean_name or len(clean_name) > 64 or SKILL_NAME_RE.fullmatch(clean_name) is None:
        raise ValueError(
            f"Invalid skill name '{name}'. Must be 1-64 lowercase letters, digits, or hyphens "
            "(matching ^[a-z0-9]+(?:-[a-z0-9]+)*$)."
        )
    norm_scope = scope.strip().lower()
    if norm_scope not in ("agent_config", "workspace"):
        raise ValueError(f"Invalid scope '{scope}'. Expected 'agent_config' or 'workspace'.")

    wf_dir = require_workflow_dir(workflow_dir)
    template_path = _find_template_if_exists(wf_dir)

    target_agent: Optional[dict[str, Any]] = None
    dsl: Optional[dict] = None
    if template_path and not standalone:
        with open(template_path, encoding="utf-8") as f:
            dsl = yaml.safe_load(f) or {}
        if _agent_entries_from_dsl(dsl):
            target_agent = _resolve_target_agent(dsl, agent)

    if target_agent and not target_agent["is_roster"]:
        rel_dir = f"skills/{target_agent['agent_slug']}/{clean_name}"
    else:
        rel_dir = f"skills/{clean_name}"
    abs_dir = os.path.join(wf_dir, rel_dir.replace("/", os.sep))

    if os.path.exists(os.path.join(abs_dir, SKILL_MD_NAME)):
        raise FileExistsError(f"Skill already exists at {abs_dir}")

    if target_agent is not None:
        pkg = target_agent["pkg"]
        soul = pkg.setdefault("soul", {})
        existing_names = {
            str(s.get("name") or "")
            for s in (soul.get("config_skills") or [])
            if isinstance(s, dict)
        } | {
            str(w.get("name") or "")
            for w in (pkg.get("workspace_skills") or [])
            if isinstance(w, dict)
        }
        if clean_name in existing_names:
            raise ValueError(
                f"Agent '{target_agent['agent_title']}' ({target_agent['package_ref']}) "
                f"already has a skill named '{clean_name}'"
            )

    disp = display_name or " ".join(part.capitalize() for part in clean_name.split("-"))
    desc = (
        description.strip()
        if description and description.strip()
        else (
            f"Execute the {disp} workflow accurately. Use when the user asks for {clean_name.replace('-', ' ')} "
            "or requests domain-specific steps covered by this skill."
        )
    )
    if len(desc) > 1024:
        raise ValueError(f"Skill description exceeds 1024 characters (got {len(desc)})")

    os.makedirs(abs_dir, exist_ok=True)
    extra_sections: list[str] = []
    if with_references:
        ref_dir = os.path.join(abs_dir, "references")
        os.makedirs(ref_dir, exist_ok=True)
        with open(os.path.join(ref_dir, "guide.md"), "w", encoding="utf-8") as rf:
            rf.write(_STARTER_REFERENCE_MD)
        extra_sections.append("## References\n- Read `references/guide.md` before finalizing domain-specific outputs.")
    if with_scripts:
        scr_dir = os.path.join(abs_dir, "scripts")
        os.makedirs(scr_dir, exist_ok=True)
        with open(os.path.join(scr_dir, "helper.py"), "w", encoding="utf-8") as sf:
            sf.write(_STARTER_SCRIPT_PY)
        extra_sections.append("## Scripts\n- Use `scripts/helper.py` when deterministic calculation or formatting is required.")

    fm_yaml = yaml.dump(
        {"name": clean_name, "display_name": disp, "description": desc},
        Dumper=BlockDumper,
        allow_unicode=True,
        sort_keys=False,
        width=120,
    ).rstrip("\n")
    extra_block = ("\n\n" + "\n\n".join(extra_sections)) if extra_sections else ""
    skill_md_text = (
        f"---\n{fm_yaml}\n---\n\n"
        f"# {disp}\n\n"
        "## When to use\n"
        f"- Activate this skill when the user's request matches: {desc}\n\n"
        "## Procedure\n"
        "1. Identify the required inputs from the user's message and ask only for missing critical parameters.\n"
        "2. Execute the domain steps and verify constraints before answering.\n"
        "3. Return a clear, structured final response grounded in verified facts.\n"
        f"{extra_block}\n"
    )
    with open(os.path.join(abs_dir, SKILL_MD_NAME), "w", encoding="utf-8") as sf:
        sf.write(skill_md_text)

    if target_agent is not None and dsl is not None and template_path is not None:
        pkg = target_agent["pkg"]
        if norm_scope == "workspace":
            ws_list = pkg.setdefault("workspace_skills", [])
            ws_list.append(
                {
                    "name": clean_name,
                    "display_name": disp,
                    "description": desc,
                    "priority": len(ws_list),
                    "source": f"@dir:{rel_dir}",
                }
            )
        else:
            soul = pkg.setdefault("soul", {})
            cs_list = soul.setdefault("config_skills", [])
            cs_list.append(
                {
                    "name": clean_name,
                    "description": desc,
                    "file_kind": "tool_file",
                    "file_id": f"@dir:{rel_dir}",
                    "is_missing": False,
                    "mime_type": "application/zip",
                }
            )
        with open(template_path, "w", encoding="utf-8") as tf:
            yaml.dump(dsl, tf, Dumper=BlockDumper, allow_unicode=True, sort_keys=False, width=120)

    print(
        f"[skill create] Created skill '{clean_name}' at {rel_dir}"
        + (f" (wired to {target_agent['package_ref']} as {norm_scope})" if target_agent else "")
    )
    return {
        "name": clean_name,
        "display_name": disp,
        "description": desc,
        "scope": norm_scope if target_agent else "standalone",
        "package_ref": target_agent["package_ref"] if target_agent else None,
        "skill_rel_path": rel_dir,
        "skill_dir": abs_dir,
    }


def validate_project_skills(
    workflow_dir: Optional[str] = None,
    *,
    skill_path: Optional[str] = None,
    strict: bool = False,
) -> Dict[str, Any]:
    """Validate one explicit skill directory or all skills in a workflow directory."""
    if skill_path:
        abs_dir = os.path.abspath(skill_path)
        errs, warns, meta = validate_skill_directory(abs_dir)
        if strict:
            errs, warns = errs + warns, []
        return {
            "passed": len(errs) == 0,
            "errors": errs,
            "warnings": warns,
            "skills": [
                {
                    "name": meta.get("name") or os.path.basename(abs_dir),
                    "skill_dir": abs_dir,
                    "errors": errs,
                    "warnings": warns,
                }
            ],
        }

    wf_dir = require_workflow_dir(workflow_dir)
    skills = inspect_agent_skills(wf_dir)
    all_errors: list[str] = []
    all_warnings: list[str] = []
    summaries: list[dict[str, Any]] = []

    for sk in skills:
        s_errs = list(sk.get("validation_errors") or [])
        s_warns = list(sk.get("validation_warnings") or [])
        if sk.get("status") == "missing_dir":
            s_errs.append(f"Skill directory missing: {sk.get('skill_rel_path')}")
        elif sk.get("status") == "remote_missing":
            s_warns.append(f"Skill '{sk['name']}' is marked is_missing without local @dir:")
        if not sk.get("wired"):
            s_warns.append(f"Skill '{sk['name']}' ({sk.get('skill_rel_path')}) is not wired into template.yml")

        if strict:
            s_errs, s_warns = s_errs + s_warns, []
        label = f"{sk['name']} ({sk.get('skill_rel_path') or 'remote'})"
        for e in s_errs:
            all_errors.append(f"{label}: {e}")
        for w in s_warns:
            all_warnings.append(f"{label}: {w}")
        summaries.append(
            {
                "name": sk["name"],
                "skill_rel_path": sk.get("skill_rel_path"),
                "package_ref": sk.get("package_ref"),
                "errors": s_errs,
                "warnings": s_warns,
            }
        )

    return {
        "passed": len(all_errors) == 0,
        "errors": all_errors,
        "warnings": all_warnings,
        "skills": summaries,
    }


def pack_project_skill(
    skill_selector: Optional[str] = None,
    *,
    workflow_dir: Optional[str] = None,
    skill_path: Optional[str] = None,
    out_path: Optional[str] = None,
) -> str:
    """Pack a skill directory into a Dify-normalized ``.zip`` archive."""
    if skill_path:
        abs_dir = os.path.abspath(skill_path)
        zbytes, manifest = pack_skill_dir(abs_dir)
        target = os.path.abspath(out_path) if out_path else os.path.abspath(f"{manifest['name']}.zip")
    else:
        wf_dir = require_workflow_dir(workflow_dir)
        skills = inspect_agent_skills(wf_dir)
        if not skills:
            raise ValueError(f"No skills found in {wf_dir}")
        if skill_selector:
            selected = match_agent_skills(skills, [skill_selector])
            sk = selected[0]
        elif len(skills) == 1:
            sk = skills[0]
        else:
            avail = ", ".join(s["name"] for s in skills)
            raise ValueError(f"Multiple skills found; specify one of: {avail}")
        if not sk.get("skill_dir"):
            raise FileNotFoundError(f"Skill '{sk['name']}' has no local directory")
        zbytes, manifest = pack_skill_dir(sk["skill_dir"])
        target = (
            os.path.abspath(out_path)
            if out_path
            else os.path.join(wf_dir, "dist", f"{manifest['name']}.zip")
        )

    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "wb") as f:
        f.write(zbytes)
    print(f"[skill pack] Packed '{manifest['name']}' ({len(manifest['files'])} file(s), {len(zbytes)} bytes) -> {target}")
    return target
