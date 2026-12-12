"""Composite command: run unit tests, lint template, then build DSL."""
from typing import Optional

from difycult.commands.build import build_dsl
from difycult.commands.lint import run_lint
from difycult.commands.test import run_unit_tests
from difycult.core.config import get_workflow_name, require_workflow_dir


def check_workflow(
    inject_env: bool = True,
    out_path: Optional[str] = None,
    workflow_dir: Optional[str] = None,
    dist_dir: Optional[str] = None,
    strict: bool = False,
    skip_lint: bool = False,
) -> int:
    """Run unit tests, lint template (unless skipped), and build the workflow DSL."""
    wf_dir = require_workflow_dir(workflow_dir)
    wf_name = get_workflow_name(wf_dir)
    total_steps = 2 if skip_lint else 3
    step = 1

    print(f"==> {step}/{total_steps}: Running unit tests ({wf_name})")
    code = run_unit_tests(workflow_dir=wf_dir)
    if code != 0:
        print(f"[FAIL] Unit tests failed with exit code {code}.")
        return code

    if not skip_lint:
        step += 1
        print(f"==> {step}/{total_steps}: Linting template ({wf_name})")
        lint_code = run_lint(workflow_dir=wf_dir, strict=strict)
        if lint_code != 0:
            print(f"[FAIL] Lint failed with exit code {lint_code}.")
            return lint_code

    step += 1
    print(f"==> {step}/{total_steps}: Building DSL ({wf_name})")
    build_dsl(
        inject_env=inject_env,
        out_path=out_path,
        workflow_dir=wf_dir,
        dist_dir=dist_dir,
    )
    print(f"[SUCCESS] Checks passed and DSL build succeeded for '{wf_name}'.")
    return 0
