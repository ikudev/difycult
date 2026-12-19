"""Google Dotprompt (.prompt) parsing, extraction, rendering, and Dify DSL compilation."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import os
import posixpath
import re
from typing import Any, Coroutine, Dict, List, Optional, Tuple, TypeVar

import yaml
from dotpromptz import DataArgument, Dotprompt, ParsedPrompt, PromptMetadata, TextPart
from dotpromptz._errors import DotpromptError, FrontmatterError

from difycult.core.config import BlockDumper, extract_user_input_form_vars

_T = TypeVar("_T")

DIFY_TEMPLATE_REF = re.compile(r"\{\{#([A-Za-z0-9_\-]+(?:\.[A-Za-z0-9_.\-]+)?)#\}\}")
ENV_CONTEXT_REF = re.compile(r"@env\.([A-Za-z0-9_]+)")
_HB_COMMENT_LONG = re.compile(r"\{\{!--.*?--\}\}", re.DOTALL)
_HB_COMMENT_SHORT = re.compile(r"\{\{!.*?\}\}", re.DOTALL)
_HB_TAG = re.compile(r"\{\{\{(.*?)\}\}\}|\{\{(.*?)\}\}", re.DOTALL)
_HB_STR_LITERAL = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'')
_HB_BLOCK_PARAMS = re.compile(r"\bas\s*\|([^|]+)\|")
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

_HB_KEYWORDS = {
    "role",
    "history",
    "media",
    "section",
    "json",
    "if",
    "unless",
    "each",
    "with",
    "lookup",
    "log",
    "ifEquals",
    "unlessEquals",
    "else",
    "this",
    "true",
    "false",
    "null",
    "undefined",
}

_DIFY_PROVIDER_TO_DP_PREFIX = {
    "openai": "openai",
    "langgenius/openai/openai": "openai",
    "google": "googleai",
    "gemini": "googleai",
    "langgenius/gemini/google": "googleai",
    "anthropic": "anthropic",
    "langgenius/anthropic/anthropic": "anthropic",
    "groq": "groq",
    "mistral": "mistral",
    "cohere": "cohere",
}

_DP_PREFIX_TO_DIFY_PROVIDER = {
    "openai": "openai",
    "googleai": "google",
    "google-gla": "google",
    "vertexai": "google",
    "anthropic": "anthropic",
    "groq": "groq",
    "mistral": "mistral",
    "cohere": "cohere",
}

_DP_PREFIX_TO_PYDANTIC = {
    "openai": "openai",
    "googleai": "google-gla",
    "google-gla": "google-gla",
    "gemini": "google-gla",
    "anthropic": "anthropic",
    "groq": "groq",
    "mistral": "mistral",
    "cohere": "cohere",
}

_DP_CONFIG_KEY_MAP = {
    "maxOutputTokens": "max_tokens",
    "topP": "top_p",
    "topK": "top_k",
    "stopSequences": "stop",
}


def _run_async(coro: Coroutine[Any, Any, _T]) -> _T:
    """Execute an async dotpromptz coroutine safely from synchronous code."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _canonical_dp_prefix(provider: str) -> str:
    norm = provider.strip().lower()
    if norm in _DIFY_PROVIDER_TO_DP_PREFIX:
        return _DIFY_PROVIDER_TO_DP_PREFIX[norm]
    for key, mapped in _DIFY_PROVIDER_TO_DP_PREFIX.items():
        if key in norm:
            return mapped
    return provider.strip()


def dify_model_to_dotprompt(model_cfg: Dict[str, Any]) -> Optional[str]:
    """Convert a Dify node ``data.model`` dict to a Dotprompt ``provider/name`` string."""
    name = str((model_cfg or {}).get("name") or "").strip()
    if not name:
        return None
    if "/" in name:
        return name
    provider = str((model_cfg or {}).get("provider") or "").strip()
    if not provider:
        return name
    prefix = _canonical_dp_prefix(provider)
    return f"{prefix}/{name}"


def dotprompt_model_to_pydantic(dp_model: Optional[str]) -> Optional[str]:
    """Convert a Dotprompt ``model`` string (e.g. ``googleai/gemini-2.5-flash``) to pydantic-ai format."""
    if not dp_model or not str(dp_model).strip():
        return None
    raw = str(dp_model).strip()
    if ":" in raw and "/" not in raw:
        return raw
    if "/" not in raw:
        return raw
    prefix, name = raw.split("/", 1)
    mapped = _DP_PREFIX_TO_PYDANTIC.get(prefix.lower(), prefix.lower())
    return f"{mapped}:{name}"


def normalize_dotprompt_config(config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Normalize Dotprompt ``config`` keys (camelCase or snake_case) into Dify ``completion_params``."""
    if not isinstance(config, dict):
        return {}
    normalized: Dict[str, Any] = {}
    for k, v in config.items():
        dst = _DP_CONFIG_KEY_MAP.get(k, k)
        normalized[dst] = v
    return normalized


def dotprompt_model_to_dify(
    dp_model: Optional[str],
    existing_model: Optional[Dict[str, Any]],
    *,
    dify_provider: Optional[str] = None,
    dify_mode: Optional[str] = None,
    dp_config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Merge Dotprompt frontmatter model/config fields back into Dify ``data.model``."""
    out: Dict[str, Any] = dict(existing_model) if isinstance(existing_model, dict) else {}

    if dp_model and str(dp_model).strip():
        raw = str(dp_model).strip()
        if dify_provider and raw.startswith(f"{dify_provider}/"):
            out["provider"] = dify_provider
            out["name"] = raw[len(dify_provider) + 1 :]
        elif "/" in raw:
            prefix, name = raw.split("/", 1)
            out["name"] = name
            if dify_provider and _canonical_dp_prefix(dify_provider).lower() == prefix.lower():
                out["provider"] = dify_provider
            else:
                out["provider"] = _DP_PREFIX_TO_DIFY_PROVIDER.get(prefix.lower(), prefix)
        elif ":" in raw:
            prefix, name = raw.split(":", 1)
            out["name"] = name
            if dify_provider and _canonical_dp_prefix(dify_provider).lower() == prefix.lower():
                out["provider"] = dify_provider
            else:
                out["provider"] = _DP_PREFIX_TO_DIFY_PROVIDER.get(prefix.lower(), prefix)
        else:
            out["name"] = raw
            if dify_provider and "provider" not in out:
                out["provider"] = dify_provider
    elif dify_provider and "provider" not in out:
        out["provider"] = dify_provider

    if dify_mode:
        out["mode"] = dify_mode

    if isinstance(dp_config, dict):
        out["completion_params"] = normalize_dotprompt_config(dp_config)

    return out


def _picoschema_from_value_type(value_type: str) -> str:
    otype = (value_type or "").strip().lower()
    if otype == "number":
        return "number"
    if otype == "boolean":
        return "boolean"
    if otype == "object":
        return "object"
    if otype == "array[string]":
        return "string[]"
    if otype == "array[number]":
        return "number[]"
    if otype == "array[object]":
        return "object[]"
    if otype.startswith("array"):
        return "any[]"
    return "string"


def _infer_picoschema_type_for_selector(
    root: str,
    var: str,
    nodes_by_id: Dict[str, Dict[str, Any]],
    context_cfg: Any,
    conv_vars_by_name: Optional[Dict[str, Dict[str, Any]]] = None,
) -> str:
    """Infer a concise Picoschema type string from upstream Dify node or conversation_variables metadata."""
    if root == "context" and var == "context" and isinstance(context_cfg, dict):
        sel = context_cfg.get("variable_selector")
        if isinstance(sel, list) and len(sel) >= 2:
            root, var = str(sel[0]), str(sel[1])
        else:
            return "string"

    if root == "conversation":
        top = var.split(".")[0]
        cv = (conv_vars_by_name or {}).get(top)
        if isinstance(cv, dict):
            return _picoschema_from_value_type(str(cv.get("value_type") or ""))
        return "string"

    node = nodes_by_id.get(root)
    if not isinstance(node, dict):
        return "string"
    data = node.get("data") or {}
    ntype = data.get("type")

    if ntype == "start":
        for v in data.get("variables") or []:
            if isinstance(v, dict) and str(v.get("variable") or "") == var:
                vtype = str(v.get("type") or "").lower()
                if vtype == "number":
                    return "number"
                if vtype == "checkbox":
                    return "boolean"
                if vtype.startswith("array"):
                    return "any[]"
                if vtype == "object":
                    return "object"
                return "string"
    elif ntype == "code":
        outputs = data.get("outputs") or {}
        top = var.split(".")[0]
        if isinstance(outputs, dict) and isinstance(outputs.get(top), dict):
            return _picoschema_from_value_type(str(outputs[top].get("type") or ""))
    return "string"


def _make_alias(root: str, var: str, leaf_counts: Dict[str, int], used_aliases: set[str]) -> str:
    leaf = re.sub(r"[^A-Za-z0-9_]+", "_", var).strip("_") or "input"
    if not leaf[0].isalpha() and leaf[0] != "_":
        leaf = f"v_{leaf}"

    if leaf_counts.get(leaf, 0) == 1 and leaf not in _HB_KEYWORDS:
        base = leaf
    else:
        clean_root = re.sub(r"[^A-Za-z0-9_]+", "_", root).strip("_") or "node"
        base = f"n{clean_root}_{leaf}"

    candidate = base
    counter = 2
    while candidate in used_aliases or candidate in _HB_KEYWORDS or not _IDENT_RE.match(candidate):
        candidate = f"{base}_{counter}"
        counter += 1
    used_aliases.add(candidate)
    return candidate


def _dify_role_to_dotprompt(role: str) -> str:
    r = (role or "user").strip().lower()
    if r == "assistant":
        return "model"
    if r in ("system", "user", "model"):
        return r
    return r


def _dotprompt_role_to_dify(role: str) -> str:
    r = (role or "user").strip().lower()
    if r == "model":
        return "assistant"
    return r


def _alias_dify_refs(
    texts: List[str],
    *,
    graph_nodes: Optional[List[Dict[str, Any]]] = None,
    conversation_variables: Optional[List[Dict[str, Any]]] = None,
    context_cfg: Any = None,
) -> Tuple[Dict[str, str], Dict[str, str], Dict[str, str]]:
    """Map Dify ``{{#root.var#}}`` tokens in ``texts`` to Handlebars aliases.

    Returns ``(token_replacements, dify_inputs, input_schema)``: the Handlebars
    replacement for each raw token, the ``dify.inputs`` alias -> selector map, and
    the Picoschema type inferred for each alias.
    """
    nodes_by_id = {str(n.get("id", "")): n for n in (graph_nodes or []) if isinstance(n, dict)}
    conv_vars_by_name = {
        str(cv.get("name")): cv
        for cv in (conversation_variables or [])
        if isinstance(cv, dict) and cv.get("name")
    }

    # Collect unique {{#...#}} tokens in order of appearance
    raw_refs: list[tuple[str, str, str]] = []  # (token, root, var)
    seen_tokens: set[str] = set()
    for text in texts:
        for m in DIFY_TEMPLATE_REF.finditer(text):
            token = m.group(0)
            if token in seen_tokens:
                continue
            seen_tokens.add(token)
            inner = m.group(1)
            if "." in inner:
                root, var = inner.split(".", 1)
            else:
                root, var = inner, inner
            raw_refs.append((token, root, var))

    non_env = [(t, r, v) for t, r, v in raw_refs if r != "env"]
    leaf_counts: Dict[str, int] = {}
    for _, _, v in non_env:
        leaf = re.sub(r"[^A-Za-z0-9_]+", "_", v).strip("_") or "input"
        if not leaf[0].isalpha() and leaf[0] != "_":
            leaf = f"v_{leaf}"
        leaf_counts[leaf] = leaf_counts.get(leaf, 0) + 1

    token_replacements: Dict[str, str] = {}
    dify_inputs: Dict[str, str] = {}
    input_schema: Dict[str, str] = {}
    used_aliases: set[str] = set()

    for token, root, var in raw_refs:
        if root == "env":
            token_replacements[token] = f"{{{{@env.{var}}}}}"
            continue
        alias = _make_alias(root, var, leaf_counts, used_aliases)
        token_replacements[token] = f"{{{{{alias}}}}}"
        selector = "context" if (root == "context" and var == "context") else f"{root}.{var}"
        dify_inputs[alias] = selector
        input_schema[alias] = _infer_picoschema_type_for_selector(
            root,
            var,
            nodes_by_id,
            context_cfg,
            conv_vars_by_name=conv_vars_by_name,
        )
    return token_replacements, dify_inputs, input_schema


def dify_llm_node_to_dotprompt(
    node: Dict[str, Any],
    graph_nodes: Optional[List[Dict[str, Any]]] = None,
    conversation_variables: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """Serialize a Dify LLM node (prompt messages, model, config, structured_output) to `.prompt` format."""
    data = node.get("data") or {}
    pt = data.get("prompt_template")
    is_completion = isinstance(pt, dict)
    raw_messages = [pt] if isinstance(pt, dict) else (pt if isinstance(pt, list) else [])

    token_replacements, dify_inputs, input_schema = _alias_dify_refs(
        [str(msg.get("text") or "") for msg in raw_messages if isinstance(msg, dict)],
        graph_nodes=graph_nodes,
        conversation_variables=conversation_variables,
        context_cfg=data.get("context"),
    )

    model_cfg = data.get("model") if isinstance(data.get("model"), dict) else {}
    frontmatter: Dict[str, Any] = {}

    dp_model = dify_model_to_dotprompt(model_cfg)
    if dp_model:
        frontmatter["model"] = dp_model

    comp_params = model_cfg.get("completion_params")
    if isinstance(comp_params, dict) and comp_params:
        frontmatter["config"] = dict(comp_params)

    if input_schema:
        frontmatter["input"] = {"schema": input_schema}

    structured_enabled = bool(data.get("structured_output_enabled"))
    structured_schema = (data.get("structured_output") or {}).get("schema") if structured_enabled else None
    if structured_enabled and isinstance(structured_schema, dict):
        frontmatter["output"] = {
            "format": "json",
            "schema": structured_schema,
        }

    mode = model_cfg.get("mode")
    if mode:
        frontmatter["dify.mode"] = str(mode)
    else:
        frontmatter["dify.mode"] = "completion" if is_completion else "chat"

    provider = model_cfg.get("provider")
    if provider:
        frontmatter["dify.provider"] = str(provider)

    if dify_inputs:
        frontmatter["dify.inputs"] = dify_inputs

    if not is_completion and raw_messages:
        msg_ids = [msg.get("id") for msg in raw_messages if isinstance(msg, dict)]
        if any(mid is not None for mid in msg_ids):
            frontmatter["dify.message_ids"] = msg_ids

    # Build body
    def _convert_text(raw_text: str) -> str:
        out = raw_text
        for token, replacement in token_replacements.items():
            out = out.replace(token, replacement)
        return out

    if is_completion:
        raw_text = str((raw_messages[0] if raw_messages else {}).get("text") or "")
        body = _convert_text(raw_text).rstrip("\n")
    else:
        blocks: list[str] = []
        for msg in raw_messages:
            if not isinstance(msg, dict):
                continue
            dp_role = _dify_role_to_dotprompt(str(msg.get("role") or "user"))
            msg_text = _convert_text(str(msg.get("text") or ""))
            blocks.append(f'{{{{role "{dp_role}"}}}}\n{msg_text}')
        body = "\n\n".join(blocks)

    fm_yaml = yaml.dump(
        frontmatter,
        Dumper=BlockDumper,
        allow_unicode=True,
        sort_keys=False,
        width=120,
    ).rstrip("\n")
    if body:
        return f"---\n{fm_yaml}\n---\n{body}\n"
    return f"---\n{fm_yaml}\n---\n"


def extract_template_vars_and_env(template: str) -> Tuple[List[str], List[str], List[str]]:
    """Inspect a Handlebars template body for referenced input variable roots, @env names, and raw Dify tokens."""
    raw_dify_tokens = [m.group(0) for m in DIFY_TEMPLATE_REF.finditer(template)]

    cleaned = _HB_COMMENT_LONG.sub("", template)
    cleaned = _HB_COMMENT_SHORT.sub("", cleaned)

    env_vars: List[str] = []
    seen_env: set[str] = set()
    for m in ENV_CONTEXT_REF.finditer(cleaned):
        name = m.group(1)
        if name not in seen_env:
            seen_env.add(name)
            env_vars.append(name)

    block_locals_stack: list[set[str]] = []
    var_roots: List[str] = []
    seen_vars: set[str] = set()

    def _active_locals() -> set[str]:
        active: set[str] = set()
        for s in block_locals_stack:
            active |= s
        return active

    def _record_token(tok: str) -> None:
        tok = tok.strip()
        if not tok or tok.startswith("@") or tok in (".", "..") or tok.startswith("(") or tok.endswith(")"):
            return
        if re.fullmatch(r"-?\d+(?:\.\d+)?", tok):
            return
        root = tok.split(".", 1)[0].split("/", 1)[0]
        if not root or root in _HB_KEYWORDS or root in _active_locals():
            return
        if not _IDENT_RE.match(root):
            return
        if root not in seen_vars:
            seen_vars.add(root)
            var_roots.append(root)

    for tag_match in _HB_TAG.finditer(cleaned):
        raw_expr = tag_match.group(1) if tag_match.group(1) is not None else tag_match.group(2)
        expr = raw_expr.strip()
        if not expr:
            continue
        if expr.startswith("/"):
            if block_locals_stack:
                block_locals_stack.pop()
            continue
        if expr.startswith(">") or expr.startswith("!"):
            continue
        if expr == "else":
            continue

        is_block_open = expr.startswith("#")
        if is_block_open:
            expr = expr[1:].strip()

        # Extract block params `as |item idx|` if present
        locals_added: set[str] = set()
        bp_match = _HB_BLOCK_PARAMS.search(expr)
        if bp_match:
            locals_added = {p.strip() for p in bp_match.group(1).split() if p.strip()}
            expr = expr[: bp_match.start()].strip()
        if is_block_open:
            block_locals_stack.append(locals_added)

        # Strip quoted string literals and named hash arguments `key=val`
        expr_no_strings = _HB_STR_LITERAL.sub(" ", expr)
        tokens = expr_no_strings.split()
        if not tokens:
            continue

        head = tokens[0]
        if is_block_open or head in _HB_KEYWORDS:
            # Helper or block helper: inspect positional arguments and hash values
            for tok in tokens[1:]:
                if "=" in tok:
                    _, val = tok.split("=", 1)
                    _record_token(val)
                else:
                    _record_token(tok)
        else:
            _record_token(head)
            for tok in tokens[1:]:
                if "=" in tok:
                    _, val = tok.split("=", 1)
                    _record_token(val)
                else:
                    _record_token(tok)

    return var_roots, env_vars, raw_dify_tokens


def parse_dotprompt_source(source: str, *, source_name: Optional[str] = None) -> Dict[str, Any]:
    """Parse a `.prompt` string via ``dotpromptz`` and resolve Picoschema + extension fields."""
    dp = Dotprompt()
    parsed: ParsedPrompt[Any] = dp.parse(source, source_name=source_name)
    meta: PromptMetadata[Any] = _run_async(dp.render_metadata(parsed))

    ext = meta.ext if isinstance(meta.ext, dict) else {}
    dify_ext = ext.get("dify") if isinstance(ext.get("dify"), dict) else {}

    raw_dify_inputs = dify_ext.get("inputs") if isinstance(dify_ext.get("inputs"), dict) else {}
    dify_inputs: Dict[str, str] = {str(k): str(v) for k, v in raw_dify_inputs.items()}

    raw_msg_ids = dify_ext.get("message_ids")
    dify_message_ids: Optional[List[Optional[str]]] = (
        [None if mid is None else str(mid) for mid in raw_msg_ids]
        if isinstance(raw_msg_ids, list)
        else None
    )

    input_schema = meta.input.schema if meta.input and isinstance(meta.input.schema, dict) else None
    input_default = meta.input.default if meta.input and isinstance(meta.input.default, dict) else None
    output_format = meta.output.format if meta.output else None
    output_schema = meta.output.schema if meta.output and isinstance(meta.output.schema, dict) else None

    template_vars, env_vars, raw_dify_tokens = extract_template_vars_and_env(parsed.template)
    has_role_tags = bool(re.search(r"\{\{\s*role\s+", parsed.template))

    return {
        "source_path": source_name,
        "source": source,
        "parsed": parsed,
        "metadata": meta,
        "model": meta.model,
        "config": dict(meta.config) if isinstance(meta.config, dict) else None,
        "input_schema": input_schema,
        "input_default": input_default,
        "output_format": output_format,
        "output_schema": output_schema,
        "dify_ext": dify_ext,
        "dify_inputs": dify_inputs,
        "dify_mode": str(dify_ext["mode"]) if dify_ext.get("mode") else None,
        "dify_provider": str(dify_ext["provider"]) if dify_ext.get("provider") else None,
        "dify_message_ids": dify_message_ids,
        "template_vars": template_vars,
        "env_vars": env_vars,
        "raw_dify_tokens": raw_dify_tokens,
        "has_role_tags": has_role_tags,
    }


def parse_dotprompt_file(prompt_path: str) -> Dict[str, Any]:
    """Read and parse a `.prompt` file from disk."""
    with open(prompt_path, encoding="utf-8") as f:
        source = f.read()
    return parse_dotprompt_source(source, source_name=prompt_path)


def _rendered_messages_to_dicts(rendered_messages: list[Any], *, dify_roles: bool = False) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    for msg in rendered_messages:
        role_val = msg.role.value if hasattr(msg.role, "value") else str(msg.role)
        role = _dotprompt_role_to_dify(role_val) if dify_roles else str(role_val)
        text = "".join(p.text for p in msg.content if isinstance(p, TextPart)).strip("\n")
        out.append({"role": role, "text": text})
    return out


def render_dotprompt_messages(
    source: str,
    inputs: Any,
    *,
    env: Optional[Dict[str, str]] = None,
    source_name: Optional[str] = None,
) -> List[Dict[str, str]]:
    """Render a `.prompt` template with runtime inputs and environment variables via ``dotpromptz``."""
    info = parse_dotprompt_source(source, source_name=source_name)
    raw_map: Dict[str, Any] = dict(inputs) if isinstance(inputs, dict) else {"input": inputs}

    dify_inputs: Dict[str, str] = info["dify_inputs"]
    input_schema = info.get("input_schema") or {}
    schema_props = input_schema.get("properties") if isinstance(input_schema.get("properties"), dict) else {}
    schema_required = [str(k) for k in (input_schema.get("required") or [])]
    defaults = info.get("input_default") or {}

    expected_keys: list[str] = []
    for k in list(dify_inputs.keys()) + list(schema_props.keys()) + info["template_vars"]:
        if k not in expected_keys:
            expected_keys.append(k)

    resolved: Dict[str, Any] = dict(raw_map)
    # Map selector keys (e.g. "1001.query") -> alias ("query") if caller supplied selector
    for alias, selector in dify_inputs.items():
        if alias not in resolved and selector in raw_map:
            resolved[alias] = raw_map[selector]

    # Single-input ergonomic fallback when caller passed a 1-key dict
    if len(expected_keys) == 1 and len(raw_map) == 1 and expected_keys[0] not in resolved:
        resolved[expected_keys[0]] = next(iter(raw_map.values()))

    required_keys: list[str] = []
    for k in expected_keys:
        # Respect optionality from schema when schema defines properties; otherwise require dify_inputs/template_vars
        is_required = (k in schema_required) if schema_props else True
        if not schema_props and k in defaults:
            is_required = False
        if k in defaults:
            is_required = False
        if is_required and k not in resolved:
            required_keys.append(k)

    if required_keys:
        details = ", ".join(
            f"{k} ({dify_inputs[k]})" if k in dify_inputs else k for k in required_keys
        )
        label = source_name or "Dotprompt"
        raise ValueError(f"Missing input(s) for '{label}': {details}")

    env_ctx = dict(os.environ) if env is None else dict(env)
    rendered = _run_async(
        Dotprompt().render(
            source,
            DataArgument(input=resolved, context={"env": env_ctx}),
        )
    )
    return _rendered_messages_to_dicts(rendered.messages, dify_roles=False)


def compile_dotprompt_into_dify_node(
    prompt_path: str,
    node_data: Dict[str, Any],
    *,
    info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Render a `.prompt` file back into Dify `{{#root.var#}}` tokens and sync frontmatter into ``node_data``."""
    parsed_info = info if info is not None else parse_dotprompt_file(prompt_path)
    messages = render_dotprompt_with_dify_tokens(parsed_info)

    dify_mode = parsed_info.get("dify_mode")
    existing_model = node_data.get("model") if isinstance(node_data.get("model"), dict) else {}
    existing_mode = existing_model.get("mode")
    is_completion = (
        dify_mode == "completion"
        or (dify_mode is None and existing_mode == "completion" and not parsed_info.get("has_role_tags"))
    )

    if is_completion:
        combined_text = "\n\n".join(m["text"] for m in messages if m["text"] is not None)
        node_data["prompt_template"] = {"text": combined_text}
    else:
        msg_ids = parsed_info.get("dify_message_ids") or []
        dify_messages: List[Dict[str, Any]] = []
        for idx, msg in enumerate(messages):
            entry: Dict[str, Any] = {}
            if idx < len(msg_ids) and msg_ids[idx]:
                entry["id"] = msg_ids[idx]
            entry["role"] = msg["role"]
            entry["text"] = msg["text"]
            dify_messages.append(entry)
        node_data["prompt_template"] = dify_messages

    node_data["model"] = dotprompt_model_to_dify(
        parsed_info.get("model"),
        existing_model,
        dify_provider=parsed_info.get("dify_provider"),
        dify_mode=parsed_info.get("dify_mode"),
        dp_config=parsed_info.get("config"),
    )

    output_format = parsed_info.get("output_format")
    output_schema = parsed_info.get("output_schema")
    if isinstance(output_schema, dict) and output_format in (None, "json"):
        node_data["structured_output_enabled"] = True
        so = node_data.get("structured_output") if isinstance(node_data.get("structured_output"), dict) else {}
        node_data["structured_output"] = {**so, "schema": output_schema}
    elif output_format == "text":
        node_data["structured_output_enabled"] = False

    return parsed_info


def dify_model_config_to_dotprompt(
    model_config: Dict[str, Any],
    *,
    app_mode: str = "chat",
) -> str:
    """Serialize a Dify `model_config` block (`chat`, `agent-chat`, `completion`) to `.prompt` format."""
    mc = model_config if isinstance(model_config, dict) else {}
    raw_pre_prompt = str(mc.get("pre_prompt") or "")
    converted_text = raw_pre_prompt
    dify_inputs: Dict[str, str] = {}

    if "{{#context#}}" in converted_text:
        converted_text = converted_text.replace("{{#context#}}", "{{context}}")
        dify_inputs["context"] = "context"

    form_vars = extract_user_input_form_vars(mc)
    input_schema: Dict[str, str] = {}
    input_defaults: Dict[str, Any] = {}

    for v in form_vars:
        name = str(v.get("variable") or "").strip()
        if not name:
            continue
        vtype = str(v.get("type") or "text-input").strip().lower()
        if vtype == "number":
            input_schema[name] = "number"
        elif vtype == "checkbox":
            input_schema[name] = "boolean"
        elif vtype.startswith("array"):
            input_schema[name] = "any[]"
        elif vtype == "object":
            input_schema[name] = "object"
        else:
            input_schema[name] = "string"
        default_val = v.get("default")
        if default_val not in (None, ""):
            input_defaults[name] = default_val

    template_vars, _, _ = extract_template_vars_and_env(converted_text)
    for tvar in template_vars:
        if tvar == "context" and dify_inputs.get("context") == "context":
            input_schema.setdefault("context", "string")
        else:
            input_schema.setdefault(tvar, "string")

    model_cfg = mc.get("model") if isinstance(mc.get("model"), dict) else {}
    frontmatter: Dict[str, Any] = {}

    dp_model = dify_model_to_dotprompt(model_cfg)
    if dp_model:
        frontmatter["model"] = dp_model

    comp_params = model_cfg.get("completion_params")
    if isinstance(comp_params, dict) and comp_params:
        frontmatter["config"] = dict(comp_params)

    if input_schema or input_defaults:
        input_fm: Dict[str, Any] = {}
        if input_schema:
            input_fm["schema"] = input_schema
        if input_defaults:
            input_fm["default"] = input_defaults
        frontmatter["input"] = input_fm

    dify_mode = model_cfg.get("mode")
    frontmatter["dify.mode"] = str(dify_mode) if dify_mode else "chat"
    provider = model_cfg.get("provider")
    if provider:
        frontmatter["dify.provider"] = str(provider)
    frontmatter["dify.app_mode"] = str(app_mode or "chat")
    if dify_inputs:
        frontmatter["dify.inputs"] = dify_inputs

    clean_body = converted_text.rstrip("\n")
    if str(app_mode or "").strip().lower() in ("chat", "agent-chat"):
        body = f'{{{{role "system"}}}}\n{clean_body}' if clean_body else '{{role "system"}}'
    else:
        body = clean_body

    fm_yaml = yaml.dump(
        frontmatter,
        Dumper=BlockDumper,
        allow_unicode=True,
        sort_keys=False,
        width=120,
    ).rstrip("\n")
    if body:
        return f"---\n{fm_yaml}\n---\n{body}\n"
    return f"---\n{fm_yaml}\n---\n"


def compile_dotprompt_into_model_config(
    prompt_path: str,
    model_config: Dict[str, Any],
    *,
    info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Compile a `.prompt` file back into Dify `model_config.pre_prompt` and sync `model_config.model`."""
    parsed_info = info if info is not None else parse_dotprompt_file(prompt_path)
    source = parsed_info["source"]
    dify_inputs: Dict[str, str] = parsed_info["dify_inputs"]
    env_vars: List[str] = parsed_info["env_vars"]
    input_schema = parsed_info.get("input_schema") or {}
    schema_props = input_schema.get("properties") if isinstance(input_schema.get("properties"), dict) else {}

    input_tokens: Dict[str, str] = {}
    for k in list(dify_inputs.keys()) + list(parsed_info["template_vars"]) + list(schema_props.keys()):
        if k in input_tokens:
            continue
        if dify_inputs.get(k) == "context":
            input_tokens[k] = "{{#context#}}"
        else:
            input_tokens[k] = f"{{{{{k}}}}}"

    env_tokens = {ev: f"{{{{#env.{ev}#}}}}" for ev in env_vars}
    rendered = _run_async(
        Dotprompt().render(
            source,
            DataArgument(input=input_tokens, context={"env": env_tokens}),
        )
    )
    messages = _rendered_messages_to_dicts(rendered.messages, dify_roles=True)
    combined_text = "\n\n".join(m["text"] for m in messages if m["text"] is not None)
    model_config["pre_prompt"] = combined_text

    existing_model = model_config.get("model") if isinstance(model_config.get("model"), dict) else {}
    model_config["model"] = dotprompt_model_to_dify(
        parsed_info.get("model"),
        existing_model,
        dify_provider=parsed_info.get("dify_provider"),
        dify_mode=parsed_info.get("dify_mode"),
        dp_config=parsed_info.get("config"),
    )
    return parsed_info


def agent_parameter(node_data: Dict[str, Any], key: str) -> Optional[Dict[str, Any]]:
    """Return ``agent_parameters.<key>`` of an Agent node (``{"type": ..., "value": ...}``), if present."""
    params = node_data.get("agent_parameters")
    if not isinstance(params, dict):
        return None
    param = params.get(key)
    return param if isinstance(param, dict) else None


def agent_prompt_ref(node_data: Dict[str, Any]) -> Optional[str]:
    """Return the ``prompts/<slug>.prompt`` path an Agent node's instruction links to, if any."""
    instr = agent_parameter(node_data, "instruction")
    value = instr.get("value") if instr else None
    if isinstance(value, str) and value.startswith("@file:"):
        return value[len("@file:"):].strip()
    return None


class AgentPromptLinkError(ValueError):
    """An Agent node's ``instruction`` / ``query`` ``@file:`` links are inconsistent."""


def agent_query_ref(node_data: Dict[str, Any]) -> Optional[str]:
    """Return the ``.prompt`` path an Agent node's ``query`` links to, if any."""
    query = agent_parameter(node_data, "query")
    value = query.get("value") if query else None
    if isinstance(value, str) and value.startswith("@file:"):
        return value[len("@file:"):].strip()
    return None


def _same_prompt_ref(a: str, b: str) -> bool:
    return posixpath.normpath(a.replace("\\", "/")) == posixpath.normpath(b.replace("\\", "/"))


def check_agent_prompt_links(node_data: Dict[str, Any], *, has_user_block: Optional[bool] = None) -> None:
    """Raise ``ValueError`` when an Agent node's ``instruction`` / ``query`` ``@file:`` links are inconsistent.

    * ``query`` may only link to the same file as ``instruction``;
    * ``query`` may not link to a file when ``instruction`` does not;
    * when ``has_user_block`` is given: a file with a ``{{role "user"}}`` block must be
      linked from ``query`` (if the node has one), and a file without it must not be.
    """
    instr_ref = agent_prompt_ref(node_data)
    query_ref = agent_query_ref(node_data)
    if query_ref is None:
        if has_user_block and agent_parameter(node_data, "query") is not None:
            raise AgentPromptLinkError(
                f"{instr_ref} has a {{{{role \"user\"}}}} block but agent_parameters.query is not linked to it; "
                f"set query.value to '@file:{instr_ref}' or remove the user block"
            )
        return
    if instr_ref is None:
        raise AgentPromptLinkError(
            f"agent_parameters.query links to {query_ref} but agent_parameters.instruction does not; "
            "link both to the same .prompt file"
        )
    if not _same_prompt_ref(instr_ref, query_ref):
        raise AgentPromptLinkError(
            f"agent_parameters.query links to {query_ref} but agent_parameters.instruction links to {instr_ref}; "
            "link both to the same .prompt file"
        )
    if has_user_block is False:
        raise AgentPromptLinkError(
            f"agent_parameters.query links to {query_ref} but it has no {{{{role \"user\"}}}} block"
        )


def agent_model_to_dify_model(model_value: Any) -> Dict[str, Any]:
    """Normalize an Agent node ``agent_parameters.model.value`` to the LLM-node ``data.model`` shape."""
    v = model_value if isinstance(model_value, dict) else {}
    out: Dict[str, Any] = {}
    if v.get("provider"):
        out["provider"] = str(v["provider"])
    if v.get("model"):
        out["name"] = str(v["model"])
    if v.get("mode"):
        out["mode"] = str(v["mode"])
    if isinstance(v.get("completion_params"), dict):
        out["completion_params"] = dict(v["completion_params"])
    return out


def dify_agent_node_to_dotprompt(
    node: Dict[str, Any],
    graph_nodes: Optional[List[Dict[str, Any]]] = None,
    conversation_variables: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """Serialize a Dify Agent node (``agent_parameters.instruction`` / ``query`` / ``model``) to `.prompt` format.

    The instruction becomes the ``{{role "system"}}`` block and a string query the
    ``{{role "user"}}`` block. Tools and other agent parameters stay in template.yml.
    """
    data = node.get("data") or {}
    instr = agent_parameter(data, "instruction") or {}
    query = agent_parameter(data, "query") or {}
    instr_text = str(instr.get("value") or "")
    query_text = query.get("value") if isinstance(query.get("value"), str) else None

    texts = [instr_text] + ([query_text] if query_text is not None else [])
    token_replacements, dify_inputs, input_schema = _alias_dify_refs(
        texts,
        graph_nodes=graph_nodes,
        conversation_variables=conversation_variables,
    )

    def _convert_text(raw_text: str) -> str:
        out = raw_text
        for token, replacement in token_replacements.items():
            out = out.replace(token, replacement)
        return out

    model_cfg = agent_model_to_dify_model((agent_parameter(data, "model") or {}).get("value"))
    frontmatter: Dict[str, Any] = {}
    dp_model = dify_model_to_dotprompt(model_cfg)
    if dp_model:
        frontmatter["model"] = dp_model
    comp_params = model_cfg.get("completion_params")
    if isinstance(comp_params, dict) and comp_params:
        frontmatter["config"] = dict(comp_params)
    if input_schema:
        frontmatter["input"] = {"schema": input_schema}
    frontmatter["dify.node_type"] = "agent"
    frontmatter["dify.mode"] = str(model_cfg.get("mode") or "chat")
    if model_cfg.get("provider"):
        frontmatter["dify.provider"] = str(model_cfg["provider"])
    if dify_inputs:
        frontmatter["dify.inputs"] = dify_inputs
    # Rendering strips the newlines around each message; keep the instruction's
    # trailing ones (YAML `|` blocks end with one) so build output stays byte-identical.
    trailing_newlines = len(instr_text) - len(instr_text.rstrip("\n"))
    if trailing_newlines and instr_text.strip("\n"):
        frontmatter["dify.instruction_trailing_newlines"] = trailing_newlines

    body = f'{{{{role "system"}}}}\n{_convert_text(instr_text).strip(chr(10))}'
    if query_text is not None:
        body += f'\n\n{{{{role "user"}}}}\n{_convert_text(query_text).strip(chr(10))}'

    fm_yaml = yaml.dump(
        frontmatter,
        Dumper=BlockDumper,
        allow_unicode=True,
        sort_keys=False,
        width=120,
    ).rstrip("\n")
    return f"---\n{fm_yaml}\n---\n{body}\n"


def render_dotprompt_with_dify_tokens(
    parsed_info: Dict[str, Any],
    *,
    bare_input_style: str = "dify",
) -> List[Dict[str, str]]:
    """Render a parsed `.prompt` with inputs replaced by their original token form.

    When ``bare_input_style == "dify"`` (default, for workflow LLM / Agent nodes),
    inputs not in ``dify.inputs`` become ``{{#var#}}`` tokens (preserving defaults).
    When ``bare_input_style == "handlebars"`` (for Roster Agents / `model_config`
    apps), inputs not in ``dify.inputs`` stay as ``{{var}}`` tokens so app
    variables round-trip faithfully.
    """
    dify_inputs: Dict[str, str] = parsed_info["dify_inputs"]
    input_tokens: Dict[str, str] = {}
    for alias, selector in dify_inputs.items():
        input_tokens[alias] = "{{#context#}}" if selector == "context" else f"{{{{#{selector}#}}}}"
    defaults = parsed_info.get("input_default") or {}
    for tv in parsed_info["template_vars"]:
        if tv in input_tokens:
            continue
        if bare_input_style == "handlebars":
            input_tokens[tv] = f"{{{{{tv}}}}}"
        elif tv not in defaults:
            input_tokens[tv] = f"{{{{#{tv}#}}}}"
    env_tokens = {ev: f"{{{{#env.{ev}#}}}}" for ev in parsed_info["env_vars"]}
    rendered = _run_async(
        Dotprompt().render(
            parsed_info["source"],
            DataArgument(input=input_tokens, context={"env": env_tokens}),
        )
    )
    return _rendered_messages_to_dicts(rendered.messages, dify_roles=True)


def split_agent_messages(
    messages: List[Dict[str, str]],
    *,
    has_role_tags: bool,
    source_name: Optional[str] = None,
) -> Tuple[str, Optional[str]]:
    """Split rendered `.prompt` messages into an Agent node ``(instruction, query)``.

    ``system`` blocks form the instruction and ``user`` blocks the query (``None``
    when absent). A body without role tags is the instruction alone.
    """
    if not has_role_tags:
        return "\n\n".join(m["text"] for m in messages if m.get("text") is not None), None
    unsupported = sorted({m["role"] for m in messages if m["role"] not in ("system", "user")})
    if unsupported:
        label = source_name or "Agent node prompt"
        raise ValueError(
            f"{label}: Agent node prompts support only {{{{role \"system\"}}}} (instruction) and "
            f"{{{{role \"user\"}}}} (query) blocks; found {', '.join(unsupported)}"
        )
    instruction = "\n\n".join(m["text"] for m in messages if m["role"] == "system")
    user_parts = [m["text"] for m in messages if m["role"] == "user"]
    return instruction, ("\n\n".join(user_parts) if user_parts else None)


def compile_dotprompt_into_agent_node(
    prompt_path: str,
    node_data: Dict[str, Any],
    *,
    info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Compile a `.prompt` file back into an Agent node's ``instruction`` / ``query`` and sync its model."""
    parsed_info = info if info is not None else parse_dotprompt_file(prompt_path)
    messages = render_dotprompt_with_dify_tokens(parsed_info)
    instruction, query = split_agent_messages(
        messages,
        has_role_tags=bool(parsed_info.get("has_role_tags")),
        source_name=parsed_info.get("source_path") or prompt_path,
    )
    check_agent_prompt_links(node_data, has_user_block=query is not None)
    trailing = parsed_info.get("dify_ext", {}).get("instruction_trailing_newlines")
    if isinstance(trailing, int) and not isinstance(trailing, bool) and trailing > 0:
        instruction += "\n" * trailing

    params = node_data.get("agent_parameters")
    if not isinstance(params, dict):
        params = {}
        node_data["agent_parameters"] = params

    instr_param = params.get("instruction") if isinstance(params.get("instruction"), dict) else {"type": "mixed"}
    instr_param["value"] = instruction
    params["instruction"] = instr_param

    if query is not None:
        query_param = params.get("query") if isinstance(params.get("query"), dict) else None
        if query_param is None:
            query_param = {"type": "mixed"}
            params["query"] = query_param
        query_param["value"] = query

    has_model_fields = any(
        parsed_info.get(k) for k in ("model", "dify_provider", "dify_mode", "config")
    )
    if has_model_fields:
        model_param = params.get("model") if isinstance(params.get("model"), dict) else {"type": "constant"}
        model_value = model_param.get("value") if isinstance(model_param.get("value"), dict) else {}
        merged = dotprompt_model_to_dify(
            parsed_info.get("model"),
            agent_model_to_dify_model(model_value),
            dify_provider=parsed_info.get("dify_provider"),
            dify_mode=parsed_info.get("dify_mode"),
            dp_config=parsed_info.get("config"),
        )
        for src, dst in (("provider", "provider"), ("name", "model"), ("mode", "mode"), ("completion_params", "completion_params")):
            if src in merged:
                model_value[dst] = merged[src]
        model_param["value"] = model_value
        params["model"] = model_param

    return parsed_info


def roster_agent_prompt_ref(agent_package: Any) -> Optional[str]:
    """Return the `@file:` path referenced by `agent_package.soul.prompt.system_prompt`, if any."""
    if not isinstance(agent_package, dict):
        return None
    soul = agent_package.get("soul")
    prompt = soul.get("prompt") if isinstance(soul, dict) else None
    sys_prompt = prompt.get("system_prompt") if isinstance(prompt, dict) else None
    if isinstance(sys_prompt, str) and sys_prompt.startswith("@file:"):
        return sys_prompt[len("@file:"):].strip()
    return None


def agent_v2_job_prompt_ref(node_data: Any) -> Optional[str]:
    """Return the `@file:` path referenced by `node_data.agent_job.workflow_prompt`, if any."""
    if not isinstance(node_data, dict):
        return None
    job = node_data.get("agent_job")
    wf_prompt = job.get("workflow_prompt") if isinstance(job, dict) else None
    if isinstance(wf_prompt, str) and wf_prompt.startswith("@file:"):
        return wf_prompt[len("@file:"):].strip()
    return None


def agent_v2_model_to_dify_model(soul_model: Any) -> Dict[str, Any]:
    """Normalize `AgentSoulModelConfig` (`plugin_id`, `model_provider`, `model`, `model_settings`) to `data.model`."""
    v = soul_model if isinstance(soul_model, dict) else {}
    out: Dict[str, Any] = {}
    if v.get("model_provider"):
        out["provider"] = str(v["model_provider"])
    if v.get("model"):
        out["name"] = str(v["model"])
    out["mode"] = "chat"
    if isinstance(v.get("model_settings"), dict):
        out["completion_params"] = dict(v["model_settings"])
    return out


def _sync_agent_v2_model(parsed_info: Dict[str, Any], agent_package: Dict[str, Any]) -> None:
    has_model_fields = any(parsed_info.get(k) for k in ("model", "dify_provider", "config"))
    if not has_model_fields:
        return
    soul = agent_package.get("soul")
    if not isinstance(soul, dict):
        soul = {}
        agent_package["soul"] = soul
    existing = soul.get("model") if isinstance(soul.get("model"), dict) else {}
    merged = dotprompt_model_to_dify(
        parsed_info.get("model"),
        agent_v2_model_to_dify_model(existing),
        dify_provider=parsed_info.get("dify_provider"),
        dify_mode=parsed_info.get("dify_mode"),
        dp_config=parsed_info.get("config"),
    )
    out_model = dict(existing)
    if merged.get("provider"):
        out_model["model_provider"] = merged["provider"]
    if merged.get("name"):
        out_model["model"] = merged["name"]
    if "completion_params" in merged:
        out_model["model_settings"] = dict(merged["completion_params"])
    dify_ext = parsed_info.get("dify_ext") or {}
    if dify_ext.get("plugin_id") and not out_model.get("plugin_id"):
        out_model["plugin_id"] = str(dify_ext["plugin_id"])
    soul["model"] = out_model


def _soul_app_variables_schema(soul: Dict[str, Any]) -> Tuple[Dict[str, str], Dict[str, Any]]:
    input_schema: Dict[str, str] = {}
    input_defaults: Dict[str, Any] = {}
    for var in soul.get("app_variables") or []:
        if not isinstance(var, dict) or not var.get("name"):
            continue
        vname = str(var["name"]).strip()
        vtype = str(var.get("type") or "string").strip().lower()
        ptype = _picoschema_from_value_type(vtype)
        key = vname if var.get("required") else f"{vname}?"
        input_schema[key] = ptype
        if var.get("default") not in (None, ""):
            input_defaults[vname] = var["default"]
    return input_schema, input_defaults


def dify_roster_agent_to_dotprompt(
    agent_package: Dict[str, Any],
    *,
    package_ref: str = "agent_1",
) -> str:
    """Serialize a Dify Roster Agent `agent_package` (`soul.prompt.system_prompt`) to `.prompt` format."""
    soul = agent_package.get("soul") if isinstance(agent_package.get("soul"), dict) else {}
    prompt_cfg = soul.get("prompt") if isinstance(soul.get("prompt"), dict) else {}
    sys_text = str(prompt_cfg.get("system_prompt") or "")

    token_replacements, dify_inputs, ref_input_schema = _alias_dify_refs([sys_text])
    converted_sys = sys_text
    for token, replacement in token_replacements.items():
        converted_sys = converted_sys.replace(token, replacement)

    soul_model = soul.get("model") if isinstance(soul.get("model"), dict) else {}
    model_cfg = agent_v2_model_to_dify_model(soul_model)
    input_schema, input_defaults = _soul_app_variables_schema(soul)
    for k, v in ref_input_schema.items():
        input_schema.setdefault(k, v)
    template_vars, _, _ = extract_template_vars_and_env(converted_sys)
    for tvar in template_vars:
        if tvar not in input_schema and f"{tvar}?" not in input_schema:
            input_schema[tvar] = "string"

    frontmatter: Dict[str, Any] = {}
    dp_model = dify_model_to_dotprompt(model_cfg)
    if dp_model:
        frontmatter["model"] = dp_model
    comp_params = model_cfg.get("completion_params")
    if isinstance(comp_params, dict) and comp_params:
        frontmatter["config"] = dict(comp_params)
    if input_schema or input_defaults:
        input_fm: Dict[str, Any] = {}
        if input_schema:
            input_fm["schema"] = input_schema
        if input_defaults:
            input_fm["default"] = input_defaults
        frontmatter["input"] = input_fm

    frontmatter["dify.node_type"] = "roster_agent"
    frontmatter["dify.package_ref"] = package_ref
    frontmatter["dify.mode"] = "chat"
    if model_cfg.get("provider"):
        frontmatter["dify.provider"] = str(model_cfg["provider"])
    if soul_model.get("plugin_id"):
        frontmatter["dify.plugin_id"] = str(soul_model["plugin_id"])
    if dify_inputs:
        frontmatter["dify.inputs"] = dify_inputs

    trailing_newlines = len(sys_text) - len(sys_text.rstrip("\n"))
    if trailing_newlines and sys_text.strip("\n"):
        frontmatter["dify.instruction_trailing_newlines"] = trailing_newlines

    clean_body = converted_sys.strip("\n")
    body = f'{{{{role "system"}}}}\n{clean_body}' if clean_body else '{{role "system"}}'

    fm_yaml = yaml.dump(
        frontmatter,
        Dumper=BlockDumper,
        allow_unicode=True,
        sort_keys=False,
        width=120,
    ).rstrip("\n")
    return f"---\n{fm_yaml}\n---\n{body}\n"


def dify_agent_v2_node_to_dotprompt(
    node: Dict[str, Any],
    agent_package: Optional[Dict[str, Any]],
    *,
    package_ref: Optional[str] = None,
    graph_nodes: Optional[List[Dict[str, Any]]] = None,
    conversation_variables: Optional[List[Dict[str, Any]]] = None,
    include_system: bool = True,
) -> str:
    """Serialize a Dify Agent V2 node (`soul.prompt.system_prompt` + `agent_job.workflow_prompt`) to `.prompt`."""
    data = node.get("data") or {}
    job = data.get("agent_job") if isinstance(data.get("agent_job"), dict) else {}
    wf_prompt = job.get("workflow_prompt") if isinstance(job.get("workflow_prompt"), str) else None

    pkg = agent_package if isinstance(agent_package, dict) else {}
    soul = pkg.get("soul") if isinstance(pkg.get("soul"), dict) else {}
    prompt_cfg = soul.get("prompt") if isinstance(soul.get("prompt"), dict) else {}
    sys_text = str(prompt_cfg.get("system_prompt") or "") if include_system else ""

    texts: List[str] = []
    if include_system:
        texts.append(sys_text)
    if wf_prompt is not None:
        texts.append(wf_prompt)

    token_replacements, dify_inputs, input_schema = _alias_dify_refs(
        texts,
        graph_nodes=graph_nodes,
        conversation_variables=conversation_variables,
    )

    def _convert_text(raw_text: str) -> str:
        out = raw_text
        for token, replacement in token_replacements.items():
            out = out.replace(token, replacement)
        return out

    soul_model = soul.get("model") if isinstance(soul.get("model"), dict) else {}
    model_cfg = agent_v2_model_to_dify_model(soul_model)
    frontmatter: Dict[str, Any] = {}
    dp_model = dify_model_to_dotprompt(model_cfg)
    if dp_model:
        frontmatter["model"] = dp_model
    comp_params = model_cfg.get("completion_params")
    if isinstance(comp_params, dict) and comp_params:
        frontmatter["config"] = dict(comp_params)
    if input_schema:
        frontmatter["input"] = {"schema": input_schema}
    frontmatter["dify.node_type"] = "agent_v2"
    if package_ref:
        frontmatter["dify.package_ref"] = package_ref
    frontmatter["dify.mode"] = "chat"
    if model_cfg.get("provider"):
        frontmatter["dify.provider"] = str(model_cfg["provider"])
    if soul_model.get("plugin_id"):
        frontmatter["dify.plugin_id"] = str(soul_model["plugin_id"])
    if dify_inputs:
        frontmatter["dify.inputs"] = dify_inputs

    if include_system:
        sys_trailing = len(sys_text) - len(sys_text.rstrip("\n"))
        if sys_trailing and sys_text.strip("\n"):
            frontmatter["dify.instruction_trailing_newlines"] = sys_trailing
    if wf_prompt is not None:
        wf_trailing = len(wf_prompt) - len(wf_prompt.rstrip("\n"))
        if wf_trailing and wf_prompt.strip("\n"):
            frontmatter["dify.workflow_prompt_trailing_newlines"] = wf_trailing

    parts: List[str] = []
    if include_system:
        clean_sys = _convert_text(sys_text).strip("\n")
        parts.append(f'{{{{role "system"}}}}\n{clean_sys}' if clean_sys else '{{role "system"}}')
    if wf_prompt is not None:
        clean_wf = _convert_text(wf_prompt).strip("\n")
        parts.append(f'{{{{role "user"}}}}\n{clean_wf}' if clean_wf else '{{role "user"}}')
    body = "\n\n".join(parts)

    fm_yaml = yaml.dump(
        frontmatter,
        Dumper=BlockDumper,
        allow_unicode=True,
        sort_keys=False,
        width=120,
    ).rstrip("\n")
    return f"---\n{fm_yaml}\n---\n{body}\n" if body else f"---\n{fm_yaml}\n---\n"


def check_agent_v2_prompt_links(
    node_data: Dict[str, Any],
    agent_package: Optional[Dict[str, Any]],
    *,
    has_system_block: Optional[bool] = None,
    has_user_block: Optional[bool] = None,
) -> None:
    """Validate `@file:` prompt links between an Agent V2 node (`agent_job.workflow_prompt`) and its `agent_package`."""
    sys_ref = roster_agent_prompt_ref(agent_package) if isinstance(agent_package, dict) else None
    job_ref = agent_v2_job_prompt_ref(node_data)

    if job_ref is not None and sys_ref is not None and not _same_prompt_ref(sys_ref, job_ref):
        # Different files are valid ONLY when a package_ref is shared or split intentionally:
        # validate each independently unless caller expected shared file.
        return

    if sys_ref is not None and job_ref is None:
        job = node_data.get("agent_job") if isinstance(node_data.get("agent_job"), dict) else None
        if has_user_block and job is not None and isinstance(job.get("workflow_prompt"), str):
            raise AgentPromptLinkError(
                f"{sys_ref} has a {{{{role \"user\"}}}} block but agent_job.workflow_prompt is not linked to it; "
                f"set agent_job.workflow_prompt to '@file:{sys_ref}' or move the user block to its own file"
            )
    if job_ref is not None and sys_ref is None:
        if has_user_block is False and has_system_block is True:
            raise AgentPromptLinkError(
                f"agent_job.workflow_prompt links to {job_ref} which only has a {{{{role \"system\"}}}} block"
            )


def compile_dotprompt_into_roster_agent(
    prompt_path: str,
    agent_package: Dict[str, Any],
    *,
    info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Compile a `.prompt` file back into `agent_package.soul.prompt.system_prompt` and sync `soul.model`."""
    parsed_info = info if info is not None else parse_dotprompt_file(prompt_path)
    messages = render_dotprompt_with_dify_tokens(parsed_info, bare_input_style="handlebars")
    instruction, _query = split_agent_messages(
        messages,
        has_role_tags=bool(parsed_info.get("has_role_tags")),
        source_name=parsed_info.get("source_path") or prompt_path,
    )
    trailing = parsed_info.get("dify_ext", {}).get("instruction_trailing_newlines")
    if instruction and isinstance(trailing, int) and not isinstance(trailing, bool) and trailing > 0:
        instruction += "\n" * trailing

    soul = agent_package.get("soul")
    if not isinstance(soul, dict):
        soul = {}
        agent_package["soul"] = soul
    prompt_cfg = soul.get("prompt") if isinstance(soul.get("prompt"), dict) else {}
    prompt_cfg["system_prompt"] = instruction
    soul["prompt"] = prompt_cfg

    _sync_agent_v2_model(parsed_info, agent_package)
    return parsed_info


def compile_dotprompt_into_agent_v2_node(
    prompt_path: str,
    node_data: Dict[str, Any],
    agent_package: Optional[Dict[str, Any]],
    *,
    info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Compile a `.prompt` file into an Agent V2 node (`agent_job.workflow_prompt`) and/or `agent_package`."""
    parsed_info = info if info is not None else parse_dotprompt_file(prompt_path)
    messages = render_dotprompt_with_dify_tokens(parsed_info)
    has_roles = bool(parsed_info.get("has_role_tags"))
    template_text = parsed_info["parsed"].template if parsed_info.get("parsed") else ""
    declared_system = bool(re.search(r'\{\{\s*role\s+["\']system["\']\s*\}\}', template_text)) if has_roles else True
    declared_user = bool(re.search(r'\{\{\s*role\s+["\']user["\']\s*\}\}', template_text)) if has_roles else False
    has_system = (any(m.get("role") == "system" for m in messages) or declared_system) if has_roles else True
    has_user = (any(m.get("role") == "user" for m in messages) or declared_user) if has_roles else False
    instruction, wf_prompt = split_agent_messages(
        messages,
        has_role_tags=has_roles,
        source_name=parsed_info.get("source_path") or prompt_path,
    )
    check_agent_v2_prompt_links(
        node_data,
        agent_package,
        has_system_block=has_system,
        has_user_block=has_user,
    )

    dify_ext = parsed_info.get("dify_ext") or {}
    sys_ref = roster_agent_prompt_ref(agent_package) if isinstance(agent_package, dict) else None
    job_ref = agent_v2_job_prompt_ref(node_data)

    if isinstance(agent_package, dict) and sys_ref is not None:
        trailing = dify_ext.get("instruction_trailing_newlines")
        sys_val = (
            instruction + ("\n" * trailing if isinstance(trailing, int) and not isinstance(trailing, bool) and trailing > 0 else "")
            if instruction
            else ""
        )
        soul = agent_package.setdefault("soul", {})
        if not isinstance(soul, dict):
            soul = {}
            agent_package["soul"] = soul
        prompt_cfg = soul.get("prompt") if isinstance(soul.get("prompt"), dict) else {}
        prompt_cfg["system_prompt"] = sys_val
        soul["prompt"] = prompt_cfg
        _sync_agent_v2_model(parsed_info, agent_package)

    if job_ref is not None:
        job = node_data.get("agent_job")
        if not isinstance(job, dict):
            job = {}
            node_data["agent_job"] = job
        if wf_prompt is None:
            wf_prompt = instruction if not has_roles else ""
        wf_trailing = dify_ext.get("workflow_prompt_trailing_newlines")
        wf_val = (
            wf_prompt
            + (
                "\n" * wf_trailing
                if isinstance(wf_trailing, int) and not isinstance(wf_trailing, bool) and wf_trailing > 0
                else ""
            )
            if wf_prompt
            else ""
        )
        job["workflow_prompt"] = wf_val

    return parsed_info


__all__ = [
    "DIFY_TEMPLATE_REF",
    "agent_model_to_dify_model",
    "agent_parameter",
    "agent_prompt_ref",
    "agent_query_ref",
    "agent_v2_job_prompt_ref",
    "agent_v2_model_to_dify_model",
    "AgentPromptLinkError",
    "check_agent_prompt_links",
    "check_agent_v2_prompt_links",
    "compile_dotprompt_into_agent_node",
    "compile_dotprompt_into_agent_v2_node",
    "compile_dotprompt_into_roster_agent",
    "dify_agent_node_to_dotprompt",
    "dify_agent_v2_node_to_dotprompt",
    "dify_roster_agent_to_dotprompt",
    "roster_agent_prompt_ref",
    "render_dotprompt_with_dify_tokens",
    "split_agent_messages",
    "DotpromptError",
    "ENV_CONTEXT_REF",
    "FrontmatterError",
    "compile_dotprompt_into_dify_node",
    "compile_dotprompt_into_model_config",
    "dify_llm_node_to_dotprompt",
    "dify_model_config_to_dotprompt",
    "dify_model_to_dotprompt",
    "dotprompt_model_to_dify",
    "dotprompt_model_to_pydantic",
    "extract_template_vars_and_env",
    "normalize_dotprompt_config",
    "parse_dotprompt_file",
    "parse_dotprompt_source",
    "render_dotprompt_messages",
]
