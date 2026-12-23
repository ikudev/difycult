"""Built-in E2E runner: execute e2e/testcases.json against the Dify Workflow or Chatflow API.

Invoked by `difycult e2e run [args]` when the workflow does not provide a custom
`e2e/run_e2e.py`. Standard library + PyYAML + difycult.core.config only.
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
from typing import Any, Callable, List, Optional

import yaml

from difycult import __version__
from difycult.core.config import CHAT_API_MODES, load_workflow_env, normalize_app_mode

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


def _prepare_value(val, base_url, api_key, user, dry_run, workflow_dir, e2e_dir, input_dir):
    if isinstance(val, dict) and val.get("transfer_method") == "local_file" and val.get("local_path"):
        path = _resolve_local(val["local_path"], workflow_dir, e2e_dir, input_dir)
        file_id = f"dry-run-{uuid.uuid4().hex[:8]}" if dry_run else upload_file(base_url, api_key, path, user)["id"]
        return {"type": val.get("type", "document"), "transfer_method": "local_file", "upload_file_id": file_id}
    if isinstance(val, list):
        return [
            _prepare_value(v, base_url, api_key, user, dry_run, workflow_dir, e2e_dir, input_dir)
            for v in val
        ]
    return val


def prepare_inputs(raw_inputs, base_url, api_key, user, dry_run, workflow_dir, e2e_dir, input_dir):
    """Replace {"transfer_method": "local_file", "local_path": ...} entries with uploaded file refs."""
    return {
        k: _prepare_value(v, base_url, api_key, user, dry_run, workflow_dir, e2e_dir, input_dir)
        for k, v in (raw_inputs or {}).items()
    }


def prepare_files(raw_files, base_url, api_key, user, dry_run, workflow_dir, e2e_dir, input_dir):
    """Upload or dry-run validate a list of top-level Chatflow/message `files` entries."""
    if not raw_files:
        return []
    return _prepare_value(list(raw_files), base_url, api_key, user, dry_run, workflow_dir, e2e_dir, input_dir)


def _detect_app_mode(suite: dict, workflow_dir: str) -> str:
    explicit = suite.get("app_mode") or suite.get("mode")
    if explicit:
        try:
            return normalize_app_mode(str(explicit))
        except ValueError:
            pass
    for fname in ("template.yml", "workflow.t.yml"):
        cand = os.path.join(workflow_dir, fname)
        if os.path.isfile(cand):
            try:
                with open(cand, encoding="utf-8") as f:
                    doc = yaml.safe_load(f) or {}
                if isinstance(doc, dict):
                    mode = (doc.get("app") or {}).get("mode")
                    if mode:
                        try:
                            return normalize_app_mode(str(mode))
                        except ValueError:
                            return str(mode).strip().lower()
            except Exception:
                pass
            break
    return "workflow"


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


def run_chatflow_turn(
    base_url,
    api_key,
    query: str,
    inputs: dict,
    user: str,
    timeout: int,
    conversation_id: str = "",
    files: Optional[list] = None,
):
    """Execute one Chatflow / Chatbot / Agent turn via `POST /v1/chat-messages` in streaming mode."""
    payload = {
        "query": query,
        "inputs": inputs or {},
        "response_mode": "streaming",
        "user": user,
        "conversation_id": conversation_id or "",
    }
    if files:
        payload["files"] = files

    req = urllib.request.Request(
        f"{base_url}/chat-messages",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json", "User-Agent": USER_AGENT},
    )
    conv_id = conversation_id or ""
    msg_id = None
    run_id = None
    finished = None
    nodes = []
    answer_chunks: list[str] = []
    agent_thoughts: list[dict] = []
    tools_used: list[str] = []
    seen_tools: set[str] = set()
    saw_message_end = False
    started = time.time()

    with _urlopen(req, timeout=timeout) as resp:
        for raw in resp:
            line = raw.decode("utf-8").strip()
            if not line.startswith("data:"):
                continue
            try:
                event = json.loads(line[5:].strip())
            except json.JSONDecodeError:
                continue
            conv_id = event.get("conversation_id") or conv_id
            msg_id = event.get("message_id") or event.get("id") or msg_id
            run_id = event.get("workflow_run_id") or run_id
            kind = event.get("event")
            if kind in ("message", "agent_message"):
                answer_chunks.append(str(event.get("answer") or ""))
            elif kind == "message_replace":
                answer_chunks = [str(event.get("answer") or "")]
            elif kind == "agent_thought":
                agent_thoughts.append(event)
                raw_tool = str(event.get("tool") or "")
                for part in raw_tool.split(";"):
                    tname = part.strip()
                    if tname and tname not in seen_tools:
                        seen_tools.add(tname)
                        tools_used.append(tname)
            elif kind == "message_end":
                saw_message_end = True
            elif kind == "node_finished":
                nodes.append(event.get("data") or {})
            elif kind == "workflow_finished":
                finished = event.get("data") or {}
            elif kind == "error":
                raise RuntimeError(f"stream error: {event.get('code')} {event.get('message')}")

    full_answer = "".join(answer_chunks)
    if finished is None:
        if answer_chunks or msg_id or saw_message_end:
            finished = {"status": "succeeded", "elapsed_time": round(time.time() - started, 4), "outputs": {}}
        else:
            raise RuntimeError("stream ended without workflow_finished or message")

    finished = dict(finished)
    outputs = dict(finished.get("outputs") or {})
    outputs.setdefault("answer", full_answer)
    finished["outputs"] = outputs
    finished["answer"] = full_answer
    if agent_thoughts:
        finished["agent_thoughts"] = agent_thoughts
    if tools_used:
        finished["tools_used"] = tools_used
    return conv_id, msg_id, run_id, finished, nodes


run_chat_turn = run_chatflow_turn


def run_completion(
    base_url,
    api_key,
    inputs: dict,
    user: str,
    timeout: int,
    files: Optional[list] = None,
):
    """Execute one Completion request via `POST /v1/completion-messages` in streaming mode."""
    payload: dict = {
        "inputs": inputs or {},
        "response_mode": "streaming",
        "user": user,
    }
    if files:
        payload["files"] = files

    req = urllib.request.Request(
        f"{base_url}/completion-messages",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json", "User-Agent": USER_AGENT},
    )
    msg_id = None
    answer_chunks: list[str] = []
    saw_message_end = False
    metadata = None
    started = time.time()

    with _urlopen(req, timeout=timeout) as resp:
        for raw in resp:
            line = raw.decode("utf-8").strip()
            if not line.startswith("data:"):
                continue
            try:
                event = json.loads(line[5:].strip())
            except json.JSONDecodeError:
                continue
            msg_id = event.get("message_id") or event.get("id") or msg_id
            kind = event.get("event")
            if kind == "message":
                answer_chunks.append(str(event.get("answer") or ""))
            elif kind == "message_replace":
                answer_chunks = [str(event.get("answer") or "")]
            elif kind == "message_end":
                saw_message_end = True
                if isinstance(event.get("metadata"), dict):
                    metadata = event.get("metadata")
            elif kind == "error":
                raise RuntimeError(f"stream error: {event.get('code')} {event.get('message')}")

    full_answer = "".join(answer_chunks)
    if not (saw_message_end or answer_chunks or msg_id):
        raise RuntimeError("stream ended without message or message_end")

    finished = {
        "status": "succeeded",
        "answer": full_answer,
        "outputs": {"answer": full_answer},
        "metadata": metadata,
        "elapsed_time": round(time.time() - started, 4),
    }
    return msg_id, finished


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


def evaluate(case, finished, nodes, local=False):
    expected = case.get("expected", {})
    failures = []
    want_status = expected.get("status", "succeeded")
    if finished.get("status") != want_status:
        failures.append(f"status: expected {want_status}, got {finished.get('status')} ({finished.get('error')})")
    if "answer" in expected:
        actual_answer = (
            finished["answer"]
            if "answer" in finished
            else (finished.get("outputs") or {}).get("answer", _MISSING)
        )
        ans_reason = check(actual_answer, expected["answer"])
        if ans_reason:
            failures.append(f"answer: {ans_reason}")
    outputs = finished.get("outputs") or {}
    for path, matcher in (expected.get("outputs") or {}).items():
        reason = check(get_path(outputs, path), matcher)
        if reason:
            failures.append(f"outputs.{path}: {reason}")
    ran = {n.get("title"): n.get("status") for n in nodes}
    for title in case.get("expect_nodes", []):
        if title not in ran:
            hint = "" if local else " (is the deployed app the new version?)"
            failures.append(f"node '{title}' did not run{hint}")
        elif ran[title] != "succeeded":
            failures.append(f"node '{title}' status={ran[title]}")
    for title in case.get("expect_nodes_absent", []):
        if title in ran:
            failures.append(f"node '{title}' ran but should not have")
    failures.extend(finished.get("mock_errors") or [])
    used_tools = set(finished.get("tools_used") or [])
    for tool_name in case.get("expect_tools", []):
        if tool_name not in used_tools:
            failures.append(f"tool '{tool_name}' was not called")
    for tool_name in case.get("expect_tools_absent", []):
        if tool_name in used_tools:
            failures.append(f"tool '{tool_name}' was called but should not have")
    return failures


# --------------------------------------------------------------------------- runner

def _trim(v):
    s = json.dumps(v, ensure_ascii=False, default=str)
    return v if len(s) <= MAX_LOGGED_CHARS else s[:MAX_LOGGED_CHARS] + f"...<{len(s)} chars>"


def _trim_node_executions(nodes: list, *, turn: Optional[int] = None) -> list:
    out = []
    for n in nodes:
        entry = {
            "title": n.get("title"),
            "node_id": n.get("node_id"),
            "node_type": n.get("node_type"),
            "status": n.get("status"),
            "elapsed_time": n.get("elapsed_time"),
            "error": n.get("error"),
            "inputs": _trim(n.get("inputs")),
            "outputs": _trim(n.get("outputs")),
        }
        if turn is not None:
            entry["turn"] = turn
        out.append(entry)
    return out


def _normalize_chatflow_turns(case: dict) -> tuple[list[dict], bool]:
    base_inputs = case.get("inputs") if isinstance(case.get("inputs"), dict) else {}
    if "turns" in case:
        raw_turns = case["turns"]
        if not isinstance(raw_turns, list) or not raw_turns:
            raise ValueError("Chatflow case 'turns' must be a non-empty list")
        normalized = []
        last_idx = len(raw_turns) - 1
        for idx, t in enumerate(raw_turns):
            if not isinstance(t, dict) or not isinstance(t.get("query"), str):
                raise ValueError(f"Chatflow turn {idx + 1} must be an object with a string 'query'")
            merged_inputs = {**base_inputs, **(t.get("inputs") or {})}
            turn_obj = {
                "query": t["query"],
                "inputs": merged_inputs,
                "mocks": {**(case.get("mocks") or {}), **(t.get("mocks") or {})},
                "files": t.get("files") if "files" in t else (case.get("files") if idx == 0 else None),
                "expected": t.get("expected") if "expected" in t else (case.get("expected", {}) if idx == last_idx else {}),
                "expect_nodes": t.get("expect_nodes") if "expect_nodes" in t else (case.get("expect_nodes", []) if idx == last_idx else []),
                "expect_nodes_absent": (
                    t.get("expect_nodes_absent")
                    if "expect_nodes_absent" in t
                    else (case.get("expect_nodes_absent", []) if idx == last_idx else [])
                ),
                "expect_tools": (
                    t.get("expect_tools")
                    if "expect_tools" in t
                    else (case.get("expect_tools", []) if idx == last_idx else [])
                ),
                "expect_tools_absent": (
                    t.get("expect_tools_absent")
                    if "expect_tools_absent" in t
                    else (case.get("expect_tools_absent", []) if idx == last_idx else [])
                ),
            }
            normalized.append(turn_obj)
        return normalized, True

    if not isinstance(case.get("query"), str):
        raise ValueError("Chatflow/Chat/Agent case requires a string 'query' or non-empty 'turns' list")
    return [
        {
            "query": case["query"],
            "inputs": dict(base_inputs),
            "mocks": dict(case.get("mocks") or {}),
            "files": case.get("files"),
            "expected": case.get("expected", {}),
            "expect_nodes": case.get("expect_nodes", []),
            "expect_nodes_absent": case.get("expect_nodes_absent", []),
            "expect_tools": case.get("expect_tools", []),
            "expect_tools_absent": case.get("expect_tools_absent", []),
        }
    ], False


def run_e2e(
    workflow_dir: str,
    argv: Optional[List[str]] = None,
    local_backend: Optional[Callable[[str], Any]] = None,
) -> int:
    """Execute e2e/testcases.json for `workflow_dir` against Dify Workflow or Chatflow API.

    `local_backend` builds an in-process replacement for the API from the workflow directory
    (`difycult.eval.local_runner.LocalBackend`). It is passed in so core stays free of its imports.
    """
    workflow_dir = os.path.abspath(workflow_dir)
    e2e_dir = os.path.join(workflow_dir, "e2e")
    input_dir = os.path.join(e2e_dir, "input")
    output_dir = os.path.join(e2e_dir, "output")

    load_workflow_env(workflow_dir)

    ap = argparse.ArgumentParser(
        prog="difycult e2e run",
        description="Run E2E test cases against the Dify Workflow or Chatflow API.",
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

    app_mode = _detect_app_mode(suite, workflow_dir)
    is_chat_api = app_mode in CHAT_API_MODES
    is_completion = app_mode == "completion"

    base_url = os.environ.get("DIFY_BASE_URL", "https://api.dify.ai/v1").rstrip("/")
    mode_key_var = {
        "advanced-chat": "DIFY_CHATFLOW_API_KEY",
        "chat": "DIFY_CHAT_API_KEY",
        "agent-chat": "DIFY_AGENT_API_KEY",
        "completion": "DIFY_COMPLETION_API_KEY",
    }.get(app_mode)
    candidate_keys = [
        k
        for k in (
            mode_key_var,
            "DIFY_WORKFLOW_API_KEY",
            "DIFY_CHATFLOW_API_KEY",
            "DIFY_CHAT_API_KEY",
            "DIFY_AGENT_API_KEY",
            "DIFY_COMPLETION_API_KEY",
            "DIFY_APP_API_KEY",
        )
        if k
    ]
    api_key = ""
    for k in candidate_keys:
        val = (os.environ.get(k) or "").strip()
        if val:
            api_key = val
            break
    local = None
    if local_backend is not None:
        try:
            local = local_backend(workflow_dir)
        except (OSError, ValueError) as e:
            print(f"[ERROR] {e}")
            return 2
        base_url = local.label
        if local.http_nodes and not args.dry_run:
            print(f"[WARN] HTTP Request nodes send real requests: {', '.join(local.http_nodes)}")
    suite_mocks = suite.get("mocks") or {}

    if local is None and not api_key and not args.dry_run:
        print(
            "[ERROR] App API key is not set (checked "
            f"{', '.join(dict.fromkeys(candidate_keys))} in .env / shell)"
        )
        return 2

    run_dir = os.path.join(output_dir, "run_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
    if not args.dry_run:
        os.makedirs(run_dir, exist_ok=True)

    results = []
    skipped = []
    for case in cases:
        cid = case["case_id"]
        skip_reason = local.skip_reason(case) if local else None
        if skip_reason:
            skipped.append({"case_id": cid, "reason": skip_reason})
            print(f"[SKIP] {cid}: {skip_reason}")
            continue
        started = time.time()
        record = {"case_id": cid, "description": case.get("description", "")}
        try:
            if is_chat_api:
                turns, is_multi_turn = _normalize_chatflow_turns(case)
                prepared_turns = [
                    (
                        t,
                        prepare_inputs(
                            t.get("inputs"),
                            base_url,
                            api_key,
                            args.user,
                            args.dry_run,
                            workflow_dir,
                            e2e_dir,
                            input_dir,
                        ),
                        prepare_files(
                            t.get("files"),
                            base_url,
                            api_key,
                            args.user,
                            args.dry_run,
                            workflow_dir,
                            e2e_dir,
                            input_dir,
                        ),
                    )
                    for t in turns
                ]
                if args.dry_run:
                    keys_summary = ", ".join(prepared_turns[0][1]) or "none"
                    print(f"[DRY ] {cid}: inputs OK ({len(turns)} turn(s), inputs={keys_summary})")
                    results.append({**record, "passed": True, "dry_run": True, "turns": len(turns)})
                    continue

                conv_id = str(case.get("conversation_id") or "")
                all_failures: list[str] = []
                all_node_execs: list[dict] = []
                all_thoughts: list[dict] = []
                all_tools: list[str] = []
                turn_details: list[dict] = []
                total_elapsed = 0.0
                last_msg_id = None
                last_run_id = None
                last_finished: dict = {}

                for idx, (turn, t_inputs, t_files) in enumerate(prepared_turns, 1):
                    if local:
                        ret_conv_id, msg_id, run_id, finished, nodes = local.run_chat_turn(
                            turn["query"],
                            t_inputs,
                            {**suite_mocks, **turn["mocks"]},
                            args.user,
                            args.timeout,
                            conversation_id=conv_id,
                        )
                    else:
                        ret_conv_id, msg_id, run_id, finished, nodes = run_chat_turn(
                            base_url,
                            api_key,
                            turn["query"],
                            t_inputs,
                            args.user,
                            args.timeout,
                            conversation_id=conv_id,
                            files=t_files,
                        )
                    if ret_conv_id:
                        conv_id = ret_conv_id
                    last_msg_id = msg_id
                    last_run_id = run_id
                    last_finished = finished
                    if isinstance(finished.get("elapsed_time"), (int, float)):
                        total_elapsed += float(finished["elapsed_time"])

                    t_failures = evaluate(turn, finished, nodes, local=local is not None)
                    if is_multi_turn:
                        all_failures.extend(f"[turn {idx}] {msg}" for msg in t_failures)
                    else:
                        all_failures.extend(t_failures)

                    t_execs = _trim_node_executions(nodes, turn=idx if is_multi_turn else None)
                    all_node_execs.extend(t_execs)
                    for th in finished.get("agent_thoughts") or []:
                        all_thoughts.append({"turn": idx, **th} if is_multi_turn else th)
                    for tl in finished.get("tools_used") or []:
                        if tl not in all_tools:
                            all_tools.append(tl)
                    turn_entry = {
                        "turn": idx,
                        "query": turn["query"],
                        "request_inputs": t_inputs,
                        "conversation_id": conv_id,
                        "message_id": msg_id,
                        "workflow_run_id": run_id,
                        "status": finished.get("status"),
                        "error": finished.get("error"),
                        "elapsed_time": finished.get("elapsed_time"),
                        "answer": finished.get("answer"),
                        "outputs": finished.get("outputs"),
                        "passed": not t_failures,
                        "failures": t_failures,
                    }
                    if finished.get("tools_used"):
                        turn_entry["tools_used"] = finished["tools_used"]
                    turn_details.append(turn_entry)

                record.update(
                    passed=not all_failures,
                    failures=all_failures,
                    conversation_id=conv_id,
                    message_id=last_msg_id,
                    workflow_run_id=last_run_id,
                    status=last_finished.get("status"),
                    error=last_finished.get("error"),
                    elapsed_time=round(total_elapsed, 4) if total_elapsed else last_finished.get("elapsed_time"),
                    answer=last_finished.get("answer"),
                    outputs=last_finished.get("outputs"),
                )
                if all_tools:
                    record["tools_used"] = all_tools
                detail = {
                    **record,
                    "turns": turn_details,
                    "node_executions": all_node_execs,
                }
                if all_thoughts:
                    detail["agent_thoughts"] = all_thoughts
                with open(os.path.join(run_dir, f"{cid}.json"), "w", encoding="utf-8") as f:
                    json.dump(detail, f, ensure_ascii=False, indent=2, default=str)
            elif is_completion:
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
                c_files = prepare_files(
                    case.get("files"),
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
                msg_id, finished = run_completion(
                    base_url,
                    api_key,
                    inputs,
                    args.user,
                    args.timeout,
                    files=c_files,
                )
                failures = evaluate(case, finished, [])
                record.update(
                    passed=not failures,
                    failures=failures,
                    message_id=msg_id,
                    status=finished.get("status"),
                    error=finished.get("error"),
                    elapsed_time=finished.get("elapsed_time"),
                    answer=finished.get("answer"),
                    outputs=finished.get("outputs"),
                )
                detail = {
                    **record,
                    "request_inputs": inputs,
                    "node_executions": [],
                }
                with open(os.path.join(run_dir, f"{cid}.json"), "w", encoding="utf-8") as f:
                    json.dump(detail, f, ensure_ascii=False, indent=2, default=str)
            else:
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
                if local:
                    case_mocks = {**suite_mocks, **(case.get("mocks") or {})}
                    run_id, finished, nodes = local.run_workflow(inputs, case_mocks, args.user, args.timeout)
                else:
                    run_id, finished, nodes = run_workflow(base_url, api_key, inputs, args.user, args.timeout)
                failures = evaluate(case, finished, nodes, local=local is not None)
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
                    "node_executions": _trim_node_executions(nodes),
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
    skipped_note = f", {len(skipped)} skipped" if skipped else ""
    print(f"\n{passed}/{len(results)} passed{skipped_note}" + ("" if args.dry_run else f"  ->  {run_dir}"))
    if not args.dry_run:
        report = {
            "workflow": suite.get("workflow"),
            "app_mode": app_mode,
            "base_url": base_url,
            "executed_at": datetime.now().isoformat(timespec="seconds"),
            "passed": passed,
            "total": len(results),
            "results": results,
        }
        if local:
            report["runner"] = "local"
            report["skipped"] = skipped
        with open(os.path.join(run_dir, "report.json"), "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2, default=str)
    if not results:
        print("[ERROR] every selected case was skipped")
        return 2
    return 0 if passed == len(results) else 1
