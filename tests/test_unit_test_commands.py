"""Tests for `difycult test status`, `difycult test generate`, and `difycult test run --node`."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

import yaml
from typer.testing import CliRunner

from difycult.cli import app
from difycult.core.config import reset_dirs
from test_cli_and_roundtrip import SAMPLE_DSL


def _two_node_workflow(wf_dir: str) -> None:
    os.makedirs(os.path.join(wf_dir, "nodes"), exist_ok=True)
    os.makedirs(os.path.join(wf_dir, "tests"), exist_ok=True)
    with open(os.path.join(wf_dir, "nodes", "__init__.py"), "w", encoding="utf-8") as f:
        f.write('"""Code nodes."""\n')
    with open(os.path.join(wf_dir, "tests", "__init__.py"), "w", encoding="utf-8") as f:
        f.write('"""Workflow unit tests."""\n')

    with open(os.path.join(wf_dir, "nodes", "n1_parse.py"), "w", encoding="utf-8") as f:
        f.write(
            "def main(raw: str, limit: int) -> dict:\n"
            "    return {'items': [raw] if raw else [], 'count': limit if raw else 0, 'ok': bool(raw)}\n"
        )
    with open(os.path.join(wf_dir, "nodes", "n2_format.py"), "w", encoding="utf-8") as f:
        f.write(
            "def main(items: list) -> dict:\n"
            "    return {'summary': ','.join(str(x) for x in items)}\n"
        )

    # n1_parse starts with an unpack-style stub; n2_format has no test file (missing)
    with open(os.path.join(wf_dir, "tests", "test_n1_parse.py"), "w", encoding="utf-8") as f:
        f.write(
            '"""Unit tests for Parse."""\nimport unittest\nfrom nodes.n1_parse import main\n\n\n'
            "class Test_n1_parse(unittest.TestCase):\n"
            "    def test_callable(self):\n"
            "        self.assertTrue(callable(main))\n"
        )

    dsl = {
        "app": {"mode": "workflow", "name": "multi_node_wf"},
        "kind": "app",
        "version": "0.1.5",
        "workflow": {
            "environment_variables": [],
            "graph": {
                "nodes": [
                    {
                        "id": "1001",
                        "type": "custom",
                        "data": {"type": "start", "title": "Start", "variables": [{"variable": "raw", "type": "text-input"}]},
                    },
                    {
                        "id": "1002",
                        "type": "custom",
                        "data": {
                            "type": "code",
                            "title": "Parse Raw",
                            "code": "@file:nodes/n1_parse.py",
                            "variables": [
                                {"variable": "raw", "value_selector": ["1001", "raw"], "value_type": "string"},
                                {"variable": "limit", "value_selector": ["1001", "limit"], "value_type": "number"},
                            ],
                            "outputs": {
                                "items": {"type": "array[string]", "children": None},
                                "count": {"type": "number", "children": None},
                                "ok": {"type": "boolean", "children": None},
                            },
                        },
                    },
                    {
                        "id": "1003",
                        "type": "custom",
                        "data": {
                            "type": "code",
                            "title": "Format Summary",
                            "code": "@file:nodes/n2_format.py",
                            "variables": [
                                {"variable": "items", "value_selector": ["1002", "items"], "value_type": "array[string]"},
                            ],
                            "outputs": {
                                "summary": {"type": "string", "children": None},
                            },
                        },
                    },
                ],
                "edges": [],
            },
        },
    }
    with open(os.path.join(wf_dir, "template.yml"), "w", encoding="utf-8") as f:
        yaml.safe_dump(dsl, f, sort_keys=False)


class TestUnitTestCommands(unittest.TestCase):
    def setUp(self):
        self.runner = CliRunner()
        self._orig_cwd = os.getcwd()
        self._orig_env = os.environ.copy()
        reset_dirs()

    def tearDown(self):
        os.chdir(self._orig_cwd)
        os.environ.clear()
        os.environ.update(self._orig_env)
        reset_dirs()

    def test_status_generate_replace_stubs_and_bare_unittest(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = os.path.join(tmp, "wf")
            _two_node_workflow(wf_dir)

            # 1) Initial status: 1 stub, 1 missing
            r_status = self.runner.invoke(app, ["test", "status", "-C", wf_dir, "--json"])
            self.assertEqual(r_status.exit_code, 0, r_status.output)
            status_data = json.loads(r_status.stdout)
            self.assertEqual(status_data["counts"], {"tested": 0, "stub": 1, "missing": 1})

            # Info command also surfaces unit_tests counts
            r_info = self.runner.invoke(app, ["info", "-C", wf_dir, "--json"])
            self.assertEqual(r_info.exit_code, 0, r_info.output)
            self.assertEqual(json.loads(r_info.stdout)["unit_tests"], {"tested": 0, "stub": 1, "missing": 1})

            # 2) Dry-run generate creates nothing
            r_dry = self.runner.invoke(app, ["test", "generate", "-C", wf_dir, "--dry-run"])
            self.assertEqual(r_dry.exit_code, 0, r_dry.output)
            self.assertFalse(os.path.isfile(os.path.join(wf_dir, "tests", "test_n2_format.py")))

            # 3) Generate without --replace-stubs creates missing n2_format only, skips stub n1_parse
            r_gen1 = self.runner.invoke(app, ["test", "generate", "-C", wf_dir])
            self.assertEqual(r_gen1.exit_code, 0, r_gen1.output)
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "tests", "test_n2_format.py")))
            self.assertIn("--replace-stubs", r_gen1.output)

            # 4) Generate with --replace-stubs upgrades n1_parse, skips already-tested n2_format
            r_gen2 = self.runner.invoke(app, ["test", "generate", "-C", wf_dir, "--replace-stubs"])
            self.assertEqual(r_gen2.exit_code, 0, r_gen2.output)
            self.assertIn("Replaced tests/test_n1_parse.py", r_gen2.output)
            self.assertIn("Skip tests/test_n2_format.py", r_gen2.output)

            # Verify status is now 2 tested, 0 stub, 0 missing
            r_status_after = self.runner.invoke(app, ["test", "status", "-C", wf_dir, "--json"])
            self.assertEqual(json.loads(r_status_after.stdout)["counts"], {"tested": 2, "stub": 0, "missing": 0})

            # Verify contract assertions exist and zero difycult dependency
            with open(os.path.join(wf_dir, "tests", "test_n1_parse.py"), encoding="utf-8") as f:
                n1_test_src = f.read()
            self.assertNotIn("difycult", n1_test_src)
            self.assertIn("DECLARED_OUTPUTS", n1_test_src)
            self.assertIn("test_contract_outputs_and_types", n1_test_src)

            # 5) Run via difycult test run and bare `python -S -m unittest`
            r_run_all = self.runner.invoke(app, ["test", "run", "-C", wf_dir, "-v"])
            self.assertEqual(r_run_all.exit_code, 0, r_run_all.output)

            isolated_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
            bare = subprocess.run(
                [sys.executable, "-S", "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py", "-t", "."],
                cwd=wf_dir,
                env=isolated_env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(bare.returncode, 0, bare.stderr + bare.stdout)

    def test_targeted_node_run_and_force_regenerate(self):
        with tempfile.TemporaryDirectory() as tmp:
            export_yml = os.path.join(tmp, "export.yml")
            with open(export_yml, "w", encoding="utf-8") as f:
                yaml.safe_dump(SAMPLE_DSL, f, sort_keys=False)

            wf_dir = os.path.join(tmp, "sample_wf")
            self.assertEqual(
                self.runner.invoke(app, ["scaffold", "import", export_yml, wf_dir]).exit_code,
                0,
            )

            # Replace unpack stub by title
            r_gen = self.runner.invoke(
                app, ["test", "generate", "-C", wf_dir, "--node", "Transform Text", "--replace-stubs"]
            )
            self.assertEqual(r_gen.exit_code, 0, r_gen.output)
            self.assertIn("Replaced tests/test_n1_transform_text.py", r_gen.output)

            # Targeted run by node ID + extra unittest flag
            r_node = self.runner.invoke(app, ["test", "run", "-C", wf_dir, "--node", "1002", "-v"])
            self.assertEqual(r_node.exit_code, 0, r_node.output)

            # Force overwrite preserves valid executable test
            r_force = self.runner.invoke(app, ["test", "generate", "-C", wf_dir, "--force"])
            self.assertEqual(r_force.exit_code, 0, r_force.output)
            self.assertIn("Replaced tests/test_n1_transform_text.py", r_force.output)

            # Unknown --node fails cleanly
            r_bad = self.runner.invoke(app, ["test", "run", "-C", wf_dir, "--node", "nonexistent"])
            self.assertNotEqual(r_bad.exit_code, 0)
            self.assertIn("No Code node matches", r_bad.output)

    def test_test_evaluate_pass_warn_strict_and_failure_triage(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = os.path.join(tmp, "wf")
            _two_node_workflow(wf_dir)

            # 1) Initial state has stub + missing node -> WARN (0), FAIL under --strict (1)
            r_warn = self.runner.invoke(app, ["test", "evaluate", "-C", wf_dir, "--json"])
            self.assertEqual(r_warn.exit_code, 0, r_warn.output)
            warn_data = json.loads(r_warn.stdout)
            self.assertEqual(warn_data["verdict"], "WARN")
            self.assertGreaterEqual(len(warn_data["warnings"]), 2)

            r_strict_fail = self.runner.invoke(app, ["test", "evaluate", "-C", wf_dir, "--strict"])
            self.assertEqual(r_strict_fail.exit_code, 1, r_strict_fail.output)

            # 2) Generate tests -> PASS under --strict
            self.assertEqual(
                self.runner.invoke(app, ["test", "generate", "-C", wf_dir, "--replace-stubs"]).exit_code,
                0,
            )
            r_pass = self.runner.invoke(app, ["test", "evaluate", "-C", wf_dir, "--strict", "--json"])
            self.assertEqual(r_pass.exit_code, 0, r_pass.output)
            pass_data = json.loads(r_pass.stdout)
            self.assertEqual(pass_data["verdict"], "PASS")
            self.assertEqual(pass_data["warnings"], [])
            self.assertEqual(pass_data["execution"]["tests_run"], 6)
            self.assertEqual(pass_data["execution"]["passed"], 6)

            # 3) Break n1_parse with a sandbox violation + missing output key on empty input -> FAIL + triage
            with open(os.path.join(wf_dir, "nodes", "n1_parse.py"), "w", encoding="utf-8") as f:
                f.write(
                    "import urllib.request\n"
                    "def main(raw: str, limit: int) -> dict:\n"
                    "    if not raw:\n"
                    "        return {'items': []}\n"
                    "    return {'items': [raw], 'count': limit, 'ok': True}\n"
                )
            r_broken = self.runner.invoke(app, ["test", "evaluate", "-C", wf_dir, "--json"])
            self.assertEqual(r_broken.exit_code, 1, r_broken.output)
            broken_data = json.loads(r_broken.stdout)
            self.assertEqual(broken_data["verdict"], "FAIL")
            self.assertTrue(any("urllib.request" in w for w in broken_data["warnings"]))
            categories = {c["category"] for c in broken_data["failure_clusters"]}
            self.assertIn("contract_missing_output_key", categories)

            # Human output renders nicely too
            r_human = self.runner.invoke(app, ["test", "evaluate", "-C", wf_dir])
            self.assertEqual(r_human.exit_code, 1, r_human.output)
            self.assertIn("Verdict  : FAIL", r_human.stdout)
            self.assertIn("Failure clusters", r_human.stdout)


if __name__ == "__main__":
    unittest.main()
