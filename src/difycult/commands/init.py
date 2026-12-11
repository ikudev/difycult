"""Initialize a difycult workspace or scaffold a new workflow directory."""
import json
import os
from typing import Optional

from difycult.commands.unpack import NODES_INIT_CODE, RUN_UNIT_TESTS_CODE
from difycult.core.config import get_dist_dir, get_workflows_dir

DEFAULT_GITIGNORE = """# Python
__pycache__/
*.py[cod]
*.egg-info/
.venv/
venv/

# Secrets
.env
!.env.example

# Compiled DSL (may contain injected secrets)
dist/*.yml

# E2E outputs
workflows/*/e2e/output/
"""

DEFAULT_ENV_TEXT = (
    "DIFY_BASE_URL=https://api.dify.ai/v1\n"
    "DIFY_CONSOLE_API_URL=https://cloud.dify.ai/console/api\n"
    "DIFY_APP_ID=\n"
    "DIFY_CONSOLE_TOKEN=\n"
    "DIFY_WORKFLOW_API_KEY=\n"
)


def _write_if_missing(path: str, content: str) -> None:
    if not os.path.isfile(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)


def init_workspace(
    workflow_name: Optional[str] = None,
    workflows_dir: Optional[str] = None,
    dist_dir: Optional[str] = None,
) -> str:
    """Initialize workflows/ and dist/ directories, and optionally scaffold a workflow."""
    resolved_wf = os.path.abspath(workflows_dir) if workflows_dir else get_workflows_dir()
    resolved_dist = os.path.abspath(dist_dir) if dist_dir else get_dist_dir()

    os.makedirs(resolved_wf, exist_ok=True)
    os.makedirs(resolved_dist, exist_ok=True)
    _write_if_missing(os.path.join(resolved_wf, "__init__.py"), '"""Workflows."""\n')

    if not workflow_name:
        _write_if_missing(os.path.join(os.getcwd(), ".gitignore"), DEFAULT_GITIGNORE)
        print(f"[init] Initialized workspace (workflows={resolved_wf}, dist={resolved_dist})")
        return resolved_wf

    workflow_dir = os.path.join(resolved_wf, workflow_name)
    nodes_dir = os.path.join(workflow_dir, "nodes")
    tests_dir = os.path.join(workflow_dir, "tests")
    e2e_dir = os.path.join(workflow_dir, "e2e")

    os.makedirs(nodes_dir, exist_ok=True)
    os.makedirs(tests_dir, exist_ok=True)
    os.makedirs(os.path.join(e2e_dir, "input"), exist_ok=True)
    os.makedirs(os.path.join(e2e_dir, "output"), exist_ok=True)

    _write_if_missing(os.path.join(workflow_dir, "__init__.py"), f'"""Workflow: {workflow_name}."""\n')
    _write_if_missing(os.path.join(nodes_dir, "__init__.py"), NODES_INIT_CODE)
    _write_if_missing(os.path.join(tests_dir, "__init__.py"), '"""Workflow unit tests."""\n')
    _write_if_missing(os.path.join(tests_dir, "run_unit_tests.py"), RUN_UNIT_TESTS_CODE)
    _write_if_missing(os.path.join(e2e_dir, "__init__.py"), '"""Workflow E2E tests."""\n')
    _write_if_missing(
        os.path.join(e2e_dir, "testcases.json"),
        json.dumps({"workflow": workflow_name, "cases": []}, ensure_ascii=False, indent=2) + "\n",
    )
    _write_if_missing(os.path.join(workflow_dir, ".env.example"), DEFAULT_ENV_TEXT)
    _write_if_missing(os.path.join(workflow_dir, ".env"), DEFAULT_ENV_TEXT)

    print(f"[init] Scaffolded workflow '{workflow_name}' -> {workflow_dir}")
    return workflow_dir
