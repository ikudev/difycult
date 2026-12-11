"""Composite command: run unit tests, lint template, build DSL, and upload to Dify Cloud."""
from typing import Optional

from difycult.commands.build import build_dsl
from difycult.commands.lint import run_lint
from difycult.commands.test import run_unit_tests
from difycult.commands.upload import upload_dsl


def deploy_workflow(
    workflow_name: str,
    inject_env: bool = True,
    file_path: Optional[str] = None,
    app_id: Optional[str] = None,
    workflows_dir: Optional[str] = None,
    dist_dir: Optional[str] = None,
    skip_lint: bool = False,
) -> int:
    """Run tests, lint template (unless skipped), build DSL, and upload to Dify Cloud."""
    total_steps = 3 if skip_lint else 4
    step = 1

    print(f"==> {step}/{total_steps}: Running unit tests ({workflow_name})")
    code = run_unit_tests(workflow_name, workflows_dir=workflows_dir)
    if code != 0:
        print(f"[FAIL] Unit tests failed with exit code {code}. Deployment aborted.")
        return code

    if not skip_lint:
        step += 1
        print(f"==> {step}/{total_steps}: Linting template ({workflow_name})")
        lint_code = run_lint(workflow_name, workflows_dir=workflows_dir)
        if lint_code != 0:
            print(f"[FAIL] Lint failed with exit code {lint_code}. Deployment aborted.")
            return lint_code

    step += 1
    print(f"==> {step}/{total_steps}: Building DSL ({workflow_name})")
    built_file = build_dsl(
        workflow_name,
        inject_env=inject_env,
        out_path=file_path,
        workflows_dir=workflows_dir,
        dist_dir=dist_dir,
    )

    step += 1
    print(f"==> {step}/{total_steps}: Uploading DSL to Dify Cloud ({workflow_name})")
    upload_dsl(
        workflow_name,
        file_path=built_file,
        app_id=app_id,
        workflows_dir=workflows_dir,
        dist_dir=dist_dir,
    )
    print(f"[SUCCESS] Successfully deployed '{workflow_name}'.")
    return 0
