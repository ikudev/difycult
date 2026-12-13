"""Structured unit test execution, quality/sandbox auditing, and failure triage."""
from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from typing import Any, Dict, List, Optional

from difycult.core.config import load_workflow_env, require_workflow_dir
from difycult.test.runner import inspect_code_nodes, match_code_nodes

_DISALLOWED_SANDBOX_MODULES = {
    "requests",
    "httpx",
    "urllib",
    "http",
    "socket",
    "subprocess",
    "threading",
    "multiprocessing",
    "difycult",
}

_INLINE_UNITTEST_JSON_RUNNER = r"""
import io, json, sys, unittest

targets = json.loads(sys.argv[1])
loader = unittest.defaultTestLoader
if targets:
    suite = loader.loadTestsFromNames(targets)
else:
    suite = loader.discover("tests", pattern="test_*.py", top_level_dir=".")

stream = io.StringIO()
runner = unittest.TextTestRunner(stream=stream, verbosity=1)
result = runner.run(suite)

failures = []
for kind, items in (("failure", result.failures), ("error", result.errors)):
    for test, tb in items:
        test_id = test.id() if hasattr(test, "id") else str(test)
        lines = [ln.strip() for ln in tb.strip().splitlines() if ln.strip()]
        summary = lines[-1] if lines else kind
        parts = test_id.split(".")
        module = parts[1] if len(parts) >= 2 and parts[0] == "tests" else parts[0]
        failures.append({
            "test_id": test_id,
            "kind": kind,
            "module": module,
            "traceback": tb,
            "summary": summary,
        })

passed = max(0, result.testsRun - len(result.failures) - len(result.errors) - len(result.skipped))
print(json.dumps({
    "tests_run": result.testsRun,
    "passed": passed,
    "failed": len(result.failures),
    "errors": len(result.errors),
    "skipped": len(result.skipped),
    "failures": failures,
}))
"""


def _run_unittest_json(wf_dir: str, targets: Optional[List[str]] = None) -> Dict[str, Any]:
    """Execute unittest in a subprocess and return structured execution counts and failures."""
    tests_dir = os.path.join(wf_dir, "tests")
    if not os.path.isdir(tests_dir):
        return {
            "tests_run": 0,
            "passed": 0,
            "failed": 0,
            "errors": 0,
            "skipped": 0,
            "failures": [],
        }

    load_workflow_env(wf_dir)
    env = os.environ.copy()
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{wf_dir}{os.pathsep}{existing_pp}" if existing_pp else wf_dir

    cmd = [sys.executable, "-c", _INLINE_UNITTEST_JSON_RUNNER, json.dumps(targets or [])]
    res = subprocess.run(cmd, cwd=wf_dir, env=env, capture_output=True, text=True, check=False)
    if res.returncode != 0 or not res.stdout.strip():
        err_msg = (res.stderr or res.stdout or "unittest runner failed").strip()
        return {
            "tests_run": 0,
            "passed": 0,
            "failed": 0,
            "errors": 1,
            "skipped": 0,
            "failures": [
                {
                    "test_id": "unittest.runner",
                    "kind": "error",
                    "module": "tests",
                    "traceback": err_msg,
                    "summary": err_msg.splitlines()[-1] if err_msg else "unittest runner error",
                }
            ],
        }
    return json.loads(res.stdout)


def _check_sandbox(code_path: str) -> List[str]:
    """Inspect a Code node file for Dify sandbox violations (network, env, local imports, file I/O)."""
    violations: List[str] = []
    if not os.path.isfile(code_path):
        return [f"Missing Code node source file: {code_path}"]
    try:
        with open(code_path, encoding="utf-8") as f:
            src = f.read()
        tree = ast.parse(src, filename=code_path)
    except SyntaxError as exc:
        return [f"SyntaxError in {os.path.basename(code_path)}: {exc}"]
    except OSError as exc:
        return [f"Cannot read {code_path}: {exc}"]

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top in _DISALLOWED_SANDBOX_MODULES or top == "nodes":
                    violations.append(f"Disallowed sandbox import '{alias.name}' in {os.path.basename(code_path)}")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            top = mod.split(".")[0]
            if top in _DISALLOWED_SANDBOX_MODULES or top == "nodes":
                violations.append(f"Disallowed sandbox import 'from {mod}' in {os.path.basename(code_path)}")
        elif isinstance(node, ast.Attribute):
            if (
                isinstance(node.value, ast.Name)
                and node.value.id == "os"
                and node.attr in ("environ", "getenv", "system", "popen")
            ):
                violations.append(f"Disallowed 'os.{node.attr}' in {os.path.basename(code_path)} (pass via [env, NAME])")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "open":
                violations.append(f"Disallowed file I/O 'open()' in {os.path.basename(code_path)}")
    return violations


def _audit_code_node(node_info: Dict[str, Any]) -> Dict[str, Any]:
    """Audit a Code node and its unit test file for sandbox compliance and test quality."""
    warnings: List[str] = []
    sandbox_violations = _check_sandbox(node_info["code_path"])
    warnings.extend(sandbox_violations)

    status = node_info["status"]
    test_path = node_info["test_path"]
    test_rel = node_info["test_rel_path"]
    module = node_info["module"]
    takes_args = bool(node_info.get("variables") or node_info.get("main_args"))

    test_count = 0
    uses_keyword_calls = False
    checks_output_keys = False

    if status == "missing":
        warnings.append(f"[{module}] Missing unit test file ({test_rel}). Run 'difycult test generate --node {module}'.")
    elif status == "stub":
        test_count = 1
        warnings.append(
            f"[{module}] Test file {test_rel} is only a stub. Run 'difycult test generate --replace-stubs --node {module}'."
        )
    else:
        try:
            with open(test_path, encoding="utf-8") as f:
                src = f.read()
            tree = ast.parse(src, filename=test_path)
        except (OSError, SyntaxError) as exc:
            warnings.append(f"[{module}] Could not parse {test_rel}: {exc}")
            tree = None

        if tree is not None:
            for item in ast.walk(tree):
                if isinstance(item, ast.FunctionDef) and item.name.startswith("test_"):
                    test_count += 1
                elif isinstance(item, ast.Call):
                    if isinstance(item.func, ast.Name) and item.func.id == "main":
                        if item.keywords:
                            uses_keyword_calls = True
                elif isinstance(item, ast.Name) and item.id in ("DECLARED_OUTPUTS", "DECLARED"):
                    checks_output_keys = True
                elif isinstance(item, ast.Call) and isinstance(item.func, ast.Name) and item.func.id == "set":
                    checks_output_keys = True

            if not checks_output_keys and node_info.get("outputs"):
                declared_keys = list((node_info.get("outputs") or {}).keys())
                if declared_keys and all(k in src for k in declared_keys):
                    checks_output_keys = True

            if takes_args and not uses_keyword_calls:
                warnings.append(
                    f"[{module}] {test_rel} calls main() positionally only; use keyword args so signature drift fails loudly."
                )
            if node_info.get("outputs") and not checks_output_keys:
                warnings.append(
                    f"[{module}] {test_rel} does not assert output key completeness (set(out) == DECLARED_OUTPUTS)."
                )
            if test_count < 2:
                warnings.append(
                    f"[{module}] {test_rel} has only {test_count} test method; add boundary and error-path tests."
                )

    return {
        "node_id": node_info["node_id"],
        "title": node_info["title"],
        "module": module,
        "status": status,
        "test_count": test_count,
        "sandbox_violations": sandbox_violations,
        "uses_keyword_calls": uses_keyword_calls,
        "checks_output_keys": checks_output_keys,
        "has_boundary_or_error_tests": test_count >= 2,
        "warnings": warnings,
    }


def _classify_unit_failure(failure: Dict[str, Any]) -> Dict[str, Any]:
    """Classify a unittest failure/error into an actionable root-cause category."""
    tb = failure.get("traceback", "")
    summary = failure.get("summary", "")
    combined = f"{tb}\n{summary}"

    if re.search(r"\b(SyntaxError|IndentationError|ImportError|ModuleNotFoundError)\b", combined):
        category = "import_or_syntax_error"
        action = "Fix the syntax or import error in nodes/<module>.py or tests/test_<module>.py."
        skill = "difycult-develop"
    elif re.search(
        r"TypeError:.*(unexpected keyword argument|missing \d+ required positional argument|takes \d+ positional argument)",
        combined,
    ):
        category = "signature_mismatch"
        action = "Align def main(...) parameters in nodes/<module>.py, template.yml variables, and test call arguments, then run 'difycult lint'."
        skill = "difycult-develop"
    elif "DECLARED_OUTPUTS" in combined or "KeyError:" in combined and "out[" in combined:
        category = "contract_missing_output_key"
        action = "Ensure every return {...} path (especially early error returns) in nodes/<module>.py returns all declared outputs."
        skill = "difycult-develop"
    elif "does not match declared type" in combined:
        category = "contract_type_mismatch"
        action = "Fix the returned value type in nodes/<module>.py or update outputs type in template.yml."
        skill = "difycult-develop"
    elif failure.get("kind") == "error" and "nodes/" in tb:
        category = "runtime_exception"
        action = "Handle malformed/empty inputs defensively in nodes/<module>.py and keep a regression test for this input."
        skill = "difycult-develop"
    else:
        category = "assertion_failure"
        action = "Inspect the failing assertion: fix the bug in nodes/<module>.py, or update outdated test expectations if the spec changed."
        skill = "difycult-test"

    return {
        **failure,
        "category": category,
        "recommended_action": action,
        "handoff_skill": skill,
    }


def evaluate_unit_tests(
    workflow_dir: Optional[str] = None,
    *,
    nodes: Optional[List[str]] = None,
    strict: bool = False,
) -> Dict[str, Any]:
    """Run unit tests, audit Code node quality & sandbox rules, and cluster failures."""
    wf_dir = require_workflow_dir(workflow_dir)
    all_nodes = inspect_code_nodes(wf_dir)
    selected_nodes = match_code_nodes(all_nodes, nodes) if nodes else all_nodes

    counts = {
        "tested": sum(1 for n in selected_nodes if n["status"] == "tested"),
        "stub": sum(1 for n in selected_nodes if n["status"] == "stub"),
        "missing": sum(1 for n in selected_nodes if n["status"] == "missing"),
    }

    if nodes:
        targets = [f"tests.test_{n['module']}" for n in selected_nodes if n["status"] != "missing"]
        execution = (
            _run_unittest_json(wf_dir, targets=targets)
            if targets
            else {"tests_run": 0, "passed": 0, "failed": 0, "errors": 0, "skipped": 0, "failures": []}
        )
    else:
        execution = _run_unittest_json(wf_dir, targets=None)

    node_audits = [_audit_code_node(n) for n in selected_nodes]
    warnings: List[str] = []
    for audit in node_audits:
        warnings.extend(audit["warnings"])

    classified_failures = [_classify_unit_failure(f) for f in execution.get("failures", [])]

    cluster_map: Dict[tuple[str, str], Dict[str, Any]] = {}
    for cf in classified_failures:
        mod = str(cf.get("module") or "tests")
        ckey = (cf["category"], mod)
        if ckey not in cluster_map:
            cluster_map[ckey] = {
                "category": cf["category"],
                "module": mod,
                "count": 0,
                "test_ids": [],
                "sample_summary": cf["summary"],
                "recommended_action": cf["recommended_action"],
                "handoff_skill": cf["handoff_skill"],
            }
        cluster_map[ckey]["count"] += 1
        cluster_map[ckey]["test_ids"].append(cf["test_id"])

    failure_clusters = sorted(
        cluster_map.values(), key=lambda c: (-c["count"], c["category"], c["module"])
    )

    has_test_failures = (execution["failed"] + execution["errors"]) > 0
    if has_test_failures or (strict and warnings):
        verdict = "FAIL"
    elif warnings:
        verdict = "WARN"
    else:
        verdict = "PASS"

    return {
        "workflow_dir": wf_dir,
        "verdict": verdict,
        "execution": {
            "tests_run": execution["tests_run"],
            "passed": execution["passed"],
            "failed": execution["failed"],
            "errors": execution["errors"],
            "skipped": execution["skipped"],
        },
        "counts": counts,
        "node_audits": node_audits,
        "warnings": warnings,
        "failure_clusters": failure_clusters,
        "failures": classified_failures,
    }
