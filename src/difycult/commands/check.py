"""Composite command: run unit tests, lint template, then build DSL."""
from typing import Optional

from difycult.commands.build import build_dsl
from difycult.commands.lint import run_lint
from difycult.commands.test import run_unit_tests


def check_workflow(
    workflow_name: str,
    inject_env: bool = True,
    out_path: Optional[str] = None,
    workflows_dir: Optional[str] = None,
    dist_dir: Optional[str] = None,
    strict: bool = False,
    skip_lint: bool = False,
) -> int:
    """Run unit tests, lint template (unless skipped), and build the workflow DSL."""
    total_steps = 2 if skip_lint else 3
    step = 1

    print(f"==> {step}/{total_steps}: Running unit tests ({workflow_name})")
    code = run_unit_tests(workflow_name, workflows_dir=workflows_dir)
    if code != 0:
        print(f"[FAIL] Unit tests failed with exit code {code}.")
        return code

    if not skip_lint:
        step += 1
        print(f"==> {step}/{total_steps}: Linting template ({workflow_name})")
        lint_code = run_lint(workflow_name, strict=strict, workflows_dir=workflows_dir)
        if lint_code != 0:
            print(f"[FAIL] Lint failed with exit code {lint_code}.")
            return lint_code

    step += 1
    print(f"==> {step}/{total_steps}: Building DSL ({workflow_name})")
    build_dsl(
        workflow_name,
        inject_env=inject_env,
        out_path=out_path,
        workflows_dir=workflows_dir,
        dist_dir=dist_dir,
    )
    print(f"[SUCCESS] Checks passed and DSL build succeeded for '{workflow_name}'.")
    return 0
