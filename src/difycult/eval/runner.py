"""E2E evaluation runner and report comparison helpers."""
import json
import os
import subprocess
import sys
from typing import Any, Dict, List, Optional

from difycult.core.config import require_workflow_dir
from difycult.core.e2e_runner import run_e2e


def run_e2e_tests(
    extra_args: Optional[List[str]] = None,
    workflow_dir: Optional[str] = None,
    local: bool = False,
) -> int:
    """Execute custom e2e/run_e2e.py if present, otherwise use the built-in E2E runner.

    A local run always uses the built-in runner, because a custom script calls Dify itself.
    """
    wf_dir = require_workflow_dir(workflow_dir)
    if local:
        from difycult.eval.local_runner import LocalBackend

        return run_e2e(wf_dir, argv=extra_args or [], local_backend=LocalBackend)

    e2e_script = os.path.join(wf_dir, "e2e", "run_e2e.py")
    if os.path.isfile(e2e_script):
        cmd = [sys.executable, e2e_script] + (extra_args or [])
        res = subprocess.run(cmd, cwd=wf_dir)
        return res.returncode

    return run_e2e(wf_dir, argv=extra_args or [])


def _load_report(path: str) -> Dict[str, Any]:
    abs_path = os.path.abspath(path)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"Evaluation report not found: {abs_path}")
    with open(abs_path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise ValueError(f"Invalid report JSON (expected object with 'results' list): {abs_path}")
    return data


def _pass_rate(passed: int, total: int) -> float:
    return round((passed / total) * 100.0, 2) if total > 0 else 0.0


def compare_reports(baseline_path: str, candidate_path: str) -> Dict[str, Any]:
    """Compare two E2E ``report.json`` files and identify regressions, fixes, and deltas."""
    base_doc = _load_report(baseline_path)
    cand_doc = _load_report(candidate_path)

    base_cases = {
        str(r["case_id"]): r for r in base_doc["results"] if isinstance(r, dict) and "case_id" in r
    }
    cand_cases = {
        str(r["case_id"]): r for r in cand_doc["results"] if isinstance(r, dict) and "case_id" in r
    }

    base_passed = sum(1 for r in base_cases.values() if r.get("passed"))
    base_total = len(base_cases)
    cand_passed = sum(1 for r in cand_cases.values() if r.get("passed"))
    cand_total = len(cand_cases)

    base_rate = _pass_rate(base_passed, base_total)
    cand_rate = _pass_rate(cand_passed, cand_total)

    regressions: List[str] = []
    fixes: List[str] = []
    added: List[str] = []
    removed: List[str] = []
    cases: List[Dict[str, Any]] = []

    all_ids = sorted(set(base_cases) | set(cand_cases))
    for cid in all_ids:
        b = base_cases.get(cid)
        c = cand_cases.get(cid)
        if b is None and c is not None:
            added.append(cid)
            cases.append(
                {
                    "case_id": cid,
                    "baseline_passed": None,
                    "candidate_passed": bool(c.get("passed")),
                    "change": "added",
                    "elapsed_delta": None,
                }
            )
            continue
        if c is None and b is not None:
            removed.append(cid)
            cases.append(
                {
                    "case_id": cid,
                    "baseline_passed": bool(b.get("passed")),
                    "candidate_passed": None,
                    "change": "removed",
                    "elapsed_delta": None,
                }
            )
            continue

        assert b is not None and c is not None
        b_ok = bool(b.get("passed"))
        c_ok = bool(c.get("passed"))
        if b_ok and not c_ok:
            change = "regression"
            regressions.append(cid)
        elif not b_ok and c_ok:
            change = "fixed"
            fixes.append(cid)
        else:
            change = "unchanged"

        b_elapsed = b.get("elapsed_time")
        c_elapsed = c.get("elapsed_time")
        elapsed_delta: Optional[float] = None
        if isinstance(b_elapsed, (int, float)) and isinstance(c_elapsed, (int, float)):
            elapsed_delta = round(float(c_elapsed) - float(b_elapsed), 3)

        cases.append(
            {
                "case_id": cid,
                "baseline_passed": b_ok,
                "candidate_passed": c_ok,
                "change": change,
                "elapsed_delta": elapsed_delta,
                "candidate_failures": c.get("failures", []) if not c_ok else [],
            }
        )

    return {
        "baseline": {
            "path": os.path.abspath(baseline_path),
            "workflow": base_doc.get("workflow"),
            "executed_at": base_doc.get("executed_at"),
            "passed": base_passed,
            "total": base_total,
            "pass_rate": base_rate,
        },
        "candidate": {
            "path": os.path.abspath(candidate_path),
            "workflow": cand_doc.get("workflow"),
            "executed_at": cand_doc.get("executed_at"),
            "passed": cand_passed,
            "total": cand_total,
            "pass_rate": cand_rate,
        },
        "pass_rate_delta": round(cand_rate - base_rate, 2),
        "regressions": regressions,
        "fixes": fixes,
        "added": added,
        "removed": removed,
        "cases": cases,
    }
