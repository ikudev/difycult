"""Run E2E tests for a workflow (custom e2e/run_e2e.py or built-in runner)."""
import os
import subprocess
import sys
from typing import List, Optional

from difycult.core.config import get_workflow_dir
from difycult.core.e2e_runner import run_e2e


def run_e2e_tests(
    workflow_name: str,
    extra_args: Optional[List[str]] = None,
    workflows_dir: Optional[str] = None,
) -> int:
    """Execute custom e2e/run_e2e.py if present, otherwise use the built-in E2E runner."""
    workflow_dir = get_workflow_dir(workflow_name, workflows_dir=workflows_dir)
    e2e_script = os.path.join(workflow_dir, "e2e", "run_e2e.py")
    if os.path.isfile(e2e_script):
        cmd = [sys.executable, e2e_script] + (extra_args or [])
        res = subprocess.run(cmd, cwd=workflow_dir)
        return res.returncode

    return run_e2e(workflow_dir, argv=extra_args or [])
