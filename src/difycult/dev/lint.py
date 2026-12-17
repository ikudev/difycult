"""Static checks for a difycult workflow's template.yml."""
import ast
import copy
import os
import re
from typing import Dict, List, Optional, Tuple

import yaml

from difycult.core.config import (
    GRAPH_APP_MODES,
    MODEL_CONFIG_APP_MODES,
    extract_user_input_form_vars,
    is_model_config_dsl,
    normalize_app_mode,
    require_workflow_dir,
)
from difycult.llm.dotprompt import (
    DotpromptError,
    FrontmatterError,
    _run_async,
    AgentPromptLinkError,
    agent_parameter,
    agent_prompt_ref,
    check_agent_prompt_links,
    compile_dotprompt_into_agent_node,
    compile_dotprompt_into_dify_node,
    compile_dotprompt_into_model_config,
    extract_template_vars_and_env,
    parse_dotprompt_file,
)

SPECIAL_SELECTOR_ROOTS = {"sys", "env", "conversation", "rag"}
TEMPLATE_REF = re.compile(r"\{\{#([A-Za-z0-9_\-]+)\.([A-Za-z0-9_.\-]+)#\}\}")
# Code node output variable names that indicate prompt generation inside a Code node.
CODE_PROMPT_OUTPUT_RE = re.compile(
    r"^(?:(?:system|user|assistant|model|llm|chat|full|final|built|formatted|rendered|assembled|generated)_)?prompts?(?:_(?:text|template|str|string|body|msg|message|messages))?$",
    re.IGNORECASE,
)
ENTRY_TYPES = {"start", "iteration-start", "loop-start", "trigger-webhook", "trigger-schedule", "trigger-plugin"}
# Node types whose output variables are fixed by Dify (others, e.g. llm/tool, vary by version or config).
FIXED_OUTPUTS = {
    "http-request": {"body", "status_code", "headers", "files"},
    "template-transform": {"output"},
}


def _walk(obj, path=""):
    """Yield (path, key, value) for every dict entry in a nested structure."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield path, k, v
            yield from _walk(v, f"{path}.{k}" if path else str(k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk(v, f"{path}[{i}]")


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def _declared_vars(node):
    """Variables a node is known to expose, or None when we cannot tell statically."""
    data = node.get("data", {})
    t = data.get("type")
    if t == "code":
        return set((data.get("outputs") or {}).keys())
    if t == "start":
        return {v.get("variable") for v in data.get("variables", []) if v.get("variable")}
    return FIXED_OUTPUTS.get(t)


def _main_return_keys(code_str):
    """Return a list of key-sets, one per `return {<all string keys>}` inside main()."""
    tree = ast.parse(code_str)
    fn = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main"), None)
    if fn is None:
        return None, []
    sets = []
    for n in ast.walk(fn):
        if isinstance(n, ast.Return) and isinstance(n.value, ast.Dict):
            keys = n.value.keys
            if keys and all(isinstance(k, ast.Constant) and isinstance(k.value, str) for k in keys):
                sets.append((n.lineno, {k.value for k in keys}))
    return fn, sets


def _check_code_prompt_generation(
    nid: str,
    label_fn,
    by_id: Dict[str, dict],
    resolved_messages: List[Tuple[str, str]],
    errors: List[str],
    *,
    dify_inputs: Optional[Dict[str, str]] = None,
) -> None:
    """Enforce Prompt Ownership: Code nodes must not generate prompts or pass prompt strings to LLM nodes."""

    def _is_code_node(ref_nid: str) -> bool:
        return ((by_id.get(ref_nid) or {}).get("data") or {}).get("type") == "code"

    flagged_vars: set[tuple[str, str]] = set()
    all_refs: list[tuple[str, str]] = []
    for _, text in resolved_messages:
        all_refs.extend(TEMPLATE_REF.findall(text))
    for selector in (dify_inputs or {}).values():
        if isinstance(selector, str) and "." in selector:
            rn, rv = selector.split(".", 1)
            all_refs.append((rn, rv))

    for ref_node, ref_var in all_refs:
        top = ref_var.split(".")[0]
        if _is_code_node(ref_node) and CODE_PROMPT_OUTPUT_RE.match(top):
            key = (ref_node, top)
            if key not in flagged_vars:
                flagged_vars.add(key)
                errors.append(
                    f"{label_fn(nid)} references Code node {label_fn(ref_node)} prompt output '{top}'; "
                    "generating prompts in Code nodes is forbidden — write all prompts in prompts/<slug>.prompt "
                    "and pass only data parameters from Code nodes"
                )

    flagged_system = False
    for role, text in resolved_messages:
        if role != "system":
            continue
        code_refs = [(rn, rv) for rn, rv in TEMPLATE_REF.findall(text) if _is_code_node(rn)]
        if code_refs and TEMPLATE_REF.sub("", text).strip() == "":
            flagged_system = True
            errors.append(
                f"{label_fn(nid)} system message is wholly generated by Code node {label_fn(code_refs[0][0])}; "
                "generating prompts in Code nodes is forbidden — write system instructions in prompts/<slug>.prompt "
                "accepting only data parameters"
            )
            break

    if not flagged_system and resolved_messages:
        all_code_refs = [
            (rn, rv)
            for _, text in resolved_messages
            for rn, rv in TEMPLATE_REF.findall(text)
            if _is_code_node(rn)
        ]
        static_text = "".join(TEMPLATE_REF.sub("", text) for _, text in resolved_messages).strip()
        if all_code_refs and static_text == "":
            errors.append(
                f"{label_fn(nid)} has no static prompt instructions and passes through Code node "
                f"{label_fn(all_code_refs[0][0])}; write prompt instructions in prompts/<slug>.prompt "
                "accepting only data parameters"
            )


def _lint_model_config_dsl(
    workflow_dir: str,
    dsl: dict,
    app_mode: str,
    errors: List[str],
    warnings: List[str],
) -> None:
    """Validate Chatbot (`chat`), Agent (`agent-chat`), and Completion (`completion`) `model_config` DSLs."""
    mc = dsl.get("model_config")
    if not isinstance(mc, dict):
        errors.append(f"App mode '{app_mode}' requires a top-level 'model_config' mapping")
        return
    if isinstance(dsl.get("workflow"), dict):
        errors.append(f"App mode '{app_mode}' uses 'model_config' and must not define a top-level 'workflow' section")

    raw_form = mc.get("user_input_form")
    declared_vars: set[str] = set()
    if raw_form is not None and not isinstance(raw_form, list):
        errors.append("model_config.user_input_form must be a list")
    elif isinstance(raw_form, list):
        for idx, entry in enumerate(raw_form):
            if not isinstance(entry, dict) or len(entry) != 1:
                errors.append(f"model_config.user_input_form[{idx}] must be a single-key widget mapping")
                continue
            wtype, meta = next(iter(entry.items()))
            if not isinstance(meta, dict) or not str(meta.get("variable") or "").strip():
                errors.append(f"model_config.user_input_form[{idx}] ({wtype}) requires a non-empty 'variable'")
                continue
            vname = str(meta["variable"]).strip()
            if vname in declared_vars:
                errors.append(f"duplicate variable '{vname}' in model_config.user_input_form")
            declared_vars.add(vname)
            if str(wtype).strip().lower() == "select" and not (meta.get("options") or []):
                warnings.append(f"model_config.user_input_form '{vname}' (select) has empty options")
    # Ensure normalized vars count matches
    _ = extract_user_input_form_vars(mc)

    agent_mode = mc.get("agent_mode")
    if app_mode == "agent-chat":
        if not isinstance(agent_mode, dict) or not agent_mode.get("enabled"):
            errors.append("Agent app (mode: agent-chat) requires model_config.agent_mode.enabled: true")
        elif agent_mode.get("strategy") and agent_mode.get("strategy") not in ("function_call", "react"):
            errors.append(
                f"Invalid model_config.agent_mode.strategy '{agent_mode.get('strategy')}'; "
                "expected 'function_call' or 'react'"
            )
        tools = (agent_mode or {}).get("tools") if isinstance(agent_mode, dict) else []
        if tools is not None and not isinstance(tools, list):
            errors.append("model_config.agent_mode.tools must be a list")
        elif isinstance(tools, list):
            for idx, tool in enumerate(tools):
                if not isinstance(tool, dict):
                    errors.append(f"model_config.agent_mode.tools[{idx}] must be a mapping")
                    continue
                if not str(tool.get("tool_name") or "").strip() or not (
                    str(tool.get("provider_id") or "").strip() or str(tool.get("provider_name") or "").strip()
                ):
                    errors.append(
                        f"model_config.agent_mode.tools[{idx}] must specify 'tool_name' and 'provider_id'/'provider_name'"
                    )
    elif isinstance(agent_mode, dict) and agent_mode.get("enabled"):
        errors.append(f"model_config.agent_mode.enabled is only valid for mode 'agent-chat' (got '{app_mode}')")

    prompt_type = str(mc.get("prompt_type") or "simple").strip().lower()
    pre = mc.get("pre_prompt")

    def _check_model_fields(model_cfg: object, where: str) -> None:
        if not isinstance(model_cfg, dict) or not str(model_cfg.get("provider") or "").strip() or not str(model_cfg.get("name") or "").strip():
            errors.append(f"{where} must define non-empty 'provider' and 'name'")

    if isinstance(pre, str) and pre.startswith("@file:"):
        rel = pre[len("@file:"):].strip()
        prompt_path = os.path.join(workflow_dir, rel.replace("/", os.sep))
        if not os.path.isfile(prompt_path):
            errors.append(f"model_config.pre_prompt @file target missing: {prompt_path}")
            return
        try:
            dp_info = parse_dotprompt_file(prompt_path)
        except (DotpromptError, FrontmatterError, ValueError, yaml.YAMLError) as exc:
            errors.append(f"model_config.pre_prompt ({rel}): invalid Dotprompt: {exc}")
            return

        raw_dify_tokens = dp_info.get("raw_dify_tokens") or []
        for bad_tok in raw_dify_tokens:
            errors.append(
                f"model_config.pre_prompt ({rel}): raw Dify token '{bad_tok}' in Dotprompt body; "
                "use {{var}} + user_input_form (or {{context}} with dify.inputs.context: context)"
            )
        if raw_dify_tokens:
            return

        compiled_mc = copy.deepcopy(mc)
        try:
            compile_dotprompt_into_model_config(prompt_path, compiled_mc, info=dp_info)
        except (DotpromptError, FrontmatterError, ValueError, yaml.YAMLError) as exc:
            errors.append(f"model_config.pre_prompt ({rel}): invalid Dotprompt: {exc}")
            return

        dify_inputs = dp_info.get("dify_inputs") or {}
        input_default = dp_info.get("input_default") or {}
        for tvar in dp_info.get("template_vars") or []:
            if tvar not in declared_vars and tvar not in input_default and tvar not in dify_inputs:
                errors.append(
                    f"model_config.pre_prompt ({rel}): variable '{{{{{tvar}}}}}' is not declared in "
                    "model_config.user_input_form (or input.default / dify.inputs)"
                )

        if prompt_type == "simple":
            parsed = dp_info.get("parsed")
            if parsed is not None:
                from dotpromptz import DataArgument, Dotprompt
                from difycult.llm.dotprompt import _rendered_messages_to_dicts

                dummy_in = {tv: tv for tv in (dp_info.get("template_vars") or [])}
                rendered = _run_async(Dotprompt().render(dp_info["source"], DataArgument(input=dummy_in)))
                msgs = _rendered_messages_to_dicts(rendered.messages, dify_roles=True)
                roles = {m["role"] for m in msgs if m.get("role")}
                if len(roles) > 1:
                    warnings.append(
                        f"model_config.pre_prompt ({rel}) defines multiple roles {sorted(roles)} with prompt_type='simple'; "
                        "compiled pre_prompt will join message text"
                    )

        _check_model_fields(compiled_mc.get("model"), f"model_config.model (or {rel})")
    else:
        _check_model_fields(mc.get("model"), "model_config.model")
        pre_str = pre if isinstance(pre, str) else ""
        if pre_str.strip():
            warnings.append(
                "model_config.pre_prompt is inline instead of @file: (run 'difycult eval extract' or move it to prompts/)"
            )
            cleaned_pre = pre_str.replace("{{#context#}}", "")
            tvars, _, raw_toks = extract_template_vars_and_env(cleaned_pre)
            for bad_tok in raw_toks:
                errors.append(f"model_config.pre_prompt contains unsupported graph selector '{bad_tok}'")
            for tvar in tvars:
                if tvar not in declared_vars:
                    errors.append(
                        f"model_config.pre_prompt references '{{{{{tvar}}}}}' which is not in model_config.user_input_form"
                    )
        elif app_mode == "completion" and prompt_type == "simple":
            warnings.append("Completion app (mode: completion) has empty model_config.pre_prompt")


def lint_workflow_dir(workflow_dir: str, strict: bool = False) -> Tuple[List[str], List[str]]:
    """Run static lint checks on a workflow directory and return (errors, warnings)."""
    errors: List[str] = []
    warnings: List[str] = []

    template_path = os.path.join(workflow_dir, "template.yml")
    if not os.path.isfile(template_path):
        legacy_path = os.path.join(workflow_dir, "workflow.t.yml")
        if os.path.isfile(legacy_path):
            template_path = legacy_path
        else:
            return [f"template.yml not found in {workflow_dir}"], []

    with open(template_path, encoding="utf-8") as f:
        dsl = yaml.safe_load(f) or {}

    raw_mode = (dsl.get("app") or {}).get("mode")
    try:
        app_mode = normalize_app_mode(str(raw_mode) if raw_mode is not None else "workflow")
    except ValueError as exc:
        return [str(exc)], []

    if app_mode in MODEL_CONFIG_APP_MODES or is_model_config_dsl(dsl):
        _lint_model_config_dsl(workflow_dir, dsl, app_mode, errors, warnings)
        if strict:
            errors, warnings = errors + warnings, []
        return errors, warnings

    wf = dsl.get("workflow")
    if not isinstance(wf, dict):
        return [f"App mode '{app_mode}' requires a top-level 'workflow' section"], []
    is_chatflow = app_mode == "advanced-chat"
    graph = wf.get("graph", {})
    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])

    by_id = {}
    for n in nodes:
        nid = str(n.get("id", ""))
        if nid in by_id:
            errors.append(f"duplicate node id {nid}")
        by_id[nid] = n

    def label(nid):
        n = by_id.get(nid, {})
        return f"[{nid}] '{n.get('data', {}).get('title', '?')}'"

    incoming = {nid: 0 for nid in by_id}
    for e in edges:
        s, t = str(e.get("source", "")), str(e.get("target", ""))
        for end, nid in (("source", s), ("target", t)):
            if nid not in by_id:
                errors.append(f"edge {e.get('id')} {end} -> missing node {nid}")
        if t in incoming:
            incoming[t] += 1

    def check_ref(owner_id, ref_node, ref_var, where):
        if ref_node in SPECIAL_SELECTOR_ROOTS:
            if ref_node == "env":
                names = {ev.get("name") for ev in wf.get("environment_variables", [])}
                if ref_var not in names:
                    errors.append(f"{label(owner_id)} {where}: env.{ref_var} is not in environment_variables")
            elif ref_node == "conversation":
                if not is_chatflow:
                    errors.append(
                        f"{label(owner_id)} {where}: conversation.{ref_var} is only valid in Chatflow (mode: advanced-chat)"
                    )
                    return
                conv_names = {
                    str(cv.get("name"))
                    for cv in (wf.get("conversation_variables") or [])
                    if isinstance(cv, dict) and cv.get("name")
                }
                top = ref_var.split(".")[0]
                if top not in conv_names:
                    errors.append(
                        f"{label(owner_id)} {where}: conversation.{ref_var} is not in conversation_variables"
                    )
            return
        if ref_node not in by_id:
            errors.append(f"{label(owner_id)} {where}: references missing node {ref_node} (.{ref_var})")
            return
        declared = _declared_vars(by_id[ref_node])
        top = ref_var.split(".")[0]
        if declared is not None and top not in declared:
            errors.append(
                f"{label(owner_id)} {where}: {label(ref_node)} does not declare '{top}' (declares {sorted(declared)})"
            )

    def check_dotprompt(nid, data, rel, compile_fn, *, allow_context):
        """Validate a node's linked `.prompt` file; return ``(dp_info, compiled_data)`` or ``None`` on error."""
        prompt_path = os.path.join(workflow_dir, rel.replace("/", os.sep))
        if not os.path.isfile(prompt_path):
            errors.append(f"{label(nid)} @file prompt target missing: {prompt_path}")
            return None
        try:
            dp_info = parse_dotprompt_file(prompt_path)
        except (DotpromptError, FrontmatterError, ValueError, yaml.YAMLError) as exc:
            errors.append(f"{label(nid)} {rel}: invalid Dotprompt: {exc}")
            return None

        raw_dify_tokens = dp_info.get("raw_dify_tokens") or []
        for bad_tok in raw_dify_tokens:
            errors.append(
                f"{label(nid)} {rel}: raw Dify token '{bad_tok}' in Dotprompt body; "
                "use {{var}} + dify.inputs (or {{@env.NAME}}) instead"
            )
        if raw_dify_tokens:
            return None

        compiled_data = copy.deepcopy(data)
        try:
            compile_fn(prompt_path, compiled_data, info=dp_info)
        except AgentPromptLinkError as exc:
            errors.append(f"{label(nid)} {exc}")
            return None
        except (DotpromptError, FrontmatterError, ValueError, yaml.YAMLError) as exc:
            errors.append(f"{label(nid)} {rel}: invalid Dotprompt: {exc}")
            return None

        dify_inputs = dp_info.get("dify_inputs") or {}
        input_default = dp_info.get("input_default") or {}
        for alias, selector in dify_inputs.items():
            if selector == "context":
                if not allow_context:
                    errors.append(
                        f"{label(nid)} {rel}: dify.inputs.{alias}='context' is only valid for LLM nodes"
                    )
                elif not (isinstance(data.get("context"), dict) and data["context"].get("enabled")):
                    warnings.append(
                        f"{label(nid)} {rel}: dify.inputs.{alias}='context' but node context is disabled"
                    )
                continue
            if "." not in selector:
                expected = "'<node_id>.<var>' or 'context'" if allow_context else "'<node_id>.<var>'"
                errors.append(f"{label(nid)} {rel}: dify.inputs.{alias}='{selector}' must be {expected}")
                continue
            ref_node, ref_var = selector.split(".", 1)
            check_ref(nid, ref_node, ref_var, f"dify.inputs.{alias} in {rel}")

        for ev_name in dp_info.get("env_vars") or []:
            check_ref(nid, "env", ev_name, f"{{{{@env.{ev_name}}}}} in {rel}")

        for tvar in dp_info.get("template_vars") or []:
            if tvar not in dify_inputs and tvar not in input_default:
                errors.append(
                    f"{label(nid)} {rel}: unmapped template variable '{{{{{tvar}}}}}' "
                    "(add to dify.inputs or input.default)"
                )
        return dp_info, compiled_data

    for nid, n in by_id.items():
        data = n.get("data", {})
        for path, k, v in _walk(data):
            if k in ("value_selector", "variable_selector") and isinstance(v, list) and len(v) >= 2:
                check_ref(nid, str(v[0]), str(v[1]), f"{path}.{k}" if path else k)
        for s in _strings({k: v for k, v in data.items() if k != "code"}):
            for ref_node, ref_var in TEMPLATE_REF.findall(s):
                check_ref(nid, ref_node, ref_var, "{{#...#}} reference")

        t = data.get("type")
        if t not in ENTRY_TYPES and incoming.get(nid, 0) == 0 and not data.get("isInIteration") and not data.get("isInLoop"):
            warnings.append(f"{label(nid)} ({t}) has no incoming edge")

        if t == "assigner":
            for i, item in enumerate(data.get("items") or []):
                if not isinstance(item, dict):
                    continue
                if item.get("input_type") == "variable":
                    val = item.get("value")
                    if isinstance(val, list) and len(val) >= 2:
                        check_ref(nid, str(val[0]), str(val[1]), f"items[{i}].value")
            continue

        if t == "answer":
            if app_mode == "workflow":
                errors.append(
                    f"{label(nid)} uses Chatflow-only 'answer' node in workflow mode; set app.mode to 'advanced-chat' or use 'end'"
                )
            elif not str(data.get("answer") or "").strip():
                warnings.append(f"{label(nid)} (answer) has empty answer text")
            continue

        if t == "end" and is_chatflow:
            errors.append(
                f"{label(nid)} uses 'end' node in Chatflow (mode: advanced-chat); use 'answer' node(s) instead"
            )
            continue

        if t == "agent":
            rel = agent_prompt_ref(data)
            try:
                check_agent_prompt_links(data)
            except AgentPromptLinkError as exc:
                errors.append(f"{label(nid)} {exc}")
                continue
            if rel:
                checked = check_dotprompt(nid, data, rel, compile_dotprompt_into_agent_node, allow_context=False)
                if checked is None:
                    continue
                dp_info, compiled_data = checked
                resolved_msgs = [
                    (role, str((agent_parameter(compiled_data, key) or {}).get("value") or ""))
                    for role, key in (("system", "instruction"), ("user", "query"))
                    if isinstance((agent_parameter(compiled_data, key) or {}).get("value"), str)
                ]
                _check_code_prompt_generation(
                    nid,
                    label,
                    by_id,
                    resolved_msgs,
                    errors,
                    dify_inputs=dp_info.get("dify_inputs") or {},
                )
                continue
            query = agent_parameter(data, "query") or {}
            instr = agent_parameter(data, "instruction") or {}
            instr_text = instr.get("value")
            if isinstance(instr_text, str) and instr_text.strip():
                warnings.append(
                    f"{label(nid)} has an inline Agent instruction instead of @file: (run 'difycult eval extract' or move it to prompts/)"
                )
                resolved_msgs = [("system", instr_text)]
                if isinstance(query.get("value"), str):
                    resolved_msgs.append(("user", query["value"]))
                _check_code_prompt_generation(nid, label, by_id, resolved_msgs, errors)
            continue

        if t == "llm":
            pt = data.get("prompt_template")
            if isinstance(pt, str) and pt.startswith("@file:"):
                rel = pt[len("@file:"):].strip()
                checked = check_dotprompt(nid, data, rel, compile_dotprompt_into_dify_node, allow_context=True)
                if checked is None:
                    continue
                dp_info, compiled_data = checked
                dify_inputs = dp_info.get("dify_inputs") or {}

                compiled_pt = compiled_data.get("prompt_template")
                compiled_msgs = (
                    compiled_pt
                    if isinstance(compiled_pt, list)
                    else ([compiled_pt] if isinstance(compiled_pt, dict) else [])
                )
                resolved_msgs = [
                    (str(m.get("role") or "user").lower(), str(m.get("text") or ""))
                    for m in compiled_msgs
                    if isinstance(m, dict)
                ]
                _check_code_prompt_generation(
                    nid,
                    label,
                    by_id,
                    resolved_msgs,
                    errors,
                    dify_inputs=dify_inputs,
                )
                continue

            messages = pt if isinstance(pt, list) else ([pt] if isinstance(pt, dict) else [])
            resolved_msgs = []
            for msg in messages:
                if not isinstance(msg, dict):
                    continue
                role = str(msg.get("role") or "user").lower()
                text = msg.get("text", "")
                if isinstance(text, str) and text.startswith("@file:"):
                    rel = text[len("@file:"):].strip()
                    prompt_path = os.path.join(workflow_dir, rel.replace("/", os.sep))
                    if not os.path.isfile(prompt_path):
                        errors.append(f"{label(nid)} @file prompt target missing: {prompt_path}")
                        continue
                    with open(prompt_path, encoding="utf-8") as pf:
                        prompt_text = pf.read()
                    for ref_node, ref_var in TEMPLATE_REF.findall(prompt_text):
                        check_ref(nid, ref_node, ref_var, f"{{{{#...#}}}} reference in {rel}")
                    resolved_msgs.append((role, prompt_text))
                elif isinstance(text, str) and text.strip():
                    warnings.append(
                        f"{label(nid)} has inline LLM prompt text instead of @file: (run 'difycult eval extract' or move it to prompts/)"
                    )
                    resolved_msgs.append((role, text))
            _check_code_prompt_generation(nid, label, by_id, resolved_msgs, errors)
            continue

        if t != "code":
            continue
        ref = data.get("code", "")
        if not (isinstance(ref, str) and ref.startswith("@file:")):
            warnings.append(
                f"{label(nid)} has inline code instead of @file: (run 'difycult scaffold unpack' or move it to nodes/)"
            )
            continue
        py_path = os.path.join(workflow_dir, ref[len("@file:"):].strip().replace("/", os.sep))
        if not os.path.isfile(py_path):
            errors.append(f"{label(nid)} @file target missing: {py_path}")
            continue
        with open(py_path, encoding="utf-8") as pf:
            code_str = pf.read()
        try:
            fn, return_sets = _main_return_keys(code_str)
        except SyntaxError as ex:
            errors.append(f"{label(nid)} {py_path}: SyntaxError {ex}")
            continue
        if fn is None:
            errors.append(f"{label(nid)} {py_path}: missing def main(...)")
            continue
        expected_args = [v.get("variable") for v in data.get("variables", []) if v.get("variable")]
        actual = [a.arg for a in fn.args.args]
        required = actual[: len(actual) - len(fn.args.defaults)]
        if not fn.args.vararg and not fn.args.kwarg and actual != expected_args and required != expected_args:
            errors.append(f"{label(nid)} main{tuple(actual)} != YAML variables {expected_args}")
        declared = set((data.get("outputs") or {}).keys())
        for lineno, keys in return_sets:
            missing, extra = declared - keys, keys - declared
            if missing:
                errors.append(f"{label(nid)} {os.path.basename(py_path)}:{lineno} return lacks declared outputs {sorted(missing)}")
            if extra:
                warnings.append(f"{label(nid)} {os.path.basename(py_path)}:{lineno} returns undeclared keys {sorted(extra)}")

    if is_chatflow and not any(
        (n.get("data") or {}).get("type") == "answer" for n in nodes if isinstance(n, dict)
    ):
        errors.append("Chatflow (mode: advanced-chat) has no 'answer' node")

    for ev in wf.get("environment_variables", []):
        if ev.get("value") not in ("", None):
            errors.append(f"environment variable {ev.get('name')} has a value in template.yml; keep it in .env")

    if strict:
        errors, warnings = errors + warnings, []
    return errors, warnings


def run_lint(
    workflow_dir: Optional[str] = None,
    strict: bool = False,
) -> int:
    """Lint the workflow directory and print diagnostics."""
    resolved_dir = require_workflow_dir(workflow_dir)

    errors, warnings = lint_workflow_dir(resolved_dir, strict=strict)
    for w in warnings:
        print(f"[WARN] {w}")
    for e in errors:
        print(f"[ERROR] {e}")
    print(f"[lint] {len(errors)} error(s), {len(warnings)} warning(s)")
    return 1 if errors else 0
