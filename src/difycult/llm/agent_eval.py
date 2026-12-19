"""Evaluate Dify Agent nodes in isolation: tool definitions, mocked or live tools, and tool-call evaluators.

An Agent node (``type: agent``, e.g. the ``langgenius/agent`` ``function_calling``
strategy) runs as a pydantic-ai agent whose system prompt is the rendered
instruction and whose user prompt is the rendered query. Its tools come from
``agent_parameters.tools`` in template.yml and, by default, return results from
fixtures so a case is deterministic and needs no live backend:

* ``llm_evals/tools_<slug>.yaml`` holds node-level ``mocks`` (and optional
  ``mcp_servers`` for ``--live-tools`` runs);
* a case can override mocks with a ``_tool_mocks`` key in its ``inputs``.

Each run records the tool calls it made as the ``tool_calls`` eval attribute,
which the :class:`ToolCalls` evaluator judges.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import yaml
from pydantic_evals.dataset import set_eval_attribute
from pydantic_evals.evaluators import EvaluationReason, Evaluator, EvaluatorContext

from difycult.llm.dotprompt import agent_parameter, normalize_dotprompt_config

TOOL_MOCKS_KEY = "_tool_mocks"

_DIFY_PARAM_TYPE_TO_JSON = {
    "string": "string",
    "text-input": "string",
    "paragraph": "string",
    "secret-input": "string",
    "number": "number",
    "integer": "integer",
    "boolean": "boolean",
    "checkbox": "boolean",
    "array": "array",
    "object": "object",
}


def _i18n_text(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("en_US") or next((v for v in value.values() if v), "") or "")
    return str(value or "")


def _param_json_schema(param: Dict[str, Any]) -> Dict[str, Any]:
    ptype = str(param.get("type") or "string").strip().lower()
    schema: Dict[str, Any] = {}
    input_schema = param.get("input_schema")
    if isinstance(input_schema, dict) and input_schema.get("type"):
        # Some tools (e.g. MCP) carry the full JSON Schema of complex parameters.
        schema = json.loads(json.dumps(input_schema))
    elif ptype == "select":
        schema["type"] = "string"
        options = [
            str(opt.get("value"))
            for opt in (param.get("options") or [])
            if isinstance(opt, dict) and opt.get("value") is not None
        ]
        if options:
            schema["enum"] = options
    else:
        schema["type"] = _DIFY_PARAM_TYPE_TO_JSON.get(ptype, "string")
    if schema.get("type") == "array" and "items" not in schema:
        # OpenAI and Gemini function calling reject array parameters without `items`.
        schema["items"] = {}
    description = str(param.get("llm_description") or "").strip() or _i18n_text(param.get("human_description")).strip()
    if description and "description" not in schema:
        schema["description"] = description
    return schema


def agent_tool_definitions(node_data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Derive LLM-facing tool definitions from an Agent node's ``agent_parameters.tools``.

    Each definition has ``name``, ``description``, a JSON Schema ``parameters``
    object (only the parameters the model fills in), and the Dify ``provider`` and
    ``type``. Disabled tools and duplicate names are skipped.
    """
    tools_param = agent_parameter(node_data, "tools") or {}
    raw_tools = tools_param.get("value") if isinstance(tools_param.get("value"), list) else []
    definitions: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for tool in raw_tools:
        if not isinstance(tool, dict) or tool.get("enabled") is False:
            continue
        name = str(tool.get("tool_name") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)

        fixed = {
            pname
            for pname, pcfg in (tool.get("parameters") or {}).items()
            if isinstance(pcfg, dict) and pcfg.get("auto") == 0
        }
        properties: Dict[str, Any] = {}
        required: List[str] = []
        for param in tool.get("schemas") or []:
            if not isinstance(param, dict) or not param.get("name"):
                continue
            pname = str(param["name"])
            if param.get("form", "llm") != "llm" or pname in fixed:
                continue
            properties[pname] = _param_json_schema(param)
            if param.get("required"):
                required.append(pname)
        parameters: Dict[str, Any] = {"type": "object", "properties": properties}
        if required:
            parameters["required"] = required

        extra = tool.get("extra") if isinstance(tool.get("extra"), dict) else {}
        description = (
            str(extra.get("description") or "").strip()
            or str(tool.get("tool_description") or "").strip()
            or _i18n_text(tool.get("tool_label")).strip()
            or name
        )
        definitions.append(
            {
                "name": name,
                "description": description,
                "parameters": parameters,
                "provider": str(tool.get("provider_name") or ""),
                "type": str(tool.get("type") or ""),
            }
        )
    return definitions


def agent_v2_tool_definitions(agent_package: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Derive LLM-facing tool definitions from an Agent V2 ``soul.tools.dify_tools`` list."""
    if not isinstance(agent_package, dict):
        return []
    soul = agent_package.get("soul") if isinstance(agent_package.get("soul"), dict) else {}
    tools_cfg = soul.get("tools") if isinstance(soul.get("tools"), dict) else {}
    raw_tools = tools_cfg.get("dify_tools") if isinstance(tools_cfg.get("dify_tools"), list) else []
    definitions: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for tool in raw_tools:
        if not isinstance(tool, dict) or tool.get("enabled") is False:
            continue
        name = str(tool.get("tool_name") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        parameters: Dict[str, Any] = {"type": "object", "properties": {}}
        if isinstance(tool.get("schemas"), list):
            properties: Dict[str, Any] = {}
            required: List[str] = []
            for param in tool["schemas"]:
                if not isinstance(param, dict) or not param.get("name"):
                    continue
                pname = str(param["name"])
                if param.get("form", "llm") != "llm":
                    continue
                properties[pname] = _param_json_schema(param)
                if param.get("required"):
                    required.append(pname)
            parameters["properties"] = properties
            if required:
                parameters["required"] = required
        definitions.append(
            {
                "name": name,
                "description": str(tool.get("tool_description") or tool.get("provider") or name),
                "parameters": parameters,
                "provider": str(tool.get("provider") or tool.get("provider_id") or ""),
                "type": str(tool.get("provider_type") or ""),
            }
        )
    return definitions


def agent_max_iterations(node_data: Dict[str, Any]) -> Optional[int]:
    """Return ``agent_parameters.maximum_iterations`` as an int, if set."""
    param = agent_parameter(node_data, "maximum_iterations") or {}
    try:
        value = int(param.get("value"))
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def tools_fixture_rel_path(slug: str) -> str:
    return f"llm_evals/tools_{slug}.yaml"


def load_tools_fixture(path: str) -> Dict[str, Any]:
    """Load ``llm_evals/tools_<slug>.yaml``; a missing file is an empty fixture."""
    if not os.path.isfile(path):
        return {"mocks": {}, "mcp_servers": []}
    with open(path, encoding="utf-8") as f:
        doc = yaml.safe_load(f) or {}
    if not isinstance(doc, dict):
        raise ValueError(f"{path}: expected a mapping with 'mocks' and/or 'mcp_servers'")
    mocks = doc.get("mocks") or {}
    servers = doc.get("mcp_servers") or []
    if not isinstance(mocks, dict):
        raise ValueError(f"{path}: 'mocks' must map tool names to mock entries")
    if not isinstance(servers, list) or not all(isinstance(s, dict) and s.get("url") for s in servers):
        raise ValueError(f"{path}: 'mcp_servers' must be a list of mappings with a 'url'")
    return {"mocks": mocks, "mcp_servers": servers}


def _args_match(expected: Any, actual: Any) -> bool:
    """True when ``actual`` contains ``expected`` (dict keys are a subset; other values compare equal)."""
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            k in actual and _args_match(v, actual[k]) for k, v in expected.items()
        )
    return expected == actual


def _mock_entries(mocks: Any, tool_name: str) -> List[Any]:
    if not isinstance(mocks, dict) or tool_name not in mocks:
        return []
    entries = mocks[tool_name]
    return entries if isinstance(entries, list) else [entries]


def resolve_tool_mock(tool_name: str, args: Dict[str, Any], *mock_sources: Any) -> Tuple[bool, str]:
    """Find the mock result for a tool call; the first matching entry across ``mock_sources`` wins.

    An entry is a plain value (always matches) or a mapping with an optional
    ``match`` (subset of the call arguments) and a ``result`` or ``error``.
    Returns ``(found, text_returned_to_the_model)``.
    """
    for source in mock_sources:
        for entry in _mock_entries(source, tool_name):
            if isinstance(entry, dict) and ("result" in entry or "error" in entry or "match" in entry):
                if not _args_match(entry.get("match") or {}, args):
                    continue
                if "error" in entry:
                    return True, f"Error: {entry['error']}"
                value = entry.get("result")
            else:
                value = entry
            if isinstance(value, str):
                return True, value
            return True, json.dumps(value, ensure_ascii=False)
    return False, (
        f"Error: no mock result for tool '{tool_name}' with arguments "
        f"{json.dumps(args, ensure_ascii=False, sort_keys=True)}"
    )


def collect_tool_calls(messages: List[Any]) -> List[Dict[str, Any]]:
    """Extract ``[{name, args, result}]`` tool calls, in order, from a pydantic-ai message history."""
    from pydantic_ai.messages import ModelRequest, ModelResponse, ToolCallPart, ToolReturnPart

    returns: Dict[str, Any] = {}
    for msg in messages:
        if isinstance(msg, ModelRequest):
            for part in msg.parts:
                if isinstance(part, ToolReturnPart):
                    returns[part.tool_call_id] = part.content

    calls: List[Dict[str, Any]] = []
    for msg in messages:
        if isinstance(msg, ModelResponse):
            for part in msg.parts:
                if isinstance(part, ToolCallPart):
                    try:
                        args = part.args_as_dict()
                    except Exception:
                        args = {"_raw": part.args}
                    result = returns.get(part.tool_call_id)
                    calls.append(
                        {
                            "name": part.tool_name,
                            "args": args,
                            "result": result if isinstance(result, (str, int, float, bool, type(None))) else str(result),
                        }
                    )
    return calls


_ENV_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _expand_env_refs(value: str, where: str) -> str:
    """Replace ``${VAR}`` with environment values; raise when a referenced variable is unset or empty."""

    def _sub(match: "re.Match[str]") -> str:
        name = match.group(1)
        resolved = os.environ.get(name, "")
        if not resolved.strip():
            raise RuntimeError(f"{where}: environment variable {name} is not set")
        return resolved

    return _ENV_REF.sub(_sub, value)


def _live_toolsets(servers: List[Dict[str, Any]]) -> List[Any]:
    try:
        from pydantic_ai.mcp import MCPToolset
    except ImportError as exc:
        raise RuntimeError(
            "--live-tools needs the MCP client: add 'pydantic-ai-slim[mcp]' to the difycult environment "
            "(e.g. reinstall with `uv tool install --with 'pydantic-ai-slim[mcp]' <difycult source>`)."
        ) from exc

    toolsets: List[Any] = []
    for server in servers:
        kwargs: Dict[str, Any] = {}
        token_env = str(server.get("bearer_token_env") or "").strip()
        if token_env:
            token = os.environ.get(token_env, "").strip()
            if not token:
                raise RuntimeError(f"MCP server {server['url']}: environment variable {token_env} is not set")
            kwargs["auth"] = token
        headers = server.get("headers")
        if isinstance(headers, dict) and headers:
            kwargs["headers"] = {
                str(k): _expand_env_refs(str(v), f"MCP server {server['url']} header {k}") for k, v in headers.items()
            }
        toolsets.append(MCPToolset(str(server["url"]), **kwargs))
    return toolsets


def execute_agent_node_call(
    node_info: Dict[str, Any],
    inputs: Any,
    *,
    model_spec: Any,
    fixture: Optional[Dict[str, Any]] = None,
    live_tools: bool = False,
) -> str:
    """Run an Agent node in isolation and return its final text.

    Tools return fixture mocks unless ``live_tools`` connects to the fixture's
    ``mcp_servers``. The calls made are recorded as the ``tool_calls`` eval
    attribute (and unmocked ones as ``unmocked_tool_calls``).
    """
    from pydantic_ai import Agent, Tool
    from pydantic_ai.usage import UsageLimits

    from difycult.llm.prompts import render_llm_messages

    prompt_inputs: Any = dict(inputs) if isinstance(inputs, dict) else inputs
    case_mocks = prompt_inputs.pop(TOOL_MOCKS_KEY, None) if isinstance(prompt_inputs, dict) else None
    fixture = fixture or {"mocks": {}, "mcp_servers": []}

    messages = render_llm_messages(node_info, prompt_inputs)
    system_parts = [m["text"] for m in messages if m["role"] == "system" and m["text"]]
    user_parts = [m["text"] for m in messages if m["role"] != "system" and m["text"]]

    dp_cfg = (node_info.get("dotprompt") or {}).get("config")
    raw_params = dp_cfg if isinstance(dp_cfg, dict) else ((node_info.get("model") or {}).get("completion_params") or {})
    params = normalize_dotprompt_config(raw_params)
    model_settings = {k: params[k] for k in ("temperature", "max_tokens", "top_p") if params.get(k) is not None}

    unmocked: List[Dict[str, Any]] = []
    tools: List[Any] = []
    toolsets: List[Any] = []

    skill_tracker: Dict[str, Any] = {"activated_skills": [], "skill_files_read": []}
    skill_records = _load_agent_node_skills(node_info)
    if skill_records:
        from difycult.agent_skills.runtime import build_skill_catalog_prompt, build_skill_tools

        catalog = build_skill_catalog_prompt(skill_records)
        if catalog:
            system_parts.append(catalog)
        tools.extend(build_skill_tools(skill_records, skill_tracker))

    if live_tools:
        if not fixture.get("mcp_servers"):
            raise RuntimeError(
                f"--live-tools: no mcp_servers configured in {tools_fixture_rel_path(node_info['slug'])}"
            )
        toolsets = _live_toolsets(fixture["mcp_servers"])
    else:
        for definition in node_info.get("tools") or []:
            tools.append(
                Tool.from_schema(
                    _make_mock_tool(definition["name"], case_mocks, fixture.get("mocks"), unmocked),
                    name=definition["name"],
                    description=definition["description"],
                    json_schema=definition["parameters"],
                )
            )

    max_iterations = node_info.get("max_iterations")
    try:
        agent = Agent(
            model=model_spec,
            instructions="\n\n".join(system_parts) if system_parts else None,
            tools=tools,
            toolsets=toolsets or None,
            model_settings=model_settings or None,
        )
        result = agent.run_sync(
            "\n\n".join(user_parts),
            usage_limits=UsageLimits(request_limit=max_iterations) if max_iterations else None,
        )
    except ImportError as exc:
        raise RuntimeError(
            f"Missing LLM provider SDK for '{model_spec}'. Install e.g. 'difycult[openai]', "
            f"'difycult[google]', or 'difycult[all-llm]'. ({exc})"
        ) from exc

    all_calls = collect_tool_calls(result.all_messages())
    if skill_records:
        set_eval_attribute("activated_skills", skill_tracker["activated_skills"])
        set_eval_attribute("skill_files_read", skill_tracker["skill_files_read"])
        all_calls = [c for c in all_calls if c["name"] not in ("activate_skill", "read_skill_file")]
    set_eval_attribute("tool_calls", all_calls)
    if not live_tools:
        set_eval_attribute("unmocked_tool_calls", unmocked)
    return str(result.output)


def _load_agent_node_skills(node_info: Dict[str, Any]) -> List[Dict[str, Any]]:
    skills_meta = node_info.get("skills") or []
    if not skills_meta:
        return []
    from difycult.agent_skills.runtime import load_skill_record

    records: List[Dict[str, Any]] = []
    for sk in skills_meta:
        sdir = sk.get("skill_dir") if isinstance(sk, dict) else None
        if sdir and os.path.isdir(sdir):
            records.append(load_skill_record(sdir))
    return records


def _make_mock_tool(name: str, case_mocks: Any, node_mocks: Any, unmocked: List[Dict[str, Any]]):
    def _mock_tool(**kwargs: Any) -> str:
        found, text = resolve_tool_mock(name, kwargs, case_mocks, node_mocks)
        if not found:
            unmocked.append({"name": name, "args": kwargs})
        return text

    return _mock_tool


def _call_matches(spec: Any, call: Dict[str, Any]) -> bool:
    if isinstance(spec, str):
        return call.get("name") == spec
    if not isinstance(spec, dict):
        return False
    if spec.get("name") is not None and call.get("name") != spec["name"]:
        return False
    return _args_match(spec.get("args") or {}, call.get("args") or {})


def _describe(spec: Any) -> str:
    if isinstance(spec, dict) and spec.get("args"):
        return f"{spec.get('name')}({json.dumps(spec['args'], ensure_ascii=False, sort_keys=True)})"
    return str(spec.get("name") if isinstance(spec, dict) else spec)


def _match_calls(expected: List[Any], actual: List[Dict[str, Any]]) -> Dict[int, int]:
    """Maximum bipartite matching of expected specs to distinct actual calls (spec index -> call index).

    Unlike greedy first-match, the result does not depend on spec order, so a
    generic spec (``search_docs``) never steals the only call a more specific spec
    (``{name: search_docs, args: {...}}``) could match.
    """
    call_for_spec: Dict[int, int] = {}
    spec_for_call: Dict[int, int] = {}

    def _augment(si: int, seen: set[int]) -> bool:
        for ci, call in enumerate(actual):
            if ci in seen or not _call_matches(expected[si], call):
                continue
            seen.add(ci)
            if ci not in spec_for_call or _augment(spec_for_call[ci], seen):
                call_for_spec[si] = ci
                spec_for_call[ci] = si
                return True
        return False

    for si in range(len(expected)):
        _augment(si, set())
    return call_for_spec


@dataclass
class ToolCalls(Evaluator[Any, Any, Any]):
    """Judge an Agent node's tool-call sequence (recorded in the ``tool_calls`` eval attribute).

    * ``calls``: expected calls, each a tool name or ``{name, args}`` (``args`` is a subset match);
    * ``ordered``: expected calls must occur in this order (other calls may sit between them);
    * ``allow_extra``: when false, no calls besides the expected ones are allowed;
    * ``counts``: per-tool call count, an exact int or ``{min, max}``;
    * ``forbidden``: tools that must not be called;
    * ``max_total``: upper bound on the number of tool calls.
    """

    calls: Optional[List[Any]] = None
    ordered: bool = False
    allow_extra: bool = True
    counts: Optional[Dict[str, Any]] = None
    forbidden: Optional[List[str]] = None
    max_total: Optional[int] = None
    evaluation_name: Optional[str] = field(default=None)

    def evaluate(self, ctx: EvaluatorContext[Any, Any, Any]) -> EvaluationReason:
        actual = (ctx.attributes or {}).get("tool_calls")
        if not isinstance(actual, list):
            return EvaluationReason(value=False, reason="No tool calls were recorded (is this an Agent node?)")

        problems: List[str] = []
        expected = list(self.calls or [])
        used: set[int] = set()
        if self.ordered:
            pos = 0
            for spec in expected:
                while pos < len(actual) and not _call_matches(spec, actual[pos]):
                    pos += 1
                if pos >= len(actual):
                    problems.append(f"expected call {_describe(spec)} not found in order")
                    break
                used.add(pos)
                pos += 1
        else:
            assignment = _match_calls(expected, actual)
            used = set(assignment.values())
            for idx, spec in enumerate(expected):
                if idx not in assignment:
                    problems.append(f"expected call {_describe(spec)} not found")

        if not self.allow_extra:
            extra = [actual[i].get("name") for i in range(len(actual)) if i not in used]
            if extra:
                problems.append(f"unexpected extra call(s): {extra}")

        names = [c.get("name") for c in actual]
        for tool_name, bound in (self.counts or {}).items():
            n = names.count(tool_name)
            if isinstance(bound, dict):
                lo, hi = bound.get("min"), bound.get("max")
                if (lo is not None and n < lo) or (hi is not None and n > hi):
                    problems.append(f"{tool_name} called {n} time(s), expected min={lo} max={hi}")
            elif n != bound:
                problems.append(f"{tool_name} called {n} time(s), expected {bound}")

        called_forbidden = sorted({n for n in names if n in set(self.forbidden or [])})
        if called_forbidden:
            problems.append(f"forbidden tool(s) called: {called_forbidden}")

        if self.max_total is not None and len(actual) > self.max_total:
            problems.append(f"{len(actual)} tool calls exceed max_total={self.max_total}")

        if problems:
            return EvaluationReason(value=False, reason="; ".join(problems) + f" (actual: {names})")
        return EvaluationReason(value=True, reason=f"Tool calls OK: {names}")


@dataclass
class ToolMocksCovered(Evaluator[Any, Any, Any]):
    """Fail when the agent called a tool with arguments no mock covers (mocked runs only)."""

    def evaluate(self, ctx: EvaluatorContext[Any, Any, Any]) -> EvaluationReason:
        unmocked = (ctx.attributes or {}).get("unmocked_tool_calls") or []
        if unmocked:
            listed = ", ".join(
                f"{u['name']}({json.dumps(u['args'], ensure_ascii=False, sort_keys=True)})" for u in unmocked
            )
            return EvaluationReason(
                value=False,
                reason=f"Unmocked tool call(s): {listed}. Add entries to the tools fixture or the case's {TOOL_MOCKS_KEY}.",
            )
        return EvaluationReason(value=True, reason="All tool calls were mocked")


from difycult.agent_skills.evaluators import SkillActivated

CUSTOM_EVALUATOR_TYPES = (ToolCalls, ToolMocksCovered, SkillActivated)


__all__ = [
    "CUSTOM_EVALUATOR_TYPES",
    "TOOL_MOCKS_KEY",
    "SkillActivated",
    "ToolCalls",
    "ToolMocksCovered",
    "agent_max_iterations",
    "agent_tool_definitions",
    "agent_v2_tool_definitions",
    "collect_tool_calls",
    "execute_agent_node_call",
    "load_tools_fixture",
    "resolve_tool_mock",
    "tools_fixture_rel_path",
]
