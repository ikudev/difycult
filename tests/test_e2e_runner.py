"""Tests for difycult.core.e2e_runner and `difycult eval workflow` commands."""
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

            # Built-in runner (no e2e/run_e2e.py) via `eval workflow validate` and `eval workflow run --dry-run`
            res_val = self.runner.invoke(app, ["eval", "workflow", "validate", "-C", wf_dir, "--case", "N-01"])
            self.assertEqual(res_val.exit_code, 0, res_val.output)
            self.assertIn("1/1 passed", res_val.stdout)

            res = self.runner.invoke(app, ["eval", "workflow", "run", "-C", wf_dir, "--dry-run", "--case", "N-01"])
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
            res_custom = self.runner.invoke(app, ["eval", "workflow", "run", "-C", wf_dir, "--case", "N-02"])
            self.assertEqual(res_custom.exit_code, 0, res_custom.output)
            with open(marker, encoding="utf-8") as f:
                self.assertEqual(json.load(f), ["--case", "N-02"])

    def test_eval_compare_fixes_and_regressions(self):
        with tempfile.TemporaryDirectory() as tmp:
            base_path = os.path.join(tmp, "base.json")
            cand_fix_path = os.path.join(tmp, "cand_fix.json")
            cand_reg_path = os.path.join(tmp, "cand_reg.json")

            base = {
                "workflow": "demo",
                "executed_at": "2026-01-01T00:00:00",
                "results": [
                    {"case_id": "N-01", "passed": True, "elapsed_time": 1.2},
                    {"case_id": "N-02", "passed": False, "elapsed_time": 2.0, "failures": ["mismatch"]},
                ],
            }
            cand_fix = {
                "workflow": "demo",
                "executed_at": "2026-01-02T00:00:00",
                "results": [
                    {"case_id": "N-01", "passed": True, "elapsed_time": 1.0},
                    {"case_id": "N-02", "passed": True, "elapsed_time": 1.5},
                    {"case_id": "N-03", "passed": True, "elapsed_time": 0.5},
                ],
            }
            cand_reg = {
                "workflow": "demo",
                "executed_at": "2026-01-03T00:00:00",
                "results": [
                    {"case_id": "N-01", "passed": False, "elapsed_time": 1.4, "failures": ["broken"]},
                    {"case_id": "N-02", "passed": False, "elapsed_time": 2.0, "failures": ["mismatch"]},
                ],
            }

            for p, data in ((base_path, base), (cand_fix_path, cand_fix), (cand_reg_path, cand_reg)):
                with open(p, "w", encoding="utf-8") as f:
                    json.dump(data, f)

            res_fix = self.runner.invoke(app, ["eval", "workflow", "compare", base_path, cand_fix_path, "--json"])
            self.assertEqual(res_fix.exit_code, 0, res_fix.output)
            summary = json.loads(res_fix.stdout)
            self.assertEqual(summary["fixes"], ["N-02"])
            self.assertEqual(summary["regressions"], [])
            self.assertEqual(summary["added"], ["N-03"])
            self.assertEqual(summary["pass_rate_delta"], 50.0)

            res_reg = self.runner.invoke(app, ["eval", "workflow", "compare", base_path, cand_reg_path])
            self.assertEqual(res_reg.exit_code, 1, res_reg.output)
            self.assertIn("Regressed: N-01", res_reg.stdout)


if __name__ == "__main__":
    unittest.main()
