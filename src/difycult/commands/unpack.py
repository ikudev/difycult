"""Unpack a local Dify DSL .yml file into workflows/<workflow_name>/."""
import json
import os
import re
from typing import Optional
import yaml

from difycult.core.config import BlockDumper, get_dist_dir, get_workflows_dir

# Optional overrides: Code node title -> file slug (e.g. "Pre-Process": "preprocess")
TITLE_SLUG_MAP: dict = {}

# Local-only scaffolding: Dify inlines each node file on its own, so importing difycult here is safe.
NODES_INIT_CODE = '''"""Code nodes package. Loads ../.env on import (local tests only)."""
import os

from difycult.core.config import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))
'''

RUN_UNIT_TESTS_CODE = '''"""Run all unit tests in this workflow's tests/ directory."""
import os
import sys
import unittest

from difycult.core.config import load_dotenv

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
WORKFLOW_DIR = os.path.dirname(TESTS_DIR)
if WORKFLOW_DIR not in sys.path:
    sys.path.insert(0, WORKFLOW_DIR)

load_dotenv(os.path.join(WORKFLOW_DIR, ".env"))

if __name__ == "__main__":
    suite = unittest.defaultTestLoader.discover(TESTS_DIR, pattern="test_*.py", top_level_dir=WORKFLOW_DIR)
    ok = unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()
    sys.exit(0 if ok else 1)
'''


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
        for n in doc.get("workflow", {}).get("graph", {}).get("nodes", [])
        if isinstance(n.get("data", {}).get("code"), str) and n["data"]["code"].startswith("@file:")
    }


def unpack_dsl(
    workflow_name: str,
    file_path: Optional[str] = None,
    workflows_dir: Optional[str] = None,
    dist_dir: Optional[str] = None,
) -> str:
    """Split an exported Dify DSL YAML into template.yml, nodes/*.py, tests/, e2e/, and .env scaffolding."""
    resolved_dist = os.path.abspath(dist_dir) if dist_dir else get_dist_dir()
    src_yml = os.path.abspath(file_path or os.path.join(resolved_dist, f"{workflow_name}.yml"))
    if not os.path.isfile(src_yml):
        raise FileNotFoundError(f"DSL file not found: {src_yml}")

    with open(src_yml, encoding="utf-8") as f:
        dsl = yaml.safe_load(f)

    target_workflows_dir = os.path.abspath(workflows_dir) if workflows_dir else get_workflows_dir()
    workflow_dir = os.path.join(target_workflows_dir, workflow_name)
    nodes_dir = os.path.join(workflow_dir, "nodes")
    tests_dir = os.path.join(workflow_dir, "tests")
    e2e_dir = os.path.join(workflow_dir, "e2e")
    template_path = os.path.join(workflow_dir, "template.yml")

    os.makedirs(nodes_dir, exist_ok=True)
    os.makedirs(tests_dir, exist_ok=True)
    os.makedirs(os.path.join(e2e_dir, "input"), exist_ok=True)
    os.makedirs(os.path.join(e2e_dir, "output"), exist_ok=True)

    for path, content in [
        (os.path.join(target_workflows_dir, "__init__.py"), '"""Workflows."""\n'),
        (os.path.join(workflow_dir, "__init__.py"), f'"""Workflow: {workflow_name}."""\n'),
        (os.path.join(nodes_dir, "__init__.py"), NODES_INIT_CODE),
        (os.path.join(tests_dir, "__init__.py"), '"""Workflow unit tests."""\n'),
        (os.path.join(e2e_dir, "__init__.py"), '"""Workflow E2E tests."""\n'),
    ]:
        if not os.path.isfile(path):
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)

    existing_map = _existing_node_map(template_path)
    idx = 0
    for node in dsl.get("workflow", {}).get("graph", {}).get("nodes", []):
        data = node.get("data", {})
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
    for ev in dsl.get("workflow", {}).get("environment_variables", []):
        if isinstance(ev, dict) and ev.get("name"):
            env_names.append(ev["name"])
            ev["value"] = ""

    with open(template_path, "w", encoding="utf-8") as f:
        yaml.dump(dsl, f, Dumper=BlockDumper, allow_unicode=True, sort_keys=False, width=120)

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
    if not os.path.isfile(os.path.join(tests_dir, "run_unit_tests.py")):
        with open(os.path.join(tests_dir, "run_unit_tests.py"), "w", encoding="utf-8") as f:
            f.write(RUN_UNIT_TESTS_CODE)
    if not os.path.isfile(os.path.join(e2e_dir, "testcases.json")):
        with open(os.path.join(e2e_dir, "testcases.json"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"workflow": workflow_name, "cases": []}, ensure_ascii=False, indent=2) + "\n")

    print(f"[unpack] Unpacked {idx} code node(s) from {src_yml} -> {workflow_dir}")
    return workflow_dir
