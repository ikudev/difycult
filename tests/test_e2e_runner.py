"""Tests for difycult.core.e2e_runner and `difycult e2e` command."""
import json
import os
import tempfile
import unittest

from typer.testing import CliRunner

from difycult.cli import app
from difycult.core.config import reset_dirs
from difycult.core.e2e_runner import check, evaluate, get_path


class TestE2ERunner(unittest.TestCase):
    def setUp(self):
        self.runner = CliRunner()
        reset_dirs()

    def tearDown(self):
        reset_dirs()

    def test_get_path_and_check_matchers(self):
        obj = {
            "json_str": '{"items": [{"name": "alpha", "score": 0.9}]}',
            "tags": ["a", "b"],
            "msg": "Contract OK",
        }
        self.assertEqual(get_path(obj, "json_str.items.0.name"), "alpha")
        self.assertIsNone(check(get_path(obj, "json_str.items.0.score"), {"gte": 0.5, "lte": 1.0, "type": "number"}))
        self.assertIsNone(check(get_path(obj, "tags"), {"len": 2, "type": "array"}))
        self.assertIsNone(check(get_path(obj, "msg"), {"contains": "OK", "not_contains": "FAIL", "regex": "^Contract"}))
        self.assertIsNone(check(get_path(obj, "missing_key"), {"exists": False}))
        self.assertIsNotNone(check(True, {"type": "integer"}))
        self.assertIsNotNone(check(get_path(obj, "json_str.items.0.score"), {"lt": 0.5}))

    def test_evaluate(self):
        case = {
            "expected": {"status": "succeeded", "outputs": {"result": {"contains": "ok"}}},
            "expect_nodes": ["StepA"],
            "expect_nodes_absent": ["Fallback"],
        }
        finished = {"status": "succeeded", "outputs": {"result": "all ok"}}
        nodes = [{"title": "StepA", "status": "succeeded"}]
        self.assertEqual(evaluate(case, finished, nodes), [])

        failures = evaluate(case, finished, [{"title": "StepA", "status": "succeeded"}, {"title": "Fallback", "status": "succeeded"}])
        self.assertTrue(any("Fallback" in f for f in failures))

    def test_builtin_e2e_dry_run_and_custom_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            wfs = os.path.join(tmp, "workflows")
            wf_dir = os.path.join(wfs, "demo")
            input_dir = os.path.join(wf_dir, "e2e", "input")
            os.makedirs(input_dir)
            with open(os.path.join(input_dir, "sample.txt"), "w", encoding="utf-8") as f:
                f.write("hello")

            suite = {
                "workflow": "demo",
                "cases": [
                    {
                        "case_id": "N-01",
                        "description": "file case",
                        "inputs": {
                            "doc": {"type": "document", "transfer_method": "local_file", "local_path": "sample.txt"}
                        },
                        "expected": {"status": "succeeded"},
                    },
                    {
                        "case_id": "N-02",
                        "description": "plain case",
                        "inputs": {"query": "hi"},
                        "expected": {"status": "succeeded"},
                    },
                ],
            }
            with open(os.path.join(wf_dir, "e2e", "testcases.json"), "w", encoding="utf-8") as f:
                json.dump(suite, f)

            # Built-in runner (no e2e/run_e2e.py)
            res = self.runner.invoke(app, ["e2e", "demo", "-w", wfs, "--dry-run", "--case", "N-01"])
            self.assertEqual(res.exit_code, 0, res.output)
            self.assertIn("1/1 passed", res.stdout)

            # Custom run_e2e.py takes precedence when present
            marker = os.path.join(wf_dir, "custom_ran.json")
            with open(os.path.join(wf_dir, "e2e", "run_e2e.py"), "w", encoding="utf-8") as f:
                f.write(
                    "import json, sys\n"
                    "with open('custom_ran.json', 'w') as fp:\n"
                    "    json.dump(sys.argv[1:], fp)\n"
                )
            res_custom = self.runner.invoke(app, ["e2e", "demo", "-w", wfs, "--case", "N-02"])
            self.assertEqual(res_custom.exit_code, 0, res_custom.output)
            with open(marker, encoding="utf-8") as f:
                self.assertEqual(json.load(f), ["--case", "N-02"])


if __name__ == "__main__":
    unittest.main()
