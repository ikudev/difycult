"""Unpack a Dify DSL (.yml/.yaml) or App Package (.ifpkg) file into a workflow directory."""
import copy
import json
import os
import re
from typing import Optional
import yaml

from difycult.core.config import (
    BlockDumper,
    get_workflow_dir,
    get_workflow_name,
    resolve_dist_dir,
)
from difycult.core.package import (
    LoadedDifySource,
    derive_workflow_name,
    load_dify_source,
    slugify_workflow_name,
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
!.env.example

# Compiled DSL / downloaded packages (may contain injected secrets)
dist/*.yml
dist/*.yaml
dist/*.ifpkg

# E2E outputs
e2e/output/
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


def _resolve_default_input_file(workflow_dir: str, resolved_dist: str) -> str:
    wf_name = get_workflow_name(workflow_dir)
    for ext in (".yml", ".yaml", ".ifpkg"):
        candidate = os.path.join(resolved_dist, f"{wf_name}{ext}")
        if os.path.isfile(candidate):
            return candidate
    raise FileNotFoundError(
        f"DSL or .ifpkg file not found in {resolved_dist} for '{wf_name}' (tried .yml, .yaml, .ifpkg)"
    )


def _unpack_dsl_dict(
    workflow_dir: str,
    dsl: dict,
    *,
    source_label: str,
    dist_dir: Optional[str] = None,
) -> str:
    """Scaffold a single workflow directory from a parsed Dify DSL mapping."""
    dsl_copy = copy.deepcopy(dsl)
    workflow_dir = os.path.abspath(workflow_dir)
    wf_name = get_workflow_name(workflow_dir)
    resolved_dist = resolve_dist_dir(dist_dir, workflow_dir=workflow_dir)
    nodes_dir = os.path.join(workflow_dir, "nodes")
    tests_dir = os.path.join(workflow_dir, "tests")
    e2e_dir = os.path.join(workflow_dir, "e2e")
    template_path = os.path.join(workflow_dir, "template.yml")

    os.makedirs(resolved_dist, exist_ok=True)
    os.makedirs(nodes_dir, exist_ok=True)
    os.makedirs(tests_dir, exist_ok=True)
    os.makedirs(os.path.join(e2e_dir, "input"), exist_ok=True)
    os.makedirs(os.path.join(e2e_dir, "output"), exist_ok=True)

    for path, content in [
        (os.path.join(workflow_dir, ".gitignore"), DEFAULT_GITIGNORE),
        (os.path.join(nodes_dir, "__init__.py"), NODES_INIT_CODE),
        (os.path.join(tests_dir, "__init__.py"), '"""Workflow unit tests."""\n'),
    ]:
        if not os.path.isfile(path):
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)

    wf = dsl_copy.get("workflow")
    if not isinstance(wf, dict):
        app_mode = (dsl_copy.get("app") or {}).get("mode", "unknown")
        print(f"[unpack] Warning: app mode '{app_mode}' has no workflow graph; unpacking template.yml without nodes.")
        wf = {}

    existing_map = _existing_node_map(template_path)
    idx = 0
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

    env_names = []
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
    if not os.path.isfile(os.path.join(e2e_dir, "testcases.json")):
        with open(os.path.join(e2e_dir, "testcases.json"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"workflow": wf_name, "cases": []}, ensure_ascii=False, indent=2) + "\n")

    print(f"[unpack] Unpacked {idx} code node(s) from {source_label} -> {workflow_dir}")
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
    )

    if source.source_format == "ifpkg":
        notes = []
        if source.icon_paths:
            notes.append(f"{len(source.icon_paths)} icon(s)")
        if source.agent_resource_refs:
            notes.append(f"{len(source.agent_resource_refs)} agent resource group(s)")
        if notes:
            print(f"[unpack] Note: .ifpkg archive also contains {', '.join(notes)} (not extracted into template.yml).")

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


def import_workflow(
    file_path: str,
    target_dir: Optional[str] = None,
    dist_dir: Optional[str] = None,
    include_tools: bool = False,
) -> str:
    """Import a Dify DSL (.yml/.yaml) or App Package (.ifpkg) into target_dir (default: ./<derived_name>)."""
    src_path = os.path.abspath(file_path)
    source = load_dify_source(src_path)
    dest_dir = os.path.abspath(target_dir) if target_dir else os.path.abspath(
        os.path.join(os.getcwd(), derive_workflow_name(source))
    )
    return _unpack_loaded_source(
        dest_dir,
        source,
        dist_dir=dist_dir,
        include_tools=include_tools,
    )
