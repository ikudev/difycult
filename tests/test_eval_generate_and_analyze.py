"""Tests for `difycult eval workflow generate` and `difycult eval workflow analyze`."""
import json
import os
import tempfile
import unittest

import yaml
from typer.testing import CliRunner

from difycult.cli import app
from difycult.core.config import reset_dirs


def _write_rich_workflow(wf_dir: str) -> None:
    os.makedirs(os.path.join(wf_dir, "nodes"), exist_ok=True)
    os.makedirs(os.path.join(wf_dir, "e2e", "input"), exist_ok=True)
    with open(os.path.join(wf_dir, "nodes", "n1_process.py"), "w", encoding="utf-8") as f:
        f.write("def main(query: str) -> dict:\n    return {'answer': query, 'score': 1}\n")

    dsl = {
        "app": {"mode": "workflow", "name": "rich_wf"},
        "kind": "app",
        "version": "0.1.5",
        "workflow": {
            "environment_variables": [],
            "graph": {
                "nodes": [
                    {
                        "id": "1001",
                        "type": "custom",
                        "data": {
                            "type": "start",
                            "title": "Start",
                            "variables": [
                                {"variable": "query", "type": "text-input", "required": True, "max_length": 100},
                                {"variable": "mode", "type": "select", "required": True, "options": ["fast", "deep"]},
                                {"variable": "limit", "type": "number", "required": False},
                                {
                                    "variable": "doc",
                                    "type": "file",
                                    "required": True,
                                    "allowed_file_types": ["document"],
                                    "allowed_file_extensions": [".pdf"],
                                },
                                {
                                    "variable": "images",
                                    "type": "file-list",
                                    "required": False,
                                    "allowed_file_types": ["image"],
                                },
                            ],
                        },
                    },
                    {
                        "id": "1002",
                        "type": "custom",
                        "data": {
                            "type": "code",
                            "title": "Process Input",
                            "code": "@file:nodes/n1_process.py",
                            "variables": [{"variable": "query", "value_selector": ["1001", "query"], "value_type": "string"}],
                            "outputs": {
                                "answer": {"type": "string", "children": None},
                                "score": {"type": "number", "children": None},
                            },
                        },
                    },
                    {
                        "id": "1003",
                        "type": "custom",
                        "data": {
                            "type": "end",
                            "title": "End",
                            "outputs": [
                                {"variable": "answer", "value_selector": ["1002", "answer"], "value_type": "string"},
                                {"variable": "score", "value_selector": ["1002", "score"], "value_type": "number"},
                            ],
                        },
                    },
                ],
                "edges": [],
            },
        },
    }
    with open(os.path.join(wf_dir, "template.yml"), "w", encoding="utf-8") as f:
        yaml.safe_dump(dsl, f, sort_keys=False)


class TestEvalGenerateAndAnalyze(unittest.TestCase):
    def setUp(self):
        self.runner = CliRunner()
        reset_dirs()

    def tearDown(self):
        reset_dirs()

    def test_eval_generate_creates_valid_cases_fixtures_and_merge_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = os.path.join(tmp, "rich_wf")
            _write_rich_workflow(wf_dir)

            # 1) --dry-run writes nothing
            r_dry = self.runner.invoke(app, ["eval", "workflow", "generate", "-C", wf_dir, "--dry-run"])
            self.assertEqual(r_dry.exit_code, 0, r_dry.output)
            self.assertFalse(os.path.isfile(os.path.join(wf_dir, "e2e", "testcases.json")))
            self.assertFalse(os.path.isfile(os.path.join(wf_dir, "e2e", "input", "sample_doc.pdf")))

            # 2) Generate starter cases + fixtures
            r_gen = self.runner.invoke(app, ["eval", "workflow", "generate", "-C", wf_dir])
            self.assertEqual(r_gen.exit_code, 0, r_gen.output)
            tc_path = os.path.join(wf_dir, "e2e", "testcases.json")
            self.assertTrue(os.path.isfile(tc_path))
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "e2e", "input", "sample_doc.pdf")))
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "e2e", "input", "sample_images.png")))

            with open(tc_path, encoding="utf-8") as f:
                suite = json.load(f)
            case_ids = [c["case_id"] for c in suite["cases"]]
            self.assertEqual(case_ids, ["N-01", "N-02", "B-01", "E-01", "F-01"])

            # 3) Generated testcases.json + fixtures must immediately pass `difycult eval workflow validate`
            r_val = self.runner.invoke(app, ["eval", "workflow", "validate", "-C", wf_dir])
            self.assertEqual(r_val.exit_code, 0, r_val.output)
            self.assertIn("5/5 passed", r_val.stdout)

            # 4) Re-running without --merge/--force fails safely
            r_conflict = self.runner.invoke(app, ["eval", "workflow", "generate", "-C", wf_dir])
            self.assertNotEqual(r_conflict.exit_code, 0)
            self.assertIn("--merge", r_conflict.output)

            # 5) --merge keeps custom cases and appends missing generated IDs
            suite["cases"] = [
                {"case_id": "CUSTOM-01", "inputs": {"query": "hi"}, "expected": {"status": "succeeded"}},
                suite["cases"][0],
            ]
            with open(tc_path, "w", encoding="utf-8") as f:
                json.dump(suite, f)
            r_merge = self.runner.invoke(app, ["eval", "workflow", "generate", "-C", wf_dir, "--merge"])
            self.assertEqual(r_merge.exit_code, 0, r_merge.output)
            with open(tc_path, encoding="utf-8") as f:
                merged_ids = [c["case_id"] for c in json.load(f)["cases"]]
            self.assertEqual(merged_ids, ["CUSTOM-01", "N-01", "N-02", "B-01", "E-01", "F-01"])

            # 6) --force overwrites back to clean generated set
            r_force = self.runner.invoke(app, ["eval", "workflow", "generate", "-C", wf_dir, "--force"])
            self.assertEqual(r_force.exit_code, 0, r_force.output)
            with open(tc_path, encoding="utf-8") as f:
                forced_ids = [c["case_id"] for c in json.load(f)["cases"]]
            self.assertEqual(forced_ids, ["N-01", "N-02", "B-01", "E-01", "F-01"])

    def test_eval_analyze_clusters_failures_and_handles_all_passing(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = os.path.join(tmp, "demo_wf")
            run_fail_dir = os.path.join(wf_dir, "e2e", "output", "run_20260101_000001")
            run_pass_dir = os.path.join(wf_dir, "e2e", "output", "run_20260101_000002")
            os.makedirs(run_fail_dir, exist_ok=True)
            os.makedirs(run_pass_dir, exist_ok=True)

            fail_report = {
                "workflow": "demo_wf",
                "executed_at": "2026-01-01T00:00:01",
                "passed": 1,
                "total": 5,
                "results": [
                    {"case_id": "N-01", "description": "ok", "passed": True},
                    {
                        "case_id": "N-02",
                        "description": "stale app",
                        "passed": False,
                        "failures": ["node 'New Parser' did not run (is the deployed app the new version?)"],
                    },
                    {
                        "case_id": "N-03",
                        "description": "code crash",
                        "passed": False,
                        "failures": ["status: expected succeeded, got failed (KeyError)"],
                    },
                    {
                        "case_id": "E-01",
                        "description": "wrong branch",
                        "passed": False,
                        "failures": ["node 'Expensive LLM' ran but should not have"],
                    },
                    {
                        "case_id": "B-01",
                        "description": "bad output",
                        "passed": False,
                        "failures": ["outputs.answer: eq 'ok' failed, got 'bad'"],
                    },
                ],
            }
            with open(os.path.join(run_fail_dir, "report.json"), "w", encoding="utf-8") as f:
                json.dump(fail_report, f)

            with open(os.path.join(run_fail_dir, "N-03.json"), "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "case_id": "N-03",
                        "node_executions": [
                            {"title": "Start", "node_type": "start", "status": "succeeded"},
                            {
                                "title": "Parse JSON",
                                "node_id": "1002",
                                "node_type": "code",
                                "status": "failed",
                                "error": "KeyError: 'items'",
                                "inputs": {"raw": "{}"},
                                "outputs": {},
                            },
                        ],
                    },
                    f,
                )

            # Passing run has newer timestamp so omitting target selects it automatically
            pass_report = {
                "workflow": "demo_wf",
                "executed_at": "2026-01-01T00:00:02",
                "passed": 1,
                "total": 1,
                "results": [{"case_id": "N-01", "description": "ok", "passed": True}],
            }
            with open(os.path.join(run_pass_dir, "report.json"), "w", encoding="utf-8") as f:
                json.dump(pass_report, f)

            r_pass = self.runner.invoke(app, ["eval", "workflow", "analyze", "-C", wf_dir])
            self.assertEqual(r_pass.exit_code, 0, r_pass.output)
            self.assertIn("1/1 passed", r_pass.stdout)
            self.assertIn("Failures : none", r_pass.stdout)

            # Analyze the failing run explicitly with --json
            r_fail = self.runner.invoke(app, ["eval", "workflow", "analyze", run_fail_dir, "--json"])
            self.assertEqual(r_fail.exit_code, 1, r_fail.output)
            data = json.loads(r_fail.stdout)
            self.assertEqual(data["failed"], 4)
            categories = {c["category"]: c for c in data["clusters"]}
            self.assertIn("stale_published_app", categories)
            self.assertIn("node_error", categories)
            self.assertEqual(categories["node_error"]["key"], "Parse JSON")
            self.assertEqual(categories["node_error"]["handoff_skill"], "difycult-test")
            self.assertEqual(categories["stale_published_app"]["handoff_skill"], "difycult-deploy")
            self.assertIn("branch_mismatch", categories)
            self.assertIn("output_assertion_mismatch", categories)

            by_cid = {fc["case_id"]: fc for fc in data["failing_cases"]}
            self.assertEqual(by_cid["N-03"]["first_failing_node"]["inputs"], {"raw": "{}"})


if __name__ == "__main__":
    unittest.main()
