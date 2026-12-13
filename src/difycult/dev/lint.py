"""Static checks for a difycult workflow's template.yml."""
import ast
import os
import re
from typing import List, Optional, Tuple

import yaml

from difycult.core.config import require_workflow_dir
from difycult.llm.dotprompt import (
    DotpromptError,
    FrontmatterError,
    compile_dotprompt_into_dify_node,
    parse_dotprompt_file,
)

SPECIAL_SELECTOR_ROOTS = {"sys", "env", "conversation", "rag"}
TEMPLATE_REF = re.compile(r"\{\{#([A-Za-z0-9_\-]+)\.([A-Za-z0-9_.\-]+)#\}\}")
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

    wf = dsl.get("workflow", {})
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

        if t == "llm":
            pt = data.get("prompt_template")
            if isinstance(pt, str) and pt.startswith("@file:"):
                rel = pt[len("@file:"):].strip()
                prompt_path = os.path.join(workflow_dir, rel.replace("/", os.sep))
                if not os.path.isfile(prompt_path):
                    errors.append(f"{label(nid)} @file prompt target missing: {prompt_path}")
                    continue
                try:
                    dp_info = parse_dotprompt_file(prompt_path)
                except (DotpromptError, FrontmatterError, ValueError, yaml.YAMLError) as exc:
                    errors.append(f"{label(nid)} {rel}: invalid Dotprompt: {exc}")
                    continue

                raw_dify_tokens = dp_info.get("raw_dify_tokens") or []
                for bad_tok in raw_dify_tokens:
                    errors.append(
                        f"{label(nid)} {rel}: raw Dify token '{bad_tok}' in Dotprompt body; "
                        "use {{var}} + dify.inputs (or {{@env.NAME}}) instead"
                    )
                if raw_dify_tokens:
                    continue

                try:
                    compile_dotprompt_into_dify_node(prompt_path, dict(data), info=dp_info)
                except (DotpromptError, FrontmatterError, ValueError, yaml.YAMLError) as exc:
                    errors.append(f"{label(nid)} {rel}: invalid Dotprompt: {exc}")
                    continue

                dify_inputs = dp_info.get("dify_inputs") or {}
                input_default = dp_info.get("input_default") or {}
                for alias, selector in dify_inputs.items():
                    if selector == "context":
                        if not (isinstance(data.get("context"), dict) and data["context"].get("enabled")):
                            warnings.append(
                                f"{label(nid)} {rel}: dify.inputs.{alias}='context' but node context is disabled"
                            )
                        continue
                    if "." not in selector:
                        errors.append(
                            f"{label(nid)} {rel}: dify.inputs.{alias}='{selector}' must be '<node_id>.<var>' or 'context'"
                        )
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
                continue

            messages = pt if isinstance(pt, list) else ([pt] if isinstance(pt, dict) else [])
            for msg in messages:
                if not isinstance(msg, dict):
                    continue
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
                elif isinstance(text, str) and text.strip():
                    warnings.append(
                        f"{label(nid)} has inline LLM prompt text instead of @file: (run 'difycult llm extract' or move it to prompts/)"
                    )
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
