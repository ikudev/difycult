"""Composite command: run unit tests, lint template, build DSL, and upload to Dify Cloud."""
import os
from typing import Iterable, Optional

from difycult.core.config import get_workflow_name, load_workflow_env, require_workflow_dir
from difycult.dev.build import build_dsl
from difycult.dev.lint import run_lint
from difycult.sync.upload import empty_env_message, empty_env_variables, upload_dsl
from difycult.test.runner import run_unit_tests


def deploy_workflow(
    inject_env: bool = True,
    file_path: Optional[str] = None,
    app_id: Optional[str] = None,
    workflow_dir: Optional[str] = None,
    dist_dir: Optional[str] = None,
    skip_lint: bool = False,
    dry_run: bool = False,
    allow_empty: Iterable[str] = (),
) -> int:
    """Run tests, lint template (unless skipped), build DSL, and upload to Dify Cloud."""
    wf_dir = require_workflow_dir(workflow_dir)
    wf_name = get_workflow_name(wf_dir)
    total_steps = 3 if skip_lint else 4
    step = 1

    print(f"==> {step}/{total_steps}: Running unit tests ({wf_name})")
    code = run_unit_tests(workflow_dir=wf_dir)
    if code != 0:
        print(f"[FAIL] Unit tests failed with exit code {code}. Deployment aborted.")
        return code

    if not skip_lint:
        step += 1
        print(f"==> {step}/{total_steps}: Linting template ({wf_name})")
        lint_code = run_lint(workflow_dir=wf_dir)
        if lint_code != 0:
            print(f"[FAIL] Lint failed with exit code {lint_code}. Deployment aborted.")
            return lint_code

    step += 1
    print(f"==> {step}/{total_steps}: Building DSL ({wf_name})")
    built_file = build_dsl(
        inject_env=inject_env,
        out_path=file_path,
        workflow_dir=wf_dir,
        dist_dir=dist_dir,
    )

    if dry_run:
        load_workflow_env(wf_dir)
        empty = [n for n in empty_env_variables(built_file) if n not in set(allow_empty)]
        if empty:
            print(f"[WARN] A real deploy would stop here. {empty_env_message(empty)}")
        resolved_app = app_id or os.environ.get("DIFY_APP_ID", "").strip() or "from .env"
        print(
            f"[deploy] Dry run complete. Would upload {built_file} "
            f"(app_id={resolved_app}). Skipping Console API call."
        )
        return 0

    step += 1
    print(f"==> {step}/{total_steps}: Uploading DSL to Dify Cloud ({wf_name})")
    upload_dsl(
        file_path=built_file,
        app_id=app_id,
        workflow_dir=wf_dir,
        dist_dir=dist_dir,
        allow_empty=allow_empty,
    )
    print(f"[SUCCESS] Successfully deployed '{wf_name}'.")
    return 0
