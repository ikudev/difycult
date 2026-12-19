"""Unit test discovery, inspection, and targeted execution for Dify Code nodes."""
from __future__ import annotations

import ast
import os
import subprocess
import sys
from typing import Any, Dict, List, Optional

import yaml

from difycult.core.config import is_model_config_dsl, is_roster_agent_dsl, load_workflow_env, require_workflow_dir


def find_template_file(wf_dir: str) -> str:
    """Locate template.yml (or legacy workflow.t.yml) in ``wf_dir``."""
    for name in ("template.yml", "workflow.t.yml"):
        candidate = os.path.join(wf_dir, name)
        if os.path.isfile(candidate):
            return candidate
    raise FileNotFoundError(f"Template DSL not found: {os.path.join(wf_dir, 'template.yml')}")


def is_stub_test_file(test_path: str) -> bool:
    """Return True if ``test_path`` is the minimal ``test_callable`` stub emitted by unpack."""
    if not os.path.isfile(test_path):
        return False
    try:
        with open(test_path, encoding="utf-8") as f:
            src = f.read()
        tree = ast.parse(src, filename=test_path)
    except (OSError, SyntaxError):
        return False

    test_methods: list[str] = []
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        is_testcase = any(
            (isinstance(base, ast.Name) and "TestCase" in base.id)
            or (isinstance(base, ast.Attribute) and base.attr == "TestCase")
            for base in node.bases
        )
        if not is_testcase:
            continue
        for item in node.body:
            if isinstance(item, ast.FunctionDef) and item.name.startswith("test_"):
                test_methods.append(item.name)

    return test_methods == ["test_callable"]


def _inspect_main_signature(code_path: str) -> tuple[list[str], int]:
    if not os.path.isfile(code_path):
        return [], 0
    try:
        with open(code_path, encoding="utf-8") as f:
            src = f.read()
        tree = ast.parse(src, filename=code_path)
    except (OSError, SyntaxError):
        return [], 0
    fn = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main"), None)
    if fn is None:
        return [], 0
    return [a.arg for a in fn.args.args], len(fn.args.defaults)


def inspect_code_nodes(workflow_dir: Optional[str] = None) -> List[Dict[str, Any]]:
    """Inspect all ``@file:`` Code nodes in template.yml and their unit test status."""
    wf_dir = require_workflow_dir(workflow_dir)
    template_path = find_template_file(wf_dir)
    with open(template_path, encoding="utf-8") as f:
        dsl = yaml.safe_load(f) or {}

    nodes_raw = ((dsl.get("workflow") or {}).get("graph") or {}).get("nodes") or []
    results: List[Dict[str, Any]] = []
    for node in nodes_raw:
        if not isinstance(node, dict):
            continue
        data = node.get("data") or {}
        if data.get("type") != "code":
            continue
        code_ref = data.get("code", "")
        if not (isinstance(code_ref, str) and code_ref.startswith("@file:")):
            continue

        code_rel = code_ref[len("@file:"):].strip()
        code_path = os.path.join(wf_dir, code_rel.replace("/", os.sep))
        module = os.path.splitext(os.path.basename(code_rel))[0]
        test_rel = f"tests/test_{module}.py"
        test_path = os.path.join(wf_dir, "tests", f"test_{module}.py")

        if not os.path.isfile(test_path):
            status = "missing"
        elif is_stub_test_file(test_path):
            status = "stub"
        else:
            status = "tested"

        variables: list[dict[str, Any]] = []
        for var in data.get("variables") or []:
            if isinstance(var, dict) and var.get("variable"):
                variables.append(
                    {
                        "variable": str(var["variable"]),
                        "value_type": str(var.get("value_type") or "string"),
                        "value_selector": var.get("value_selector") or [],
                    }
                )

        outputs: dict[str, str] = {}
        raw_outputs = data.get("outputs") or {}
        if isinstance(raw_outputs, dict):
            for k, meta in raw_outputs.items():
                if isinstance(meta, dict):
                    outputs[str(k)] = str(meta.get("type") or "string")
                else:
                    outputs[str(k)] = "string"

        main_args, main_defaults_count = _inspect_main_signature(code_path)
        results.append(
            {
                "node_id": str(node.get("id", "")),
                "title": str(data.get("title") or module),
                "code_rel_path": code_rel,
                "code_path": code_path,
                "module": module,
                "test_rel_path": test_rel,
                "test_path": test_path,
                "status": status,
                "variables": variables,
                "outputs": outputs,
                "main_args": main_args,
                "main_defaults_count": main_defaults_count,
            }
        )
    return results


def match_code_nodes(nodes: List[Dict[str, Any]], selectors: List[str]) -> List[Dict[str, Any]]:
    """Resolve user selectors (module, filename, path, node ID, or title) to Code node dicts."""
    matched: List[Dict[str, Any]] = []
    seen_modules: set[str] = set()
    for raw in selectors:
        sel = raw.strip()
        hits = [
            n
            for n in nodes
            if sel in (n["module"], f"{n['module']}.py", n["code_rel_path"], n["node_id"])
            or sel.lower() == n["title"].lower()
        ]
        if not hits:
            available = ", ".join(f"{n['module']} ({n['title']})" for n in nodes) or "(none)"
            raise ValueError(f"No Code node matches '{raw}'. Available: {available}")
        for hit in hits:
            if hit["module"] not in seen_modules:
                seen_modules.add(hit["module"])
                matched.append(hit)
    return matched


def run_unit_tests(
    extra_args: Optional[List[str]] = None,
    workflow_dir: Optional[str] = None,
    nodes: Optional[List[str]] = None,
) -> int:
    """Execute unit tests for the workflow directory using Python's built-in unittest runner."""
    wf_dir = require_workflow_dir(workflow_dir)
    tests_dir = os.path.join(wf_dir, "tests")
    if not os.path.isdir(tests_dir):
        if not nodes:
            for fname in ("template.yml", "workflow.t.yml"):
                cand = os.path.join(wf_dir, fname)
                if os.path.isfile(cand):
                    with open(cand, encoding="utf-8") as f:
                        dsl = yaml.safe_load(f) or {}
                    if is_model_config_dsl(dsl) or is_roster_agent_dsl(dsl):
                        print("[test] No Code nodes in app; skipping unit tests.")
                        return 0
                    break
        raise FileNotFoundError(f"Unit tests directory not found: {tests_dir}")

    load_workflow_env(wf_dir)
    env = os.environ.copy()
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{wf_dir}{os.pathsep}{existing_pp}" if existing_pp else wf_dir

    if nodes:
        all_nodes = inspect_code_nodes(wf_dir)
        selected = match_code_nodes(all_nodes, nodes)
        targets: list[str] = []
        for entry in selected:
            if not os.path.isfile(entry["test_path"]):
                raise FileNotFoundError(
                    f"Unit test file not found for node '{entry['title']}': {entry['test_rel_path']}. "
                    f"Run 'difycult test generate --node {entry['module']}' first."
                )
            targets.append(f"tests.test_{entry['module']}")
        cmd = [sys.executable, "-m", "unittest"] + targets + (extra_args or [])
    else:
        custom_runner = os.path.join(tests_dir, "run_unit_tests.py")
        if os.path.isfile(custom_runner):
            cmd = [sys.executable, custom_runner] + (extra_args or [])
        else:
            has_test_files = any(
                fname.startswith("test_") and fname.endswith(".py")
                for fname in os.listdir(tests_dir)
            )
            if not has_test_files:
                try:
                    code_nodes = inspect_code_nodes(wf_dir)
                except Exception:
                    code_nodes = []
                if not code_nodes:
                    print("[test] No Code nodes in workflow; skipping unit tests.")
                    return 0
            cmd = [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py", "-t", "."] + (
                extra_args or []
            )

    res = subprocess.run(cmd, cwd=wf_dir, env=env)
    return res.returncode
