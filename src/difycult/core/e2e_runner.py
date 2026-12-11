"""Built-in E2E runner: execute e2e/testcases.json against the live Dify Workflow API.

Invoked by `difycult e2e <workflow> [args]` when the workflow does not provide a custom
`e2e/run_e2e.py`. Standard library only (plus difycult.core.config for .env loading).
"""
import argparse
import json
import mimetypes
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from typing import List, Optional

from difycult import __version__
from difycult.core.config import load_workflow_env

USER_AGENT = f"difycult-e2e/{__version__}"
MAX_LOGGED_CHARS = 4000  # per node input/output value kept in the case log


# --------------------------------------------------------------------------- HTTP

def _urlopen(req, timeout, retries=3):
    """urlopen with retry on transient gateway errors (502/503/504)."""
    for attempt in range(retries):
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code in (502, 503, 504) and attempt < retries - 1:
                time.sleep(3 * (attempt + 1))
                continue
            body = e.read().decode("utf-8", "replace")[:1000]
            raise RuntimeError(f"HTTP {e.code} from {req.full_url}: {body}") from None


def upload_file(base_url, api_key, path, user):
    boundary = f"----difycult{uuid.uuid4().hex}"
    name = os.path.basename(path)
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    with open(path, "rb") as f:
        content = f.read()
    body = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="user"\r\n\r\n{user}\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
        f"Content-Type: {mime}\r\n\r\n"
    ).encode("utf-8") + content + f"\r\n--{boundary}--\r\n".encode("utf-8")
    req = urllib.request.Request(
        f"{base_url}/files/upload",
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "User-Agent": USER_AGENT,
        },
    )
    with _urlopen(req, timeout=120) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _resolve_local(path: str, workflow_dir: str, e2e_dir: str, input_dir: str) -> str:
    for base in (input_dir, e2e_dir, workflow_dir):
        candidate = os.path.normpath(os.path.join(base, path))
        if os.path.isfile(candidate):
            return candidate
    raise FileNotFoundError(f"E2E input file not found: {path} (looked in e2e/input, e2e/, workflow dir)")


def prepare_inputs(raw_inputs, base_url, api_key, user, dry_run, workflow_dir, e2e_dir, input_dir):
    """Replace {"transfer_method": "local_file", "local_path": ...} entries with uploaded file refs."""

    def one(val):
        if isinstance(val, dict) and val.get("transfer_method") == "local_file" and val.get("local_path"):
            path = _resolve_local(val["local_path"], workflow_dir, e2e_dir, input_dir)
            file_id = f"dry-run-{uuid.uuid4().hex[:8]}" if dry_run else upload_file(base_url, api_key, path, user)["id"]
            return {"type": val.get("type", "document"), "transfer_method": "local_file", "upload_file_id": file_id}
        if isinstance(val, list):
            return [one(v) for v in val]
        return val

    return {k: one(v) for k, v in (raw_inputs or {}).items()}


def run_workflow(base_url, api_key, inputs, user, timeout):
    """Run in streaming mode (no gateway timeout on long runs) and collect node events."""
    req = urllib.request.Request(
        f"{base_url}/workflows/run",
        data=json.dumps({"inputs": inputs, "response_mode": "streaming", "user": user}).encode("utf-8"),
        method="POST",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json", "User-Agent": USER_AGENT},
    )
    run_id, finished, nodes = None, None, []
    with _urlopen(req, timeout=timeout) as resp:
        for raw in resp:
            line = raw.decode("utf-8").strip()
            if not line.startswith("data:"):
                continue
            try:
                event = json.loads(line[5:].strip())
            except json.JSONDecodeError:
                continue
            run_id = event.get("workflow_run_id") or run_id
            kind = event.get("event")
            if kind == "node_finished":
                nodes.append(event.get("data") or {})
            elif kind == "workflow_finished":
                finished = event.get("data") or {}
            elif kind == "error":
                raise RuntimeError(f"stream error: {event.get('code')} {event.get('message')}")
    if finished is None:
        raise RuntimeError("stream ended without workflow_finished")
    return run_id, finished, nodes


# --------------------------------------------------------------------------- assertions

_MISSING = object()


def get_path(obj, path):
    """Dotted lookup ("a.b.0.c"); JSON strings are parsed on the way down."""
    cur = obj
    for part in path.split("."):
        if isinstance(cur, str):
            try:
                cur = json.loads(cur)
            except (json.JSONDecodeError, TypeError):
                return _MISSING
        if isinstance(cur, dict):
            if part not in cur:
                return _MISSING
            cur = cur[part]
        elif isinstance(cur, list) and part.lstrip("-").isdigit() and -len(cur) <= int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return _MISSING
    return cur


_TYPES = {
    "string": str,
    "number": (int, float),
    "integer": int,
    "boolean": bool,
    "object": dict,
    "array": list,
    "null": type(None),
}


def check(actual, matcher):
    """Return None if `actual` satisfies `matcher`, else a reason string.

    A non-dict matcher means equality. A dict matcher may combine these operators:
      eq, ne, in, contains, not_contains, regex, gt, gte, lt, lte, len, len_gte, len_lte,
      type ("string"|"number"|"integer"|"boolean"|"object"|"array"|"null"), exists (true/false)
    """
    if not isinstance(matcher, dict) or not matcher or not set(matcher) <= set(_OPS):
        return None if actual == matcher else f"expected {matcher!r}, got {actual!r}"
    if "exists" in matcher:
        if (actual is not _MISSING) != bool(matcher["exists"]):
            return f"exists={actual is not _MISSING}, expected {matcher['exists']}"
        if actual is _MISSING:
            return None
    if actual is _MISSING:
        return "missing"
    for op, want in matcher.items():
        if op == "exists":
            continue
        try:
            ok = _OPS[op](actual, want)
        except (TypeError, ValueError, re.error) as e:
            return f"{op} {want!r}: cannot apply to {actual!r} ({e})"
        if not ok:
            return f"{op} {want!r} failed, got {_short(actual)}"
    return None


_OPS = {
    "eq": lambda a, w: a == w,
    "ne": lambda a, w: a != w,
    "in": lambda a, w: a in w,
    "contains": lambda a, w: w in a,
    "not_contains": lambda a, w: w not in a,
    "regex": lambda a, w: re.search(w, a if isinstance(a, str) else json.dumps(a, ensure_ascii=False)) is not None,
    "gt": lambda a, w: a > w,
    "gte": lambda a, w: a >= w,
    "lt": lambda a, w: a < w,
    "lte": lambda a, w: a <= w,
    "len": lambda a, w: len(a) == w,
    "len_gte": lambda a, w: len(a) >= w,
    "len_lte": lambda a, w: len(a) <= w,
    "type": lambda a, w: isinstance(a, _TYPES[w]) and not (w in ("number", "integer") and isinstance(a, bool)),
    "exists": lambda a, w: True,
}


def _short(v, n=200):
    s = json.dumps(v, ensure_ascii=False, default=str)
    return s if len(s) <= n else s[:n] + "..."


def evaluate(case, finished, nodes):
    expected = case.get("expected", {})
    failures = []
    want_status = expected.get("status", "succeeded")
    if finished.get("status") != want_status:
        failures.append(f"status: expected {want_status}, got {finished.get('status')} ({finished.get('error')})")
    outputs = finished.get("outputs") or {}
    for path, matcher in (expected.get("outputs") or {}).items():
        reason = check(get_path(outputs, path), matcher)
        if reason:
            failures.append(f"outputs.{path}: {reason}")
    ran = {n.get("title"): n.get("status") for n in nodes}
    for title in case.get("expect_nodes", []):
        if title not in ran:
            failures.append(f"node '{title}' did not run (is the deployed app the new version?)")
        elif ran[title] != "succeeded":
            failures.append(f"node '{title}' status={ran[title]}")
    for title in case.get("expect_nodes_absent", []):
        if title in ran:
            failures.append(f"node '{title}' ran but should not have")
    return failures


# --------------------------------------------------------------------------- runner

def _trim(v):
    s = json.dumps(v, ensure_ascii=False, default=str)
    return v if len(s) <= MAX_LOGGED_CHARS else s[:MAX_LOGGED_CHARS] + f"...<{len(s)} chars>"


def run_e2e(workflow_dir: str, argv: Optional[List[str]] = None) -> int:
    """Execute e2e/testcases.json for `workflow_dir` against Dify Workflow API."""
    workflow_dir = os.path.abspath(workflow_dir)
    workflow_name = os.path.basename(workflow_dir)
    workflows_dir = os.path.dirname(workflow_dir)
    e2e_dir = os.path.join(workflow_dir, "e2e")
    input_dir = os.path.join(e2e_dir, "input")
    output_dir = os.path.join(e2e_dir, "output")

    load_workflow_env(workflow_name, workflows_dir=workflows_dir)

    ap = argparse.ArgumentParser(
        prog="difycult e2e",
        description="Run E2E test cases against the Dify Workflow API.",
    )
    ap.add_argument("--case", action="append", help="case_id to run (repeatable); default all")
    ap.add_argument("--testcases", default=os.path.join(e2e_dir, "testcases.json"))
    ap.add_argument("--dry-run", action="store_true", help="validate cases and input files without calling Dify")
    ap.add_argument("--timeout", type=int, default=600, help="socket timeout in seconds (default 600)")
    ap.add_argument("--user", default="difycult-e2e")
    args = ap.parse_args(argv or [])

    if not os.path.isfile(args.testcases):
        print(f"[ERROR] testcases file not found: {args.testcases}")
        return 2

    with open(args.testcases, encoding="utf-8") as f:
        suite = json.load(f)
    cases = suite.get("cases", [])
    if args.case:
        cases = [c for c in cases if c.get("case_id") in set(args.case)]
        unknown = set(args.case) - {c.get("case_id") for c in cases}
        if unknown:
            print(f"[ERROR] unknown case_id(s): {sorted(unknown)}")
            return 2
    if not cases:
        print("[ERROR] no test cases to run")
        return 2
    ids = [c.get("case_id") for c in cases]
    if len(ids) != len(set(ids)) or None in ids:
        print("[ERROR] every case needs a unique case_id")
        return 2

    base_url = os.environ.get("DIFY_BASE_URL", "https://api.dify.ai/v1").rstrip("/")
    api_key = os.environ.get("DIFY_WORKFLOW_API_KEY", "").strip()
    if not api_key and not args.dry_run:
        print("[ERROR] DIFY_WORKFLOW_API_KEY is not set (workflow .env)")
        return 2

    run_dir = os.path.join(output_dir, "run_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
    if not args.dry_run:
        os.makedirs(run_dir, exist_ok=True)

    results = []
    for case in cases:
        cid = case["case_id"]
        started = time.time()
        record = {"case_id": cid, "description": case.get("description", "")}
        try:
            inputs = prepare_inputs(
                case.get("inputs"),
                base_url,
                api_key,
                args.user,
                args.dry_run,
                workflow_dir,
                e2e_dir,
                input_dir,
            )
            if args.dry_run:
                print(f"[DRY ] {cid}: inputs OK ({', '.join(inputs) or 'none'})")
                results.append({**record, "passed": True, "dry_run": True})
                continue
            run_id, finished, nodes = run_workflow(base_url, api_key, inputs, args.user, args.timeout)
            failures = evaluate(case, finished, nodes)
            record.update(
                passed=not failures,
                failures=failures,
                workflow_run_id=run_id,
                status=finished.get("status"),
                error=finished.get("error"),
                elapsed_time=finished.get("elapsed_time"),
                outputs=finished.get("outputs"),
            )
            detail = {
                **record,
                "request_inputs": inputs,
                "node_executions": [
                    {
                        "title": n.get("title"),
                        "node_id": n.get("node_id"),
                        "node_type": n.get("node_type"),
                        "status": n.get("status"),
                        "elapsed_time": n.get("elapsed_time"),
                        "error": n.get("error"),
                        "inputs": _trim(n.get("inputs")),
                        "outputs": _trim(n.get("outputs")),
                    }
                    for n in nodes
                ],
            }
            with open(os.path.join(run_dir, f"{cid}.json"), "w", encoding="utf-8") as f:
                json.dump(detail, f, ensure_ascii=False, indent=2, default=str)
        except Exception as e:  # keep going; one broken case must not hide the others
            record.update(passed=False, failures=[f"{type(e).__name__}: {e}"])
        results.append(record)
        mark = "PASS" if record["passed"] else "FAIL"
        print(f"[{mark}] {cid} ({time.time() - started:.1f}s) {record.get('description', '')}")
        for msg in record.get("failures", []):
            print(f"       - {msg}")

    passed = sum(r["passed"] for r in results)
    print(f"\n{passed}/{len(results)} passed" + ("" if args.dry_run else f"  ->  {run_dir}"))
    if not args.dry_run:
        report = {
            "workflow": suite.get("workflow"),
            "base_url": base_url,
            "executed_at": datetime.now().isoformat(timespec="seconds"),
            "passed": passed,
            "total": len(results),
            "results": results,
        }
        with open(os.path.join(run_dir, "report.json"), "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2, default=str)
    return 0 if passed == len(results) else 1
