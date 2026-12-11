"""Run unit tests for a workflow."""
import os
import subprocess
import sys
from typing import List, Optional

from difycult.core.config import get_workflow_dir, load_workflow_env


def run_unit_tests(
    workflow_name: str,
    extra_args: Optional[List[str]] = None,
    workflows_dir: Optional[str] = None,
) -> int:
    """Execute unit tests for the given workflow."""
    workflow_dir = get_workflow_dir(workflow_name, workflows_dir=workflows_dir)
    tests_dir = os.path.join(workflow_dir, "tests")
    test_script = os.path.join(tests_dir, "run_unit_tests.py")

    if os.path.isfile(test_script):
        cmd = [sys.executable, test_script] + (extra_args or [])
        res = subprocess.run(cmd, cwd=workflow_dir)
        return res.returncode

    if os.path.isdir(tests_dir):
        load_workflow_env(workflow_name, workflows_dir=workflows_dir)
        env = os.environ.copy()
        existing_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{workflow_dir}{os.pathsep}{existing_pp}" if existing_pp else workflow_dir
        cmd = [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py", "-t", "."] + (
            extra_args or []
        )
        res = subprocess.run(cmd, cwd=workflow_dir, env=env)
        return res.returncode

    raise FileNotFoundError(f"Unit tests directory not found: {tests_dir}")
