"""Transpile template.yml + nodes/*.py into dist/<workflow_name>.yml."""
import ast
import os
from typing import Optional
import yaml

from difycult.core.config import (
    BlockDumper,
    get_workflow_name,
    is_model_config_dsl,
    load_workflow_env,
    require_workflow_dir,
    resolve_dist_dir,
)
from difycult.llm.dotprompt import (
    agent_prompt_ref,
    check_agent_prompt_links,
    compile_dotprompt_into_agent_node,
    compile_dotprompt_into_dify_node,
    compile_dotprompt_into_model_config,
)


def _validate_signature(py_path: str, code_str: str, expected_vars: list, title: str, nid: str):
    tree = ast.parse(code_str, filename=py_path)
    fn = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main"), None)
    if fn is None:
        raise ValueError(f"Node [{nid}] '{title}' ({py_path}) is missing 'def main(...)'.")
    actual = [a.arg for a in fn.args.args]
    num_defaults = len(fn.args.defaults)
    required = actual[:-num_defaults] if num_defaults > 0 else actual
    if not fn.args.vararg and not fn.args.kwarg:
        # Valid if expected matches all arguments, or matches required arguments with optional defaults omitted in YAML
        is_valid = (actual == expected_vars) or (required == expected_vars and len(actual) >= len(expected_vars))
        if not is_valid:
            raise ValueError(
                f"Signature mismatch in [{nid}] '{title}' ({py_path}):\n"
                f"  YAML variables: {expected_vars}\n  Python main() : {actual}"
            )


def build_dsl(
    inject_env: bool = True,
    out_path: Optional[str] = None,
    workflow_dir: Optional[str] = None,
    dist_dir: Optional[str] = None,
) -> str:
    """Compile template.yml and inlined Code nodes into a Dify DSL YAML file."""
    wf_dir = require_workflow_dir(workflow_dir)
    wf_name = get_workflow_name(wf_dir)
    load_workflow_env(wf_dir)

    template_path = os.path.join(wf_dir, "template.yml")
    if not os.path.isfile(template_path):
        legacy_path = os.path.join(wf_dir, "workflow.t.yml")
        if os.path.isfile(legacy_path):
            template_path = legacy_path
        else:
            raise FileNotFoundError(f"Template DSL not found: {template_path}")

    with open(template_path, encoding="utf-8") as f:
        dsl = yaml.safe_load(f)

    count = 0
    prompt_count = 0
    agent_prompt_count = 0
    is_mc = is_model_config_dsl(dsl) and isinstance(dsl.get("model_config"), dict)
    app_mode = str((dsl.get("app") or {}).get("mode") or "workflow").strip().lower()

    if is_mc:
        mc = dsl["model_config"]
        pre = mc.get("pre_prompt")
        if isinstance(pre, str) and pre.startswith("@file:"):
            rel = pre[len("@file:"):].strip()
            prompt_path = os.path.join(wf_dir, rel.replace("/", os.sep))
            if not os.path.isfile(prompt_path):
                raise FileNotFoundError(f"Prompt file not found for model_config.pre_prompt: {prompt_path}")
            compile_dotprompt_into_model_config(prompt_path, mc)
            prompt_count += 1
    else:
        for node in (dsl.get("workflow") or {}).get("graph", {}).get("nodes", []):
            data = node.get("data", {})
            ntype = data.get("type")
            if ntype == "code":
                ref = data.get("code", "")
                if isinstance(ref, str) and ref.startswith("@file:"):
                    rel = ref[len("@file:"):].strip()
                    py_path = os.path.join(wf_dir, rel.replace("/", os.sep))
                    with open(py_path, encoding="utf-8") as pf:
                        code_str = "\n".join(l.rstrip() for l in pf.read().splitlines()).strip() + "\n"
                    expected = [v.get("variable", "") for v in data.get("variables", []) if v.get("variable")]
                    _validate_signature(py_path, code_str, expected, data.get("title", ""), str(node.get("id", "")))
                    data["code"] = code_str
                    count += 1
            elif ntype == "agent":
                node_label = f"[{node.get('id', '')}] '{data.get('title', '')}'"
                rel = agent_prompt_ref(data)
                try:
                    check_agent_prompt_links(data)
                    if rel:
                        prompt_path = os.path.join(wf_dir, rel.replace("/", os.sep))
                        if not os.path.isfile(prompt_path):
                            raise FileNotFoundError(f"Prompt file not found for {node_label}: {prompt_path}")
                        compile_dotprompt_into_agent_node(prompt_path, data)
                        agent_prompt_count += 1
                except ValueError as exc:
                    raise ValueError(f"Agent node {node_label}: {exc}") from exc
            elif ntype == "llm":
                pt = data.get("prompt_template")
                if isinstance(pt, str) and pt.startswith("@file:"):
                    rel = pt[len("@file:"):].strip()
                    prompt_path = os.path.join(wf_dir, rel.replace("/", os.sep))
                    if not os.path.isfile(prompt_path):
                        raise FileNotFoundError(
                            f"Prompt file not found for [{node.get('id', '')}] '{data.get('title', '')}': {prompt_path}"
                        )
                    compile_dotprompt_into_dify_node(prompt_path, data)
                    prompt_count += 1
                else:
                    messages = pt if isinstance(pt, list) else ([pt] if isinstance(pt, dict) else [])
                    for msg in messages:
                        if not isinstance(msg, dict):
                            continue
                        ref = msg.get("text", "")
                        if isinstance(ref, str) and ref.startswith("@file:"):
                            rel = ref[len("@file:"):].strip()
                            prompt_path = os.path.join(wf_dir, rel.replace("/", os.sep))
                            if not os.path.isfile(prompt_path):
                                raise FileNotFoundError(
                                    f"Prompt file not found for [{node.get('id', '')}] '{data.get('title', '')}': {prompt_path}"
                                )
                            with open(prompt_path, encoding="utf-8") as pf:
                                msg["text"] = pf.read().rstrip("\n")
                            prompt_count += 1

        if inject_env:
            for ev in (dsl.get("workflow") or {}).get("environment_variables", []):
                name = ev.get("name")
                if name and not name.startswith("DIFY_") and os.environ.get(name):
                    ev["value"] = os.environ[name]

    resolved_dist = resolve_dist_dir(dist_dir, workflow_dir=wf_dir)
    target = out_path or os.path.join(resolved_dist, f"{wf_name}.yml")
    os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
    header = (
        f"# Dify App DSL ({app_mode}): {wf_name}\n"
        "# Auto-generated by difycult build from template.yml.\n\n"
    )
    with open(target, "w", encoding="utf-8") as f:
        f.write(header + yaml.dump(dsl, Dumper=BlockDumper, allow_unicode=True, sort_keys=False, width=120))

    if is_mc:
        print(f"[build] Compiled {app_mode} app ({prompt_count} prompt file(s)) -> {target}")
    else:
        prompt_suffix = f", {prompt_count} LLM prompt file(s)" if prompt_count else ""
        if agent_prompt_count:
            prompt_suffix += f", {agent_prompt_count} Agent prompt file(s)"
        print(f"[build] Transpiled {count} code node(s){prompt_suffix} -> {target}")
    return target
