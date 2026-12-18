"""Progressive-disclosure skill runtime and SkillActivated evaluator for pydantic-ai / pydantic-evals."""
from __future__ import annotations

import os
import posixpath
from typing import Any, Dict, List, Optional

from pydantic_evals.dataset import set_eval_attribute

from difycult.agent_skills.evaluators import SkillActivated
from difycult.core.skill_package import SKILL_MD_NAME, parse_skill_md
from difycult.llm.agent_eval import (
    TOOL_MOCKS_KEY,
    ToolCalls,
    ToolMocksCovered,
    _make_mock_tool,
    collect_tool_calls,
)
from difycult.llm.dotprompt import normalize_dotprompt_config


def load_skill_record(skill_dir: str) -> Dict[str, Any]:
    """Load a skill's parsed frontmatter, body, and relative file list from ``skill_dir``."""
    abs_dir = os.path.abspath(skill_dir)
    md_path = os.path.join(abs_dir, SKILL_MD_NAME)
    if not os.path.isfile(md_path):
        raise FileNotFoundError(f"Skill SKILL.md not found: {md_path}")
    with open(md_path, encoding="utf-8") as f:
        raw = f.read()
    fm, body = parse_skill_md(raw)
    files: list[str] = []
    for root, dirs, fnames in os.walk(abs_dir):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d != "__pycache__")
        for fn in sorted(fnames):
            if fn in (".DS_Store", "Thumbs.db") or fn.endswith((".pyc", ".pyo")):
                continue
            rel = os.path.relpath(os.path.join(root, fn), abs_dir).replace(os.sep, "/")
            files.append(rel)
    return {
        "name": str(fm.get("name") or os.path.basename(abs_dir)).strip(),
        "display_name": str(fm.get("display_name") or "").strip(),
        "description": str(fm.get("description") or "").strip(),
        "body": body,
        "skill_dir": abs_dir,
        "files": sorted(files),
    }


def collect_skill_records_for_eval(
    skill_info: Dict[str, Any],
    *,
    without_skill: bool = False,
) -> List[Dict[str, Any]]:
    """Collect the target skill (unless ``without_skill=True``) and its sibling skills."""
    records: list[dict[str, Any]] = []
    if not without_skill:
        if skill_info.get("skill_dir") and os.path.isdir(skill_info["skill_dir"]):
            records.append(load_skill_record(skill_info["skill_dir"]))
        else:
            records.append(
                {
                    "name": skill_info["name"],
                    "display_name": skill_info.get("display_name") or "",
                    "description": skill_info.get("description") or "",
                    "body": skill_info.get("body") or "",
                    "skill_dir": skill_info.get("skill_dir") or "",
                    "files": list(skill_info.get("files") or []),
                }
            )
    for sib in skill_info.get("siblings") or []:
        sdir = sib.get("skill_dir")
        if sdir and os.path.isdir(sdir):
            records.append(load_skill_record(sdir))
        elif sib.get("name"):
            records.append(
                {
                    "name": sib["name"],
                    "display_name": sib.get("display_name") or "",
                    "description": sib.get("description") or "",
                    "body": sib.get("body") or "",
                    "skill_dir": sdir or "",
                    "files": list(sib.get("files") or []),
                }
            )
    return records


def build_skill_catalog_prompt(skills: List[Dict[str, Any]]) -> str:
    """Build Layer 1 progressive-disclosure skill catalog (ONLY ``name`` + ``description``)."""
    if not skills:
        return ""
    lines = [
        "## Available Skills",
        "You have access to the following domain skills. Only their name and description are shown below.",
        "When a user request matches a skill's description, you MUST call `activate_skill(name)` FIRST to load its full instructions.",
        "If an activated skill references bundled files (e.g. `references/...` or `scripts/...`), call `read_skill_file(skill_name, path)` to read them before answering.",
        "Do NOT activate a skill if the request is unrelated to all available skills.",
        "",
    ]
    for sk in skills:
        lines.append(f"- `{sk['name']}`: {sk.get('description', '').strip()}")
    return "\n".join(lines)


def build_skill_tools(
    skills: List[Dict[str, Any]],
    tracker: Dict[str, Any],
) -> List[Any]:
    """Create ``activate_skill`` and ``read_skill_file`` pydantic-ai Tools for progressive disclosure."""
    from pydantic_ai import Tool

    by_name = {sk["name"]: sk for sk in skills if sk.get("name")}
    activated: list[str] = tracker.setdefault("activated_skills", [])
    files_read: list[str] = tracker.setdefault("skill_files_read", [])

    def activate_skill(name: str) -> str:
        """Load the full SKILL.md procedure and file index for a skill by name."""
        sk = by_name.get((name or "").strip())
        if sk is None:
            avail = ", ".join(sorted(by_name)) or "(none)"
            return f"Error: unknown skill '{name}'. Available skills: {avail}"
        if sk["name"] not in activated:
            activated.append(sk["name"])
        bundled = [f for f in (sk.get("files") or []) if f != SKILL_MD_NAME]
        bundled_note = (
            "\n\nBundled files (call `read_skill_file(skill_name, path)` to read):\n"
            + "\n".join(f"- {p}" for p in bundled)
            if bundled
            else ""
        )
        return f"# Skill: {sk['name']}\n\n{(sk.get('body') or '').strip()}{bundled_note}"

    def read_skill_file(skill_name: str, path: str) -> str:
        """Read a bundled reference, script, or asset file from an available skill."""
        sk = by_name.get((skill_name or "").strip())
        if sk is None:
            return f"Error: unknown skill '{skill_name}'"
        raw_path = (path or "").strip().replace("\\", "/")
        norm = posixpath.normpath(raw_path)
        if not norm or norm in (".", "..") or norm.startswith(("/", "../")) or ".." in norm.split("/"):
            return f"Error: invalid skill file path '{path}'"
        sdir = sk.get("skill_dir")
        if not sdir or not os.path.isdir(sdir):
            return f"Error: skill '{skill_name}' has no local directory"
        abs_root = os.path.abspath(sdir)
        abs_target = os.path.abspath(os.path.join(abs_root, norm.replace("/", os.sep)))
        if abs_target != abs_root and not abs_target.startswith(abs_root + os.sep):
            return f"Error: path escapes skill directory '{path}'"
        if not os.path.isfile(abs_target):
            return f"Error: file '{norm}' not found in skill '{skill_name}'"
        record_key = f"{sk['name']}:{norm}"
        if record_key not in files_read:
            files_read.append(record_key)
        if norm not in files_read:
            files_read.append(norm)
        try:
            with open(abs_target, encoding="utf-8") as f:
                return f.read()
        except UnicodeDecodeError:
            return f"[binary file: {norm}, {os.path.getsize(abs_target)} bytes]"

    return [
        Tool(activate_skill, takes_ctx=False),
        Tool(read_skill_file, takes_ctx=False),
    ]


SKILL_EVALUATOR_TYPES = (SkillActivated, ToolCalls, ToolMocksCovered)


def execute_skill_eval_call(
    skill_info: Dict[str, Any],
    inputs: Any,
    *,
    model_spec: Any,
    agent_node_info: Optional[Dict[str, Any]] = None,
    fixture: Optional[Dict[str, Any]] = None,
    without_skill: bool = False,
) -> str:
    """Execute one progressive-disclosure skill evaluation case via pydantic-ai."""
    from pydantic_ai import Agent, Tool
    from pydantic_ai.usage import UsageLimits

    raw_inputs = dict(inputs) if isinstance(inputs, dict) else {"query": str(inputs)}
    case_mocks = raw_inputs.pop(TOOL_MOCKS_KEY, None)
    fixture = fixture or {"mocks": {}, "mcp_servers": []}

    query_text = str(raw_inputs.get("query") or raw_inputs.get("input") or "")
    if not query_text and raw_inputs:
        query_text = "\n".join(f"{k}: {v}" for k, v in raw_inputs.items())

    records = collect_skill_records_for_eval(skill_info, without_skill=without_skill)
    catalog_prompt = build_skill_catalog_prompt(records)

    system_parts: list[str] = []
    model_settings: dict[str, Any] = {}
    max_iterations: Optional[int] = None
    extra_tools: list[Any] = []
    unmocked: list[dict[str, Any]] = []

    if agent_node_info is not None:
        from difycult.llm.prompts import render_llm_messages

        try:
            msgs = render_llm_messages(agent_node_info, raw_inputs)
            system_parts.extend(m["text"] for m in msgs if m["role"] == "system" and m["text"])
        except ValueError:
            # Allow skill eval queries even if parent prompt expects extra graph variables.
            pass
        dp_cfg = (agent_node_info.get("dotprompt") or {}).get("config")
        raw_params = dp_cfg if isinstance(dp_cfg, dict) else ((agent_node_info.get("model") or {}).get("completion_params") or {})
        params = normalize_dotprompt_config(raw_params)
        model_settings = {k: params[k] for k in ("temperature", "max_tokens", "top_p") if params.get(k) is not None}
        max_iterations = agent_node_info.get("max_iterations")
        for definition in agent_node_info.get("tools") or []:
            extra_tools.append(
                Tool.from_schema(
                    _make_mock_tool(definition["name"], case_mocks, fixture.get("mocks"), unmocked),
                    name=definition["name"],
                    description=definition["description"],
                    json_schema=definition["parameters"],
                )
            )
    else:
        system_parts.append(
            "You are a capable AI agent. Follow available skills carefully when they apply to the user's request."
        )

    if catalog_prompt:
        system_parts.append(catalog_prompt)

    tracker: dict[str, Any] = {"activated_skills": [], "skill_files_read": []}
    skill_tools = build_skill_tools(records, tracker)

    try:
        agent = Agent(
            model=model_spec,
            instructions="\n\n".join(system_parts) if system_parts else None,
            tools=skill_tools + extra_tools,
            model_settings=model_settings or None,
        )
        result = agent.run_sync(
            query_text,
            usage_limits=UsageLimits(request_limit=max_iterations) if max_iterations else None,
        )
    except ImportError as exc:
        raise RuntimeError(
            f"Missing LLM provider SDK for '{model_spec}'. Install e.g. 'difycult[openai]', "
            f"'difycult[google]', or 'difycult[all-llm]'. ({exc})"
        ) from exc

    set_eval_attribute("activated_skills", tracker["activated_skills"])
    set_eval_attribute("skill_files_read", tracker["skill_files_read"])
    all_calls = collect_tool_calls(result.all_messages())
    agent_tool_calls = [c for c in all_calls if c["name"] not in ("activate_skill", "read_skill_file")]
    set_eval_attribute("tool_calls", agent_tool_calls)
    if agent_node_info is not None:
        set_eval_attribute("unmocked_tool_calls", unmocked)
    return str(result.output)


__all__ = [
    "SKILL_EVALUATOR_TYPES",
    "SkillActivated",
    "build_skill_catalog_prompt",
    "build_skill_tools",
    "collect_skill_records_for_eval",
    "execute_skill_eval_call",
    "load_skill_record",
]
