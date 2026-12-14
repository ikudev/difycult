"""Generate starter E2E test cases (e2e/testcases.json) and input fixtures from template.yml."""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional

import yaml

from difycult.core.config import (
    CHAT_API_MODES,
    extract_user_input_form_vars,
    get_workflow_name,
    is_model_config_dsl,
    require_workflow_dir,
)
from difycult.test.runner import find_template_file

# Minimal valid 1x1 transparent PNG (67 bytes)
_MINIMAL_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\rIDATx\x9cc`\x00\x00"
    b"\x00\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
)

# Minimal valid single-page PDF
_MINIMAL_PDF = (
    b"%PDF-1.4\n"
    b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
    b"2 0 obj<</Type/Pages/Count 1/Kids[3 0 R]>>endobj\n"
    b"3 0 obj<</Type/Page/MediaBox[0 0 200 200]/Parent 2 0 R>>endobj\n"
    b"xref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n"
    b"0000000052 00000 n \n0000000101 00000 n \n"
    b"trailer<</Size 4/Root 1 0 R>>\nstartxref\n169\n%%EOF\n"
)


def _safe_slug(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_]+", "_", name).strip("_").lower()
    return s or "input"


def _pick_file_type(var: Dict[str, Any]) -> str:
    allowed = var.get("allowed_file_types") or []
    for candidate in allowed:
        c = str(candidate).strip().lower()
        if c in ("document", "image", "audio", "video", "custom"):
            return c
    return "document"


def _pick_fixture_spec(var: Dict[str, Any]) -> tuple[str, bytes, str]:
    """Return (filename, bytes_content, dify_file_type) for a file/file-list Start variable."""
    var_name = _safe_slug(str(var.get("variable") or "file"))
    file_type = _pick_file_type(var)
    exts = [str(e).strip().lower() for e in (var.get("allowed_file_extensions") or []) if e]

    if file_type == "image" or any(e in (".png", "png") for e in exts):
        return f"sample_{var_name}.png", _MINIMAL_PNG, "image"
    if ".pdf" in exts or "pdf" in exts:
        return f"sample_{var_name}.pdf", _MINIMAL_PDF, "document"
    if ".json" in exts or "json" in exts:
        return f"sample_{var_name}.json", b'{"sample": true}\n', file_type
    if ".csv" in exts or "csv" in exts:
        return f"sample_{var_name}.csv", b"id,name\n1,sample\n", file_type
    if ".md" in exts or "md" in exts:
        return f"sample_{var_name}.md", b"# Sample\n\nSample markdown input.\n", file_type
    return f"sample_{var_name}.txt", b"Sample document text for E2E testing.\n", file_type


def _truncate_for_max(text: str, max_length: Any) -> str:
    if isinstance(max_length, int) and max_length > 0:
        return text[:max_length]
    return text


def _sample_start_value(var: Dict[str, Any], fixture_map: Dict[str, Dict[str, str]]) -> Any:
    name = str(var.get("variable") or "")
    vtype = str(var.get("type") or "text-input").strip().lower()
    default = var.get("default")
    max_len = var.get("max_length")

    if vtype in ("file", "file-list"):
        ref = dict(fixture_map[name])
        return [ref] if vtype == "file-list" else ref
    if vtype == "select":
        options = var.get("options") or []
        if options:
            return options[0]
        return default if default not in (None, "") else "option_1"
    if vtype == "number":
        return default if isinstance(default, (int, float)) else 1
    if vtype == "checkbox":
        return bool(default) if isinstance(default, bool) else True
    if vtype == "json":
        return default if default not in (None, "") else '{"sample": true}'
    if default not in (None, ""):
        return _truncate_for_max(str(default), max_len)
    return _truncate_for_max(f"Sample {name or 'input'}", max_len)


def _minimal_start_value(var: Dict[str, Any], fixture_map: Dict[str, Dict[str, str]]) -> Any:
    name = str(var.get("variable") or "")
    vtype = str(var.get("type") or "text-input").strip().lower()
    if vtype in ("file", "file-list"):
        ref = dict(fixture_map[name])
        return [ref] if vtype == "file-list" else ref
    if vtype == "select":
        options = var.get("options") or []
        return options[-1] if options else "option_1"
    if vtype == "number":
        return 0
    if vtype == "checkbox":
        return False
    if vtype == "json":
        return "{}"
    return "x"


def _output_matcher_for_type(value_type: str) -> Dict[str, Any]:
    t = (value_type or "string").strip().lower()
    if t == "string":
        return {"type": "string", "exists": True}
    if t in ("number", "integer"):
        return {"type": t, "exists": True}
    if t == "boolean":
        return {"type": "boolean", "exists": True}
    if t == "object":
        return {"type": "object", "exists": True}
    if t.startswith("array"):
        return {"type": "array", "exists": True}
    return {"exists": True}


def _build_expected_outputs(end_nodes: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not end_nodes:
        return {}
    first_end = end_nodes[0]
    outputs = (first_end.get("data") or {}).get("outputs") or []
    matchers: Dict[str, Any] = {}
    for item in outputs:
        if not isinstance(item, dict) or not item.get("variable"):
            continue
        var_name = str(item["variable"])
        vtype = str(item.get("value_type") or "string")
        matchers[var_name] = _output_matcher_for_type(vtype)
    return matchers


def _inspect_workflow_contract(wf_dir: str) -> Dict[str, Any]:
    template_path = find_template_file(wf_dir)
    with open(template_path, encoding="utf-8") as f:
        dsl = yaml.safe_load(f) or {}

    app_block = dsl.get("app") or {}
    app_name = app_block.get("name") or get_workflow_name(wf_dir)
    app_mode = str(app_block.get("mode") or "workflow").strip().lower()

    if is_model_config_dsl(dsl) and isinstance(dsl.get("model_config"), dict):
        mc = dsl["model_config"]
        start_vars = extract_user_input_form_vars(mc)
        agent_cfg = mc.get("agent_mode") if isinstance(mc.get("agent_mode"), dict) else {}
        agent_tools: List[str] = []
        if app_mode == "agent-chat" and agent_cfg.get("enabled"):
            for t in agent_cfg.get("tools") or []:
                if isinstance(t, dict) and t.get("enabled", True) and t.get("tool_name"):
                    agent_tools.append(str(t["tool_name"]))
        file_upload_enabled = bool((mc.get("file_upload") or {}).get("enabled"))
        return {
            "workflow_name": str(app_name),
            "app_mode": app_mode,
            "is_chatflow": False,
            "is_model_config": True,
            "is_chat_api": app_mode in CHAT_API_MODES,
            "start_vars": start_vars,
            "end_nodes": [],
            "answer_nodes": [],
            "code_titles": [],
            "agent_tools": agent_tools,
            "conversation_variables": [],
            "file_upload_enabled": file_upload_enabled,
        }

    wf_block = dsl.get("workflow") or {}
    nodes = ((wf_block.get("graph") or {}).get("nodes")) or []

    start_vars: List[Dict[str, Any]] = []
    end_nodes: List[Dict[str, Any]] = []
    answer_nodes: List[Dict[str, Any]] = []
    code_titles: List[str] = []

    for node in nodes:
        if not isinstance(node, dict):
            continue
        data = node.get("data") or {}
        ntype = data.get("type")
        if ntype == "start":
            for v in data.get("variables") or []:
                if isinstance(v, dict) and v.get("variable"):
                    start_vars.append(v)
        elif ntype == "end":
            end_nodes.append(node)
        elif ntype == "answer":
            answer_nodes.append(node)
        elif ntype == "code":
            title = data.get("title")
            if isinstance(title, str) and title.strip():
                code_titles.append(title.strip())

    file_upload_enabled = bool((((wf_block.get("features") or {}).get("file_upload") or {}).get("enabled")))

    return {
        "workflow_name": str(app_name),
        "app_mode": app_mode,
        "is_chatflow": app_mode == "advanced-chat",
        "is_model_config": False,
        "is_chat_api": app_mode in CHAT_API_MODES,
        "start_vars": start_vars,
        "end_nodes": end_nodes,
        "answer_nodes": answer_nodes,
        "code_titles": code_titles,
        "agent_tools": [],
        "conversation_variables": list(wf_block.get("conversation_variables") or []),
        "file_upload_enabled": file_upload_enabled,
    }


def generate_e2e_cases(
    workflow_dir: Optional[str] = None,
    *,
    out_path: Optional[str] = None,
    merge: bool = False,
    force: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Generate starter e2e/testcases.json cases and e2e/input/ fixtures from template.yml."""
    wf_dir = require_workflow_dir(workflow_dir)
    contract = _inspect_workflow_contract(wf_dir)
    e2e_dir = os.path.join(wf_dir, "e2e")
    input_dir = os.path.join(e2e_dir, "input")
    target_path = os.path.abspath(out_path) if out_path else os.path.join(e2e_dir, "testcases.json")

    existing_doc: Dict[str, Any] = {"workflow": contract["workflow_name"], "cases": []}
    if os.path.isfile(target_path):
        with open(target_path, encoding="utf-8") as f:
            loaded = json.load(f)
        if isinstance(loaded, dict):
            existing_doc = loaded
        existing_cases = existing_doc.get("cases") or []
        if existing_cases and not merge and not force:
            raise FileExistsError(
                f"{target_path} already contains {len(existing_cases)} case(s). "
                "Pass --merge to append missing cases or --force to overwrite."
            )

    # Prepare fixtures for file / file-list variables
    fixture_map: Dict[str, Dict[str, str]] = {}
    fixture_files: List[tuple[str, bytes]] = []
    for var in contract["start_vars"]:
        vtype = str(var.get("type") or "").strip().lower()
        if vtype in ("file", "file-list"):
            fname, content, ftype = _pick_fixture_spec(var)
            fixture_map[str(var["variable"])] = {
                "type": ftype,
                "transfer_method": "local_file",
                "local_path": fname,
            }
            fixture_files.append((fname, content))

    expected_outputs = _build_expected_outputs(contract["end_nodes"])
    expect_nodes = contract["code_titles"][:1] if len(contract["end_nodes"]) > 1 else contract["code_titles"]
    app_mode = contract.get("app_mode") or "workflow"
    is_chat_api = bool(contract.get("is_chat_api"))
    is_completion = app_mode == "completion"
    agent_tools = contract.get("agent_tools") or []

    happy_inputs = {
        str(v["variable"]): _sample_start_value(v, fixture_map)
        for v in contract["start_vars"]
    }
    boundary_inputs: Dict[str, Any] = {}
    for v in contract["start_vars"]:
        if v.get("required", True):
            boundary_inputs[str(v["variable"])] = _minimal_start_value(v, fixture_map)

    if is_chat_api:
        chat_expected = {"status": "succeeded", "answer": {"type": "string", "len_gte": 1}}
        generated_cases: List[Dict[str, Any]] = [
            {
                "case_id": "N-01",
                "description": "Happy path single-turn chat request",
                "query": "Hello, please help me with a sample request.",
                "inputs": happy_inputs,
                "expected": dict(chat_expected),
                **({"expect_nodes": expect_nodes} if expect_nodes else {}),
            }
        ]
        extra_idx = 2
        for v in contract["start_vars"]:
            if str(v.get("type") or "").strip().lower() == "select":
                options = list(v.get("options") or [])
                for opt in options[1:4]:
                    variant_inputs = dict(happy_inputs)
                    variant_inputs[str(v["variable"])] = opt
                    generated_cases.append(
                        {
                            "case_id": f"N-{extra_idx:02d}",
                            "description": f"Select option {v['variable']}={opt!r}",
                            "query": f"Sample request using {v['variable']}={opt}",
                            "inputs": variant_inputs,
                            "expected": dict(chat_expected),
                        }
                    )
                    extra_idx += 1

        if app_mode == "agent-chat" and agent_tools:
            generated_cases.append(
                {
                    "case_id": "T-01",
                    "description": f"Agent tool invocation ({agent_tools[0]})",
                    "query": f"Please use the {agent_tools[0]} tool to answer this request.",
                    "inputs": dict(happy_inputs),
                    "expected": dict(chat_expected),
                    "expect_tools": [agent_tools[0]],
                }
            )

        generated_cases.append(
            {
                "case_id": "C-01",
                "description": "Multi-turn conversation continuity with conversation_id chaining",
                "inputs": dict(happy_inputs),
                "turns": [
                    {
                        "query": "Turn 1: please remember the reference token ALPHA-42.",
                        "expected": dict(chat_expected),
                    },
                    {
                        "query": "Turn 2: confirm you can continue the same conversation.",
                        "expected": dict(chat_expected),
                    },
                ],
            }
        )
        generated_cases.append(
            {
                "case_id": "B-01",
                "description": "Boundary: minimal short query and minimal required inputs",
                "query": "hi",
                "inputs": boundary_inputs,
                "expected": {"status": "succeeded"},
            }
        )
        error_inputs = dict(happy_inputs)
        first_req_text = next(
            (
                str(v["variable"])
                for v in contract["start_vars"]
                if v.get("required", True)
                and str(v.get("type") or "text-input").lower() in ("text-input", "paragraph", "json")
            ),
            None,
        )
        if first_req_text is not None:
            error_inputs[first_req_text] = ""
        generated_cases.append(
            {
                "case_id": "E-01",
                "description": "Edge: whitespace query or empty required input",
                "query": " ",
                "inputs": error_inputs,
                "expected": {"status": "succeeded"},
            }
        )
        if fixture_map:
            generated_cases.append(
                {
                    "case_id": "F-01",
                    "description": "File upload inputs from e2e/input/",
                    "query": "Analyze the attached sample file.",
                    "inputs": dict(happy_inputs),
                    "expected": dict(chat_expected),
                    **({"expect_nodes": expect_nodes} if expect_nodes else {}),
                }
            )
    elif is_completion:
        comp_expected = {"status": "succeeded", "answer": {"type": "string", "len_gte": 1}}
        generated_cases = [
            {
                "case_id": "N-01",
                "description": "Happy path completion request",
                "inputs": happy_inputs,
                "expected": dict(comp_expected),
            }
        ]
        extra_idx = 2
        for v in contract["start_vars"]:
            if str(v.get("type") or "").strip().lower() == "select":
                options = list(v.get("options") or [])
                for opt in options[1:4]:
                    variant_inputs = dict(happy_inputs)
                    variant_inputs[str(v["variable"])] = opt
                    generated_cases.append(
                        {
                            "case_id": f"N-{extra_idx:02d}",
                            "description": f"Select option {v['variable']}={opt!r}",
                            "inputs": variant_inputs,
                            "expected": dict(comp_expected),
                        }
                    )
                    extra_idx += 1

        generated_cases.append(
            {
                "case_id": "B-01",
                "description": "Boundary: minimal required inputs and omitted optional inputs",
                "inputs": boundary_inputs,
                "expected": {"status": "succeeded"},
            }
        )
        error_inputs = dict(happy_inputs)
        first_req_text = next(
            (
                str(v["variable"])
                for v in contract["start_vars"]
                if v.get("required", True)
                and str(v.get("type") or "text-input").lower() in ("text-input", "paragraph", "json")
            ),
            None,
        )
        if first_req_text is not None:
            error_inputs[first_req_text] = ""
        else:
            error_inputs = {}
        generated_cases.append(
            {
                "case_id": "E-01",
                "description": "Edge/error: empty required input",
                "inputs": error_inputs,
                "expected": {"status": "succeeded"},
            }
        )
        if fixture_map:
            generated_cases.append(
                {
                    "case_id": "F-01",
                    "description": "File upload inputs from e2e/input/",
                    "inputs": dict(happy_inputs),
                    "expected": dict(comp_expected),
                }
            )
    else:
        # Build N-01 happy path
        generated_cases = [
            {
                "case_id": "N-01",
                "description": "Happy path with valid Start inputs",
                "inputs": happy_inputs,
                "expected": {
                    "status": "succeeded",
                    "outputs": expected_outputs,
                },
                **({"expect_nodes": expect_nodes} if expect_nodes else {}),
            }
        ]

        # Extra N-* cases for multi-option select variables (up to 3 additional options)
        extra_idx = 2
        for v in contract["start_vars"]:
            if str(v.get("type") or "").strip().lower() == "select":
                options = list(v.get("options") or [])
                for opt in options[1:4]:
                    variant_inputs = dict(happy_inputs)
                    variant_inputs[str(v["variable"])] = opt
                    generated_cases.append(
                        {
                            "case_id": f"N-{extra_idx:02d}",
                            "description": f"Select option {v['variable']}={opt!r}",
                            "inputs": variant_inputs,
                            "expected": {
                                "status": "succeeded",
                                "outputs": expected_outputs,
                            },
                        }
                    )
                    extra_idx += 1

        # B-01 boundary case (required inputs minimal, optional omitted)
        generated_cases.append(
            {
                "case_id": "B-01",
                "description": "Boundary: minimal required inputs and omitted optional inputs",
                "inputs": boundary_inputs,
                "expected": {"status": "succeeded"},
            }
        )

        # E-01 empty / invalid input case
        error_inputs = dict(happy_inputs)
        first_req_text = next(
            (
                str(v["variable"])
                for v in contract["start_vars"]
                if v.get("required", True) and str(v.get("type") or "text-input").lower() in ("text-input", "paragraph", "json")
            ),
            None,
        )
        if first_req_text is not None:
            error_inputs[first_req_text] = ""
        else:
            error_inputs = {}
        generated_cases.append(
            {
                "case_id": "E-01",
                "description": "Edge/error: empty required input",
                "inputs": error_inputs,
                "expected": {"status": "succeeded"},
            }
        )

        # F-01 file upload case if workflow accepts files
        if fixture_map:
            generated_cases.append(
                {
                    "case_id": "F-01",
                    "description": "File upload inputs from e2e/input/",
                    "inputs": dict(happy_inputs),
                    "expected": {
                        "status": "succeeded",
                        "outputs": expected_outputs,
                    },
                    **({"expect_nodes": expect_nodes} if expect_nodes else {}),
                }
            )

    if merge and not force and os.path.isfile(target_path):
        existing_cases = list(existing_doc.get("cases") or [])
        existing_ids = {str(c.get("case_id")) for c in existing_cases if isinstance(c, dict)}
        to_add = [c for c in generated_cases if c["case_id"] not in existing_ids]
        final_cases = existing_cases + to_add
        cases_added = len(to_add)
    else:
        final_cases = generated_cases
        cases_added = len(generated_cases)

    final_doc = {
        "workflow": existing_doc.get("workflow") or contract["workflow_name"],
        **({"app_mode": app_mode} if app_mode != "workflow" else {}),
        "cases": final_cases,
    }

    fixtures_created: List[str] = []
    fixtures_skipped: List[str] = []

    if dry_run:
        for fname, _ in fixture_files:
            rel = os.path.join("e2e", "input", fname)
            if os.path.isfile(os.path.join(input_dir, fname)) and not force:
                fixtures_skipped.append(rel)
            else:
                fixtures_created.append(rel)
        print(f"[e2e generate] Dry run: would write {cases_added} case(s) to {target_path}")
        return {
            "testcases_path": target_path,
            "written": False,
            "cases_added": cases_added,
            "total_cases": len(final_cases),
            "fixtures_created": fixtures_created,
            "fixtures_skipped": fixtures_skipped,
            "dry_run": True,
        }

    os.makedirs(input_dir, exist_ok=True)
    os.makedirs(os.path.dirname(target_path), exist_ok=True)

    for fname, content in fixture_files:
        fpath = os.path.join(input_dir, fname)
        rel = os.path.join("e2e", "input", fname)
        if os.path.isfile(fpath) and not force:
            fixtures_skipped.append(rel)
        else:
            with open(fpath, "wb") as f:
                f.write(content)
            fixtures_created.append(rel)
            print(f"[e2e generate] Created fixture {rel}")

    with open(target_path, "w", encoding="utf-8") as f:
        json.dump(final_doc, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"[e2e generate] Wrote {cases_added} case(s) ({len(final_cases)} total) -> {target_path}")

    return {
        "testcases_path": target_path,
        "written": True,
        "cases_added": cases_added,
        "total_cases": len(final_cases),
        "fixtures_created": fixtures_created,
        "fixtures_skipped": fixtures_skipped,
        "dry_run": False,
    }
