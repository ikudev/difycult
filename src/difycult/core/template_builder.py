"""Building blocks for generator scripts that write a workflow's template.yml in Python.

Hand-editing a large template.yml gets error-prone. A workflow can instead own a small
`workflows/<wf>/make_template.py` that describes the graph in code and calls these helpers:

    from difycult.core.template_builder import Graph, ref, env, load_tool_shapes, run

    def main():
        g = Graph(id_prefix="1797", tools=load_tool_shapes([OUT]), model=MODEL)
        start = g.add(1, {...start node data...}, x=80, y=200)
        n1 = g.code(2, "Parse", "parse", [("raw", [start, "text"], "string")], {"items": "array[object]"}, x=380, y=200)
        g.connect(start, n1)
        ...
        dsl = {..., "workflow": {..., "graph": {"edges": g.edges, "nodes": g.nodes,
                                                 "viewport": apply_layout(g.nodes, LAYOUT, default_viewport)}}}
        dump_template(dsl, OUT)

    if __name__ == "__main__":
        run(main, layout_path=LAYOUT)       # adds --layout-from <studio export.yml>

Node ids are `<id_prefix><num:09d>`, so they stay stable across regenerations (unpack maps files by id).
Layout (positions, sizes, viewport) can be taken from a Dify Studio export via layout.json, so the
canvas arrangement made in Studio survives regeneration. Standard library + PyYAML only.
"""
import argparse
import copy
import json
import os
from typing import Any, Callable, Iterable, Optional

import yaml

from difycult.core.config import (
    MODEL_CONFIG_APP_MODES,
    BlockDumper,
    normalize_app_mode,
)
from difycult.core.package import load_dsl_dict

LAYOUT_KEYS = ("position", "positionAbsolute", "width", "height")
# UI/runtime-only keys dropped when a tool node is used as a shape to copy.
_TOOL_SHAPE_DROP = ("provider_icon", "provider_icon_dark", "selected", "isInIteration", "iteration_id")


def _normalize_prompt_file_ref(prompt_file: str) -> str:
    raw_pf = prompt_file.strip()
    if raw_pf.startswith("@file:"):
        return raw_pf
    if "/" in raw_pf or raw_pf.endswith(".prompt"):
        ref_path = raw_pf if raw_pf.startswith("prompts/") else f"prompts/{raw_pf}"
        return f"@file:{ref_path}"
    return f"@file:prompts/{raw_pf}.prompt"


def user_input_field(
    variable: str,
    field_type: str = "text-input",
    *,
    label: Optional[str] = None,
    required: bool = True,
    default: Any = "",
    max_length: Optional[int] = 256,
    options: Optional[list] = None,
) -> dict:
    """Build one Dify `model_config.user_input_form` entry (e.g. text-input, paragraph, select, number)."""
    wtype = (field_type or "text-input").strip().lower()
    meta: dict[str, Any] = {
        "default": default,
        "label": label or variable,
        "required": bool(required),
        "variable": variable,
    }
    if max_length is not None and wtype in ("text-input", "paragraph"):
        meta["max_length"] = max_length
    if options is not None or wtype == "select":
        meta["options"] = list(options or [])
    return {wtype: meta}


def agent_tool(
    tool_name: str,
    provider_id: str,
    *,
    provider_name: Optional[str] = None,
    provider_type: str = "builtin",
    enabled: bool = True,
    tool_label: Optional[str] = None,
    tool_parameters: Optional[dict] = None,
) -> dict:
    """Build a Dify `model_config.agent_mode.tools` entry for an Agent (`agent-chat`) app."""
    return {
        "enabled": bool(enabled),
        "isDeleted": False,
        "notAuthor": False,
        "provider_id": provider_id,
        "provider_name": provider_name or provider_id,
        "provider_type": provider_type,
        "tool_label": tool_label or tool_name,
        "tool_name": tool_name,
        "tool_parameters": dict(tool_parameters or {}),
    }


def build_model_config_dsl(
    app_name: str,
    *,
    mode: str = "chat",
    model: Optional[dict] = None,
    prompt_file: Optional[str] = None,
    pre_prompt: str = "",
    user_input_form: Optional[list] = None,
    agent_tools: Optional[list] = None,
    agent_strategy: str = "function_call",
    max_iteration: int = 5,
    dsl_version: str = "0.1.5",
    description: str = "",
    icon: Optional[str] = None,
    opening_statement: str = "",
    suggested_questions: Optional[list] = None,
    features: Optional[dict] = None,
) -> dict:
    """Build a Dify `model_config` DSL dict for Chatbot (`chat`), Agent (`agent-chat`), or Completion (`completion`)."""
    app_mode = normalize_app_mode(mode)
    if app_mode not in MODEL_CONFIG_APP_MODES:
        raise ValueError(
            f"build_model_config_dsl() only supports model_config modes {MODEL_CONFIG_APP_MODES}, got '{mode}'"
        )
    default_icons = {"chat": "🤖", "agent-chat": "🕵️", "completion": "✍️"}
    effective_model = dict(model) if isinstance(model, dict) else {
        "completion_params": {"temperature": 0.7},
        "mode": "chat",
        "name": "gpt-4o-mini",
        "provider": "openai",
    }
    effective_pre_prompt = _normalize_prompt_file_ref(prompt_file) if prompt_file else pre_prompt
    is_agent = app_mode == "agent-chat"
    mc: dict[str, Any] = {
        "agent_mode": {
            "enabled": is_agent,
            "max_iteration": int(max_iteration),
            "strategy": agent_strategy if is_agent else "react",
            "tools": list(agent_tools or []),
        },
        "chat_prompt_config": {},
        "completion_prompt_config": {},
        "dataset_configs": {"datasets": {"datasets": []}, "retrieval_model": "multiple"},
        "dataset_query_variable": "",
        "external_data_tools": [],
        "file_upload": {"enabled": False, "number_limits": 3, "allowed_file_types": ["image"]},
        "model": effective_model,
        "more_like_this": {"enabled": False},
        "opening_statement": opening_statement,
        "pre_prompt": effective_pre_prompt,
        "prompt_type": "simple",
        "retriever_resource": {"enabled": False},
        "sensitive_word_avoidance": {"configs": [], "enabled": False, "type": ""},
        "speech_to_text": {"enabled": False},
        "suggested_questions": list(suggested_questions or []),
        "suggested_questions_after_answer": {"enabled": False},
        "text_to_speech": {"enabled": False, "language": "", "voice": ""},
        "user_input_form": list(user_input_form or []),
    }
    if features:
        mc.update(features)
    return {
        "app": {
            "description": description,
            "icon": icon or default_icons.get(app_mode, "🤖"),
            "icon_background": "#FFEAD5",
            "icon_type": "emoji",
            "mode": app_mode,
            "name": app_name,
            "use_icon_as_answer_icon": False,
        },
        "dependencies": [],
        "kind": "app",
        "model_config": mc,
        "version": dsl_version,
    }


def build_agent_package(
    name: str,
    *,
    system_prompt: str = "",
    prompt_file: Optional[str] = None,
    model: Optional[dict] = None,
    skills: Optional[list] = None,
    workspace_skills: Optional[list] = None,
    tools: Optional[list] = None,
    description: str = "",
    role: str = "",
    icon: str = "🤖",
) -> dict:
    """Build a portable Dify Agent V2 ``agent_packages[ref]`` entry."""
    effective_model = dict(model) if isinstance(model, dict) else {
        "plugin_id": "langgenius/openai",
        "model_provider": "langgenius/openai/openai",
        "model": "gpt-4o-mini",
        "model_settings": {"temperature": 0.3},
    }
    effective_prompt = _normalize_prompt_file_ref(prompt_file) if prompt_file else system_prompt
    config_skills: list[dict] = []
    for sk in skills or []:
        if isinstance(sk, dict):
            config_skills.append(dict(sk))
        elif isinstance(sk, str):
            raw = sk.strip()
            sname = os.path.basename(raw.rstrip("/")) if "/" in raw else raw
            ref_path = raw if raw.startswith("@dir:") else (f"@dir:{raw}" if "/" in raw else f"@dir:skills/{raw}")
            config_skills.append(
                {
                    "name": sname,
                    "description": "",
                    "file_kind": "tool_file",
                    "file_id": ref_path,
                    "is_missing": False,
                    "mime_type": "application/zip",
                }
            )
    return {
        "schema_version": 1,
        "metadata": {
            "name": name,
            "description": description,
            "role": role,
            "icon_type": "emoji",
            "icon": icon,
            "icon_background": "#FFEAD5",
        },
        "soul": {
            "schema_version": 1,
            "prompt": {"system_prompt": effective_prompt},
            "tools": {"dify_tools": list(tools or [])},
            "config_skills": config_skills,
            "config_files": [],
            "model": effective_model,
        },
        "workspace_skills": list(workspace_skills or []),
    }


def build_roster_agent_dsl(
    app_name: str,
    *,
    package_ref: str = "agent_1",
    prompt_file: Optional[str] = "agent",
    system_prompt: str = "",
    model: Optional[dict] = None,
    skills: Optional[list] = None,
    workspace_skills: Optional[list] = None,
    tools: Optional[list] = None,
    dsl_version: str = "0.7.0",
    description: str = "",
    role: str = "",
    icon: str = "🤖",
) -> dict:
    """Build a standalone Dify Roster Agent DSL dict (``app.mode: agent``)."""
    pkg = build_agent_package(
        app_name,
        system_prompt=system_prompt,
        prompt_file=prompt_file,
        model=model,
        skills=skills,
        workspace_skills=workspace_skills,
        tools=tools,
        description=description,
        role=role,
        icon=icon,
    )
    return {
        "version": dsl_version,
        "kind": "app",
        "app": {
            "mode": "agent",
            "name": app_name,
            "description": description,
            "icon": icon,
            "icon_background": "#FFEAD5",
            "icon_type": "emoji",
            "use_icon_as_answer_icon": False,
        },
        "agent": {"package_ref": package_ref},
        "agent_packages": {package_ref: pkg},
        "dependencies": [],
    }


# --------------------------------------------------------------------------- references

def ref(node_id: str, var: str) -> str:
    """Text reference to a node output, for prompts / templates / tool parameters."""
    return "{{#" + node_id + "." + var + "#}}"


def env(name: str) -> str:
    """Text reference to a workflow environment variable."""
    return "{{#env." + name + "#}}"


def conv(name: str) -> str:
    """Text reference to a Chatflow conversation variable."""
    return "{{#conversation." + name + "#}}"


def inline_schema(schema: dict) -> dict:
    """Inline `$defs` / `$ref` so a JSON schema is accepted as an LLM structured_output schema."""
    defs = schema.get("$defs") or {}

    def resolve(obj):
        if isinstance(obj, dict):
            if "$ref" in obj:
                return resolve(copy.deepcopy(defs[obj["$ref"].split("/")[-1]]))
            return {k: resolve(v) for k, v in obj.items() if k != "$defs"}
        if isinstance(obj, list):
            return [resolve(x) for x in obj]
        return obj

    return resolve(schema)


# --------------------------------------------------------------------------- inputs

def load_dsl(path: str) -> dict:
    """Load a Dify DSL dict from a .yml/.yaml or .ifpkg export file."""
    return load_dsl_dict(path)


def load_tool_shapes(paths: Iterable[str]) -> dict:
    """Collect tool-node `data` blocks by tool_name from existing DSL files (missing files are skipped).

    Plugin tool nodes carry provider ids, parameter schemas and plugin versions that are impractical to
    write by hand, so generators copy them from a DSL where the tool was added in Studio once (often
    the workflow's own previous template.yml). Later paths override earlier ones.
    """
    tools = {}
    for path in paths:
        if not path or not os.path.isfile(path):
            continue
        for n in load_dsl(path)["workflow"]["graph"]["nodes"]:
            if n["data"].get("type") == "tool":
                data = copy.deepcopy(n["data"])
                for k in _TOOL_SHAPE_DROP:
                    data.pop(k, None)
                tools[data["tool_name"]] = data
    return tools


def env_variables(entries: Iterable[tuple], namespace: str, values: Optional[dict] = None) -> list:
    """Workflow environment_variables entries with stable ids.

    entries: (name, description) pairs. values: non-secret defaults to commit (e.g. {"MODE": "none"});
    everything else is '' and gets injected from .env by `difycult build`.
    """
    import uuid

    values = values or {}
    return [
        {
            "description": desc,
            "id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{namespace}/{name}")),
            "name": name,
            "selector": ["env", name],
            "value": values.get(name, ""),
            "value_type": "string",
        }
        for name, desc in entries
    ]


def conversation_variables(entries: Iterable[tuple], namespace: str) -> list:
    """Chatflow ``workflow.conversation_variables`` entries with stable ids.

    Each entry is ``(name, value_type, default_value)`` or
    ``(name, value_type, default_value, description)``.
    """
    import uuid

    out = []
    for entry in entries:
        if len(entry) == 4:
            name, vtype, default_val, desc = entry
        elif len(entry) == 3:
            name, vtype, default_val = entry
            desc = ""
        else:
            raise ValueError(
                "conversation_variables entries must be (name, value_type, default[, description])"
            )
        out.append(
            {
                "description": desc,
                "id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{namespace}/conversation/{name}")),
                "name": name,
                "selector": ["conversation", name],
                "value": default_val,
                "value_type": vtype,
            }
        )
    return out


# --------------------------------------------------------------------------- graph

class Graph:
    """Nodes + edges of a Dify workflow graph, with factories for the common node types."""

    # Tool parameters whose string values are fixed choices (constant) rather than text (mixed).
    CONSTANT_STRING_PARAMS = ("file_type", "mode", "convert_to", "export_format")

    def __init__(self, id_prefix: str, tools: Optional[dict] = None, model: Optional[dict] = None):
        self.id_prefix = str(id_prefix)
        self.tools = tools or {}
        self.model = model
        self.nodes = []
        self.edges = []
        self.by_id = {}

    def nid(self, num: int) -> str:
        return f"{self.id_prefix}{num:09d}"

    def add(self, num, data: dict, x: float, y: float, width: int = 242, height: int = 90,
            parent_id: Optional[str] = None, node_type: str = "custom", z_index: Optional[int] = None) -> str:
        """Add a node. `num` is an int (id = prefix + num) or a full id string. Returns the node id."""
        nid = self.nid(num) if isinstance(num, int) else str(num)
        if nid in self.by_id:
            raise ValueError(f"duplicate node id {nid} ({data.get('title')})")
        node = {
            "data": data,
            "height": height,
            "id": nid,
            "position": {"x": x, "y": y},
            "positionAbsolute": {"x": x, "y": y},
            "selected": False,
            "sourcePosition": "right",
            "targetPosition": "left",
            "type": node_type,
            "width": width,
        }
        if parent_id:
            node["parentId"] = parent_id
            node["zIndex"] = 1002 if z_index is None else z_index
            data["isInIteration"] = True
            if data.get("type") != "iteration-start":
                data["iteration_id"] = parent_id
        elif z_index is not None:
            node["zIndex"] = z_index
        self.nodes.append(node)
        self.by_id[nid] = node
        return nid

    def connect(self, src: str, dst: str, src_handle: str = "source", iteration_id: Optional[str] = None) -> None:
        """Add an edge. For if-else sources, src_handle is the case_id ('true', ..., or 'false' for else)."""
        edata = {
            "isInIteration": bool(iteration_id),
            "isInLoop": False,
            "sourceType": self.by_id[src]["data"]["type"],
            "targetType": self.by_id[dst]["data"]["type"],
        }
        if iteration_id:
            edata["iteration_id"] = iteration_id
        self.edges.append({
            "data": edata,
            "id": f"{src}-{src_handle}-{dst}-target",
            "source": src,
            "sourceHandle": src_handle,
            "target": dst,
            "targetHandle": "target",
            "type": "custom",
            "zIndex": 1002 if iteration_id else 0,
        })

    # ---- node factories (each returns the new node id)

    def tool(self, num, tool_name: str, title: str, params: dict, configs: Optional[dict] = None,
             x: float = 0, y: float = 0, parent_id: Optional[str] = None) -> str:
        """Plugin tool node copied from a shape in `tools` (see load_tool_shapes).

        params values: a list -> variable selector; a str containing {{#...#}} -> mixed text;
        anything else -> constant (strings in CONSTANT_STRING_PARAMS) or mixed text (other strings).
        """
        if tool_name not in self.tools:
            raise KeyError(f"no tool shape for '{tool_name}'; add the tool once in Studio and pass that DSL to load_tool_shapes")
        data = copy.deepcopy(self.tools[tool_name])
        data["title"] = title
        tp = data["tool_parameters"]
        for k, v in params.items():
            if isinstance(v, list):
                tp[k] = {"type": "variable", "value": v}
            elif isinstance(v, str) and "{{#" in v:
                tp[k] = {"type": "mixed", "value": v}
            else:
                constant = not isinstance(v, str) or k in self.CONSTANT_STRING_PARAMS
                tp[k] = {"type": "constant" if constant else "mixed", "value": v}
        for k, v in (configs or {}).items():
            data["tool_configurations"][k] = {"type": "constant", "value": v}
        return self.add(num, data, x, y, parent_id=parent_id)

    def code(self, num, title: str, file: str, variables: list, outputs: dict, x: float = 0, y: float = 0,
             parent_id: Optional[str] = None, default: Optional[dict] = None) -> str:
        """Code node backed by nodes/<file>.py.

        variables: [(arg_name, value_selector, value_type)] in main()'s argument order.
        outputs: {name: type}. default: {output: value} -> on error, continue with these values.
        """
        data = {
            "code": f"@file:nodes/{file}.py",
            "code_language": "python3",
            "desc": "",
            "outputs": {k: {"children": None, "type": t} for k, t in outputs.items()},
            "selected": False,
            "title": title,
            "type": "code",
            "variables": [{"value_selector": sel, "value_type": t, "variable": name} for name, sel, t in variables],
        }
        if default is not None:
            data["error_strategy"] = "default-value"
            data["default_value"] = [{"key": k, "type": outputs[k], "value": v} for k, v in default.items()]
        return self.add(num, data, x, y, height=52, parent_id=parent_id)

    def document_extractor(self, num, title: str, source_id: str, x: float = 0, y: float = 0,
                           parent_id: Optional[str] = None, safe_default: bool = False) -> str:
        """Document extractor reading `<source_id>.files` (array). safe_default: on error, text = []."""
        data = {
            "desc": "",
            "is_array_file": True,
            "selected": False,
            "title": title,
            "type": "document-extractor",
            "variable_selector": [source_id, "files"],
        }
        if safe_default:
            data["error_strategy"] = "default-value"
            data["default_value"] = [{"key": "text", "type": "array[string]", "value": []}]
        return self.add(num, data, x, y, parent_id=parent_id)

    def if_else(self, num, title: str, cases: list, x: float = 0, y: float = 0,
                parent_id: Optional[str] = None) -> str:
        """If/else node. Connect each case with src_handle=<case_id>, the else branch with 'false'."""
        data = {"cases": cases, "desc": "", "selected": False, "title": title, "type": "if-else"}
        return self.add(num, data, x, y, height=120, parent_id=parent_id)

    def llm(self, num, title: str, system_text: str = "", user_text: str = "", x: float = 0, y: float = 0,
            parent_id: Optional[str] = None, schema: Optional[dict] = None, vision_selector: Optional[list] = None,
            model: Optional[dict] = None, prompt_file: Optional[str] = None,
            memory: Optional[dict] = None) -> str:
        """LLM node (Dotprompt file or system + user prompt). On error it continues with '{}' (schema) or ''.

        prompt_file: optional slug or path (e.g. 'l1_summarize' -> '@file:prompts/l1_summarize.prompt').
        schema: enables structured output. vision_selector: file selector to send as images.
        model: overrides the Graph's default model. memory: Chatflow conversation memory config.
        """
        model = model or self.model
        if model is None:
            raise ValueError("llm(): pass model= or create Graph(model=...)")
        n = num if isinstance(num, int) else 0
        if prompt_file is not None:
            prompt_template: Any = _normalize_prompt_file_ref(prompt_file)
        else:
            prompt_template = [
                {"id": f"{self.id_prefix}-{n:04d}-0000-0000-000000000001", "role": "system", "text": system_text},
                {"id": f"{self.id_prefix}-{n:04d}-0000-0000-000000000002", "role": "user", "text": user_text},
            ]
        data = {
            "context": {"enabled": False, "variable_selector": []},
            "default_value": [{"key": "text", "type": "string", "value": "{}" if schema is not None else ""}],
            "desc": "",
            "error_strategy": "default-value",
            "model": model,
            "prompt_template": prompt_template,
            "selected": False,
        }
        if schema is not None:
            data["structured_output"] = {"schema": schema}
            data["structured_output_enabled"] = True
        if memory is not None:
            data["memory"] = memory
        data.update({
            "title": title,
            "type": "llm",
            "variables": [],
            "vision": {
                "configs": {"detail": "high", "variable_selector": vision_selector} if vision_selector else {},
                "enabled": bool(vision_selector),
            },
        })
        return self.add(num, data, x, y, height=130, parent_id=parent_id)

    def answer(self, num, title: str, answer: str, x: float = 0, y: float = 0,
               parent_id: Optional[str] = None, variables: Optional[list] = None) -> str:
        """Chatflow Answer node (for `app.mode: advanced-chat`)."""
        data = {
            "answer": answer,
            "desc": "",
            "selected": False,
            "title": title,
            "type": "answer",
            "variables": list(variables) if variables is not None else [],
        }
        return self.add(num, data, x, y, height=103, parent_id=parent_id)

    def assigner(self, num, title: str, items: list, x: float = 0, y: float = 0,
                 parent_id: Optional[str] = None, version: str = "2") -> str:
        """Chatflow Variable Assigner node (`type: assigner`, v2 items schema).

        Each element in `items` may be a raw dict or a tuple `(target, source[, operation])`
        where `target` string `'var'` normalizes to `['conversation', 'var']` and `source` list
        maps to `input_type='variable'` (non-list -> `'constant'`).
        """
        normalized_items = []
        for item in items:
            if isinstance(item, dict):
                normalized_items.append(dict(item))
            elif isinstance(item, (tuple, list)) and len(item) in (2, 3):
                target = item[0]
                source = item[1]
                operation = item[2] if len(item) == 3 else "over-write"
                target_sel = ["conversation", str(target)] if isinstance(target, str) else list(target)
                is_var = isinstance(source, list)
                normalized_items.append(
                    {
                        "input_type": "variable" if is_var else "constant",
                        "operation": operation,
                        "value": source,
                        "variable_selector": target_sel,
                    }
                )
            else:
                raise ValueError(
                    "assigner items must be dicts or (target, source[, operation]) tuples"
                )
        data = {
            "desc": "",
            "items": normalized_items,
            "selected": False,
            "title": title,
            "type": "assigner",
            "version": str(version),
        }
        return self.add(num, data, x, y, height=90, parent_id=parent_id)

    def agent_v2(
        self,
        num,
        title: str,
        package_ref: str,
        *,
        workflow_prompt: str = "",
        prompt_file: Optional[str] = None,
        binding_type: str = "inline_agent",
        mode: str = "tell_agent_what_to_do",
        declared_outputs: Optional[list] = None,
        x: float = 0,
        y: float = 0,
        parent_id: Optional[str] = None,
    ) -> str:
        """Dify Agent V2 node (``type: agent``, ``version: '2'``, ``agent_node_kind: dify_agent``)."""
        effective_prompt = _normalize_prompt_file_ref(prompt_file) if prompt_file else workflow_prompt
        data = {
            "desc": "",
            "selected": False,
            "title": title,
            "type": "agent",
            "version": "2",
            "agent_node_kind": "dify_agent",
            "agent_binding": {
                "binding_type": binding_type,
                "package_ref": package_ref,
            },
            "agent_job": {
                "schema_version": 1,
                "mode": mode,
                "workflow_prompt": effective_prompt,
                "continue_agent_session": True,
                "declared_outputs": list(declared_outputs or []),
            },
        }
        return self.add(num, data, x, y, height=120, parent_id=parent_id)


# --------------------------------------------------------------------------- layout

def extract_layout(export_path: str, layout_path: str) -> None:
    """Save node positions/sizes and the viewport of a Dify Studio export to layout_path (JSON)."""
    graph = load_dsl(export_path)["workflow"]["graph"]
    layout = {
        "source": os.path.basename(export_path),
        "viewport": graph.get("viewport"),
        "nodes": {
            str(n["id"]): {"title": n["data"].get("title", ""), **{k: n[k] for k in LAYOUT_KEYS if k in n}}
            for n in graph["nodes"]
        },
    }
    with open(layout_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(layout, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")
    print(f"[layout] {len(layout['nodes'])} nodes from {export_path} -> {layout_path}")


def apply_layout(nodes: list, layout_path: str, default_viewport: dict) -> dict:
    """Override node positions/sizes from layout_path if it exists; return the viewport to use.

    Nodes missing from the layout (e.g. newly added ones) keep the coordinates given in the script.
    """
    if not os.path.isfile(layout_path):
        return default_viewport
    with open(layout_path, encoding="utf-8") as f:
        layout = json.load(f)
    saved = layout.get("nodes", {})
    applied = 0
    for node in nodes:
        entry = saved.get(node["id"])
        if entry:
            node.update({k: entry[k] for k in LAYOUT_KEYS if k in entry})
            applied += 1
    ids = {n["id"] for n in nodes}
    stale = [f"{i} {v.get('title', '')}" for i, v in saved.items() if i not in ids]
    print(f"[layout] {os.path.basename(layout_path)} applied to {applied}/{len(nodes)} nodes"
          + (f"; {len(nodes) - applied} use the script's x/y" if applied < len(nodes) else ""))
    if stale:
        print(f"[layout] {len(stale)} entries in {os.path.basename(layout_path)} match no node: {', '.join(stale)}")
    return layout.get("viewport") or default_viewport


# --------------------------------------------------------------------------- output

class TemplateDumper(BlockDumper):
    """template.yml style: indented block lists, double quotes when quoting is needed,
    literal blocks (|) for multi-line strings, no wrapping of one-line strings."""

    def increase_indent(self, flow=False, indentless=False):
        return super().increase_indent(flow, False)

    def choose_scalar_style(self):
        style = super().choose_scalar_style()
        return '"' if style == "'" else style


def dump_template(dsl: dict, out_path: str, sort_keys: bool = False) -> None:
    """Write the DSL. sort_keys=True orders every mapping like Dify's own exports do."""
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        yaml.dump(dsl, f, Dumper=TemplateDumper, allow_unicode=True, sort_keys=sort_keys, width=4096)


write_template = dump_template


def run(main: Callable[[], None], layout_path: str, description: str = "Generate template.yml.") -> None:
    """Entry point for make_template.py: optional --layout-from <export.yml|export.ifpkg>, then main()."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--layout-from", metavar="DSL_OR_IFPKG",
                        help="Dify Studio export (.yml/.yaml or .ifpkg) whose node layout is saved to layout.json before generating")
    args = parser.parse_args()
    if args.layout_from:
        extract_layout(args.layout_from, layout_path)
    main()
