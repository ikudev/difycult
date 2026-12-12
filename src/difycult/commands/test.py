"""Run unit tests for a workflow."""
import os
import subprocess
import sys
from typing import List, Optional

from difycult.core.config import load_workflow_env, require_workflow_dir


def run_unit_tests(
    extra_args: Optional[List[str]] = None,
    workflow_dir: Optional[str] = None,
) -> int:
    """Execute unit tests for the workflow directory using Python's built-in unittest runner."""
    wf_dir = require_workflow_dir(workflow_dir)
    tests_dir = os.path.join(wf_dir, "tests")
    if not os.path.isdir(tests_dir):
        raise FileNotFoundError(f"Unit tests directory not found: {tests_dir}")

    load_workflow_env(wf_dir)
    env = os.environ.copy()
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{wf_dir}{os.pathsep}{existing_pp}" if existing_pp else wf_dir

    custom_runner = os.path.join(tests_dir, "run_unit_tests.py")
    if os.path.isfile(custom_runner):
        cmd = [sys.executable, custom_runner] + (extra_args or [])
    else:
        cmd = [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py", "-t", "."] + (
            extra_args or []
        )
    res = subprocess.run(cmd, cwd=wf_dir, env=env)
    return res.returncode
