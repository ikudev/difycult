"""Generate zero-dependency unittest suites for Dify Code nodes."""
from __future__ import annotations

import os
import pprint
from typing import Any, Dict, List, Optional

from difycult.core.config import require_workflow_dir
from difycult.test.runner import inspect_code_nodes, match_code_nodes


def _sample_value(value_type: str) -> Any:
    t = (value_type or "string").strip().lower()
    mapping: dict[str, Any] = {
        "string": "sample",
        "number": 1,
        "integer": 1,
        "boolean": True,
        "object": {},
        "array[string]": ["sample"],
        "array[number]": [1],
        "array[object]": [{}],
        "array[boolean]": [True],
        "array[file]": [],
        "array": [],
        "file": {
            "filename": "sample.txt",
            "extension": ".txt",
            "mime_type": "text/plain",
            "transfer_method": "local_file",
        },
    }
    return mapping.get(t, "sample")


def _empty_value(value_type: str) -> Any:
    t = (value_type or "string").strip().lower()
    mapping: dict[str, Any] = {
        "string": "",
        "number": 0,
        "integer": 0,
        "boolean": False,
        "object": {},
        "array[string]": [],
        "array[number]": [],
        "array[object]": [],
        "array[boolean]": [],
        "array[file]": [],
        "array": [],
        "file": {},
    }
    return mapping.get(t, "")


def _build_input_fixtures(node_info: Dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    variables = node_info.get("variables") or []
    if variables:
        sample = {v["variable"]: _sample_value(v.get("value_type", "string")) for v in variables}
        empty = {v["variable"]: _empty_value(v.get("value_type", "string")) for v in variables}
        return sample, empty

    main_args = node_info.get("main_args") or []
    defaults_count = int(node_info.get("main_defaults_count") or 0)
    required_count = max(0, len(main_args) - defaults_count)
    req_args = main_args[:required_count]
    sample = {arg: "sample" for arg in req_args}
    empty = {arg: "" for arg in req_args}
    return sample, empty


def render_unit_test(node_info: Dict[str, Any]) -> str:
    """Render a standalone, zero-dependency unittest module for a Code node."""
    title = node_info["title"]
    node_id = node_info["node_id"]
    module = node_info["module"]
    code_rel = node_info["code_rel_path"]
    outputs: dict[str, str] = node_info.get("outputs") or {}
    sample_inputs, empty_inputs = _build_input_fixtures(node_info)

    output_types_literal = pprint.pformat(outputs, sort_dicts=False)
    sample_literal = pprint.pformat(sample_inputs, sort_dicts=False)
    empty_literal = pprint.pformat(empty_inputs, sort_dicts=False)

    return f'''"""Unit tests for {title} [{node_id}] ({code_rel})."""
import unittest

from nodes.{module} import main

OUTPUT_TYPES = {output_types_literal}
DECLARED_OUTPUTS = set(OUTPUT_TYPES)

SAMPLE_INPUTS = {sample_literal}
EMPTY_INPUTS = {empty_literal}


def _matches_dify_type(value, expected_type: str) -> bool:
    t = (expected_type or "string").strip().lower()
    if t == "string":
        return isinstance(value, str)
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if t == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if t == "boolean":
        return isinstance(value, bool)
    if t in ("object", "file"):
        return isinstance(value, dict)
    if t == "array[string]":
        return isinstance(value, list) and all(isinstance(x, str) for x in value)
    if t == "array[number]":
        return isinstance(value, list) and all(
            isinstance(x, (int, float)) and not isinstance(x, bool) for x in value
        )
    if t in ("array[object]", "array[file]"):
        return isinstance(value, list) and all(isinstance(x, dict) for x in value)
    if t == "array[boolean]":
        return isinstance(value, list) and all(isinstance(x, bool) for x in value)
    if t.startswith("array"):
        return isinstance(value, list)
    return True


class Test_{module}(unittest.TestCase):
    def test_main_is_callable(self):
        self.assertTrue(callable(main))

    def test_contract_outputs_and_types(self):
        out = main(**SAMPLE_INPUTS)
        self.assertIsInstance(out, dict)
        self.assertEqual(set(out), DECLARED_OUTPUTS)
        for key, expected_type in OUTPUT_TYPES.items():
            self.assertTrue(
                _matches_dify_type(out[key], expected_type),
                f"Output {{key!r}}={{out[key]!r}} does not match declared type {{expected_type!r}}",
            )

    def test_empty_inputs_preserve_output_keys(self):
        out = main(**EMPTY_INPUTS)
        self.assertIsInstance(out, dict)
        self.assertEqual(set(out), DECLARED_OUTPUTS)

    # TODO: Add domain-specific assertions, malformed-input error paths, and tests/fixtures/ cases.


if __name__ == "__main__":
    unittest.main()
'''


def generate_unit_tests(
    workflow_dir: Optional[str] = None,
    *,
    nodes: Optional[List[str]] = None,
    replace_stubs: bool = False,
    force: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Generate unittest files for Code nodes in ``workflow_dir``."""
    wf_dir = require_workflow_dir(workflow_dir)
    all_nodes = inspect_code_nodes(wf_dir)
    if not all_nodes:
        raise ValueError(f"No @file: Code nodes found in {wf_dir}")

    selected = match_code_nodes(all_nodes, nodes) if nodes else all_nodes

    tests_dir = os.path.join(wf_dir, "tests")
    tests_init = os.path.join(tests_dir, "__init__.py")
    if not dry_run:
        os.makedirs(tests_dir, exist_ok=True)
        if not os.path.isfile(tests_init):
            with open(tests_init, "w", encoding="utf-8") as f:
                f.write('"""Workflow unit tests."""\n')

    created: List[str] = []
    replaced: List[str] = []
    skipped: List[Dict[str, str]] = []
    would_write: List[str] = []

    for node_info in selected:
        status = node_info["status"]
        rel_path = node_info["test_rel_path"]
        abs_path = node_info["test_path"]

        should_write = False
        action = ""
        if status == "missing":
            should_write = True
            action = "create"
        elif status == "stub" and (replace_stubs or force):
            should_write = True
            action = "replace"
        elif force:
            should_write = True
            action = "replace"
        else:
            reason = "stub (pass --replace-stubs to upgrade)" if status == "stub" else "already exists (pass --force to overwrite)"
            skipped.append({"path": rel_path, "reason": reason})
            print(f"[test generate] Skip {rel_path}: {reason}")
            continue

        if dry_run:
            would_write.append(rel_path)
            print(f"[test generate] Would {action} {rel_path} (dry-run)")
            continue

        content = render_unit_test(node_info)
        with open(abs_path, "w", encoding="utf-8") as f:
            f.write(content)
        if action == "create":
            created.append(rel_path)
            print(f"[test generate] Created {rel_path}")
        else:
            replaced.append(rel_path)
            print(f"[test generate] Replaced {rel_path}")

    return {
        "created": created,
        "replaced": replaced,
        "skipped": skipped,
        "would_write": would_write,
    }
