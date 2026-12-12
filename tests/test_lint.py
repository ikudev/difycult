"""Tests for difycult.commands.lint static checks."""
import os
import tempfile
import unittest

import yaml
from typer.testing import CliRunner

from difycult.cli import app
from difycult.commands.lint import lint_workflow_dir
from difycult.core.config import reset_dirs


def _write_workflow(root: str, nodes: list, edges: list, env_vars: list, code_files: dict) -> str:
    wf_dir = os.path.join(root, "wf")
    nodes_dir = os.path.join(wf_dir, "nodes")
    os.makedirs(nodes_dir, exist_ok=True)
    for fname, src in code_files.items():
        with open(os.path.join(nodes_dir, fname), "w", encoding="utf-8") as f:
            f.write(src)
    dsl = {
        "workflow": {
            "environment_variables": env_vars,
            "graph": {"nodes": nodes, "edges": edges},
        }
    }
    with open(os.path.join(wf_dir, "template.yml"), "w", encoding="utf-8") as f:
        yaml.safe_dump(dsl, f, sort_keys=False)
    return wf_dir


def _valid_fixture(tmp: str) -> str:
    nodes = [
        {
            "id": "1",
            "data": {"type": "start", "title": "Start", "variables": [{"variable": "q"}]},
        },
        {
            "id": "2",
            "data": {
                "type": "code",
                "title": "Code",
                "code": "@file:nodes/step.py",
                "variables": [{"variable": "q", "value_selector": ["1", "q"]}],
                "outputs": {"ans": {"type": "string"}},
            },
        },
        {
            "id": "3",
            "data": {
                "type": "end",
                "title": "End",
                "outputs": [{"variable": "ans", "value_selector": ["2", "ans"]}],
            },
        },
    ]
    edges = [
        {"id": "e1", "source": "1", "target": "2"},
        {"id": "e2", "source": "2", "target": "3"},
    ]
    code = {"step.py": "def main(q: str) -> dict:\n    return {'ans': q}\n"}
    return _write_workflow(tmp, nodes, edges, [{"name": "API_KEY", "value": ""}], code)


class TestLint(unittest.TestCase):
    def setUp(self):
        self.runner = CliRunner()
        reset_dirs()

    def tearDown(self):
        reset_dirs()

    def test_valid_workflow_has_no_errors_or_warnings(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = _valid_fixture(tmp)
            errors, warnings = lint_workflow_dir(wf_dir)
            self.assertEqual(errors, [])
            self.assertEqual(warnings, [])

            res = self.runner.invoke(app, ["lint", "-C", wf_dir])
            self.assertEqual(res.exit_code, 0, res.output)

    def test_catches_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            nodes = [
                {"id": "1", "data": {"type": "start", "title": "Start", "variables": [{"variable": "q"}]}},
                {
                    "id": "2",
                    "data": {
                        "type": "code",
                        "title": "Code",
                        "code": "@file:nodes/step.py",
                        "variables": [
                            {"variable": "q", "value_selector": ["999", "missing_var"]},
                            {"variable": "k", "value_selector": ["env", "UNDECLARED_ENV"]},
                        ],
                        "outputs": {"ans": {"type": "string"}, "err": {"type": "string"}},
                    },
                },
                {
                    "id": "3",
                    "data": {
                        "type": "end",
                        "title": "End",
                        "outputs": [{"variable": "x", "value_selector": ["2", "nope"]}],
                    },
                },
            ]
            edges = [{"id": "e1", "source": "1", "target": "404"}]
            code = {
                "step.py": (
                    "def main(wrong_param: str) -> dict:\n"
                    "    return {'ans': wrong_param}\n"
                )
            }
            wf_dir = _write_workflow(tmp, nodes, edges, [{"name": "SECRET", "value": "leaked"}], code)
            errors, _ = lint_workflow_dir(wf_dir)
            joined = "\n".join(errors)
            self.assertIn("missing node 404", joined)
            self.assertIn("missing node 999", joined)
            self.assertIn("env.UNDECLARED_ENV", joined)
            self.assertIn("does not declare 'nope'", joined)
            self.assertIn("!= YAML variables", joined)
            self.assertIn("lacks declared outputs ['err']", joined)
            self.assertIn("has a value in template.yml", joined)

    def test_warnings_and_strict_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            nodes = [
                {"id": "1", "data": {"type": "start", "title": "Start", "variables": [{"variable": "q"}]}},
                {
                    "id": "2",
                    "data": {
                        "type": "code",
                        "title": "OrphanCode",
                        "code": "@file:nodes/step.py",
                        "variables": [{"variable": "q", "value_selector": ["1", "q"]}],
                        "outputs": {"ans": {"type": "string"}},
                    },
                },
            ]
            code = {"step.py": "def main(q: str) -> dict:\n    return {'ans': q, 'extra': 1}\n"}
            wf_dir = _write_workflow(tmp, nodes, [], [], code)

            errors, warnings = lint_workflow_dir(wf_dir, strict=False)
            self.assertEqual(errors, [])
            self.assertEqual(len(warnings), 2)

            res_normal = self.runner.invoke(app, ["lint", "-C", wf_dir])
            self.assertEqual(res_normal.exit_code, 0)

            res_strict = self.runner.invoke(app, ["lint", "-C", wf_dir, "--strict"])
            self.assertEqual(res_strict.exit_code, 1)


if __name__ == "__main__":
    unittest.main()
