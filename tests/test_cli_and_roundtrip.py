"""CLI tests and end-to-end unpack/test/lint/build round-trip tests."""
import os
import tempfile
import unittest

import yaml
from typer.testing import CliRunner

from difycult import __version__
from difycult.cli import app
from difycult.core.config import reset_dirs


SAMPLE_DSL = {
    "app": {"mode": "workflow", "name": "sample_wf"},
    "kind": "app",
    "version": "0.1.5",
    "workflow": {
        "environment_variables": [
            {
                "id": "env-1",
                "name": "SECRET_TOKEN",
                "selector": ["env", "SECRET_TOKEN"],
                "value": "raw-secret-in-export",
                "value_type": "secret",
            },
            {
                "id": "env-2",
                "name": "DIFY_SHOULD_SKIP",
                "selector": ["env", "DIFY_SHOULD_SKIP"],
                "value": "",
                "value_type": "string",
            },
        ],
        "graph": {
            "nodes": [
                {
                    "id": "1001",
                    "type": "custom",
                    "data": {
                        "type": "start",
                        "title": "Start",
                        "variables": [
                            {"variable": "text", "type": "text-input", "label": "text", "required": True}
                        ],
                    },
                },
                {
                    "id": "1002",
                    "type": "custom",
                    "data": {
                        "type": "code",
                        "title": "Transform Text",
                        "code_language": "python3",
                        "variables": [
                            {"variable": "text", "value_selector": ["1001", "text"], "value_type": "string"},
                            {"variable": "token", "value_selector": ["env", "SECRET_TOKEN"], "value_type": "string"},
                        ],
                        "outputs": {
                            "upper": {"type": "string", "children": None},
                            "has_token": {"type": "boolean", "children": None},
                        },
                        "code": (
                            "def main(text: str, token: str) -> dict:\n"
                            "    return {'upper': text.upper(), 'has_token': bool(token)}\n"
                        ),
                    },
                },
                {
                    "id": "1003",
                    "type": "custom",
                    "data": {
                        "type": "end",
                        "title": "End",
                        "outputs": [
                            {"variable": "upper", "value_selector": ["1002", "upper"]},
                        ],
                    },
                },
            ],
            "edges": [
                {
                    "id": "1001-source-1002-target",
                    "source": "1001",
                    "sourceHandle": "source",
                    "target": "1002",
                    "targetHandle": "target",
                    "type": "custom",
                    "data": {"sourceType": "start", "targetType": "code"},
                },
                {
                    "id": "1002-source-1003-target",
                    "source": "1002",
                    "sourceHandle": "source",
                    "target": "1003",
                    "targetHandle": "target",
                    "type": "custom",
                    "data": {"sourceType": "code", "targetType": "end"},
                },
            ],
        },
    },
}


class TestCliAndRoundtrip(unittest.TestCase):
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

    def test_version_and_help(self):
        for flag in ("--version", "-V"):
            res = self.runner.invoke(app, [flag])
            self.assertEqual(res.exit_code, 0)
            self.assertIn(f"difycult {__version__}", res.stdout)

        help_res = self.runner.invoke(app, ["--help"])
        self.assertEqual(help_res.exit_code, 0)
        for cmd in ("init", "list", "test", "lint", "build", "check", "e2e", "unpack", "download", "upload", "pull", "deploy"):
            self.assertIn(cmd, help_res.stdout)

    def test_init_and_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)
            res = self.runner.invoke(app, ["init"])
            self.assertEqual(res.exit_code, 0, res.stdout)
            self.assertTrue(os.path.isdir(os.path.join(tmp, "workflows")))
            self.assertTrue(os.path.isdir(os.path.join(tmp, "dist")))
            self.assertTrue(os.path.isfile(os.path.join(tmp, ".gitignore")))

            # Empty list
            res_list = self.runner.invoke(app, ["list"])
            self.assertEqual(res_list.exit_code, 0)
            self.assertIn("No workflows found", res_list.stdout)

            # Scaffold a workflow
            res_wf = self.runner.invoke(app, ["init", "my_wf"])
            self.assertEqual(res_wf.exit_code, 0, res_wf.stdout)
            wf_dir = os.path.join(tmp, "workflows", "my_wf")
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "tests", "run_unit_tests.py")))
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "e2e", "testcases.json")))
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, ".env.example")))

    def test_full_roundtrip_and_flag_ordering(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)
            export_yml = os.path.join(tmp, "export.yml")
            with open(export_yml, "w", encoding="utf-8") as f:
                yaml.safe_dump(SAMPLE_DSL, f, sort_keys=False)

            wfs_a = os.path.join(tmp, "ws_a", "workflows")
            dist_a = os.path.join(tmp, "ws_a", "dist")

            # Flags before subcommand
            r_unpack = self.runner.invoke(
                app, ["-w", wfs_a, "--dist-dir", dist_a, "unpack", "sample_wf", "--file", export_yml]
            )
            self.assertEqual(r_unpack.exit_code, 0, r_unpack.output)

            wf_dir = os.path.join(wfs_a, "sample_wf")
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "template.yml")))
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "nodes", "n1_transform_text.py")))
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "tests", "test_n1_transform_text.py")))

            # Template must blank env values
            with open(os.path.join(wf_dir, "template.yml"), encoding="utf-8") as f:
                tpl = yaml.safe_load(f)
            self.assertEqual(tpl["workflow"]["environment_variables"][0]["value"], "")

            # List workflows
            r_ls = self.runner.invoke(app, ["ls", "-w", wfs_a])
            self.assertEqual(r_ls.exit_code, 0, r_ls.output)
            self.assertIn("sample_wf", r_ls.stdout)
            self.assertIn("studio", r_ls.stdout)

            # Flags after subcommand: check (--no-inject-env)
            a_yml = os.path.join(tmp, "a.yml")
            r_check = self.runner.invoke(
                app, ["check", "sample_wf", "-w", wfs_a, "--dist-dir", dist_a, "--no-inject-env", "--out", a_yml]
            )
            self.assertEqual(r_check.exit_code, 0, r_check.output)
            self.assertTrue(os.path.isfile(a_yml))

            # Round-trip unpack into ws_b -> test -> lint -> build b.yml -> YAML must match a.yml
            wfs_b = os.path.join(tmp, "ws_b", "workflows")
            dist_b = os.path.join(tmp, "ws_b", "dist")
            b_yml = os.path.join(tmp, "b.yml")

            self.assertEqual(
                self.runner.invoke(app, ["unpack", "sample_wf", "--file", a_yml, "-w", wfs_b, "--dist-dir", dist_b]).exit_code,
                0,
            )
            self.assertEqual(self.runner.invoke(app, ["test", "sample_wf", "-w", wfs_b]).exit_code, 0)
            self.assertEqual(self.runner.invoke(app, ["lint", "sample_wf", "-w", wfs_b]).exit_code, 0)
            self.assertEqual(
                self.runner.invoke(
                    app, ["build", "sample_wf", "-w", wfs_b, "--dist-dir", dist_b, "--no-inject-env", "--out", b_yml]
                ).exit_code,
                0,
            )

            with open(a_yml, encoding="utf-8") as fa, open(b_yml, encoding="utf-8") as fb:
                self.assertEqual(yaml.safe_load(fa), yaml.safe_load(fb))

    def test_env_injection_and_test_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)
            export_yml = os.path.join(tmp, "export.yml")
            with open(export_yml, "w", encoding="utf-8") as f:
                yaml.safe_dump(SAMPLE_DSL, f, sort_keys=False)

            wfs = os.path.join(tmp, "workflows")
            dist = os.path.join(tmp, "dist")
            self.assertEqual(
                self.runner.invoke(app, ["unpack", "sample_wf", "--file", export_yml, "-w", wfs, "--dist-dir", dist]).exit_code,
                0,
            )

            # Write secrets to .env
            with open(os.path.join(wfs, "sample_wf", ".env"), "w", encoding="utf-8") as f:
                f.write("SECRET_TOKEN=injected-secret\nDIFY_SHOULD_SKIP=must-not-inject\n")

            # Remove run_unit_tests.py to test unittest discover fallback
            os.remove(os.path.join(wfs, "sample_wf", "tests", "run_unit_tests.py"))
            r_test = self.runner.invoke(app, ["test", "sample_wf", "-w", wfs, "-v"])
            self.assertEqual(r_test.exit_code, 0, r_test.output)

            # Build with inject-env (default)
            r_build = self.runner.invoke(app, ["build", "sample_wf", "-w", wfs, "--dist-dir", dist])
            self.assertEqual(r_build.exit_code, 0, r_build.output)
            out_path = os.path.join(dist, "sample_wf.yml")
            with open(out_path, encoding="utf-8") as f:
                built = yaml.safe_load(f)
            envs = {ev["name"]: ev["value"] for ev in built["workflow"]["environment_variables"]}
            self.assertEqual(envs["SECRET_TOKEN"], "injected-secret")
            self.assertEqual(envs["DIFY_SHOULD_SKIP"], "")

    def test_signature_mismatch_fails_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)
            export_yml = os.path.join(tmp, "export.yml")
            with open(export_yml, "w", encoding="utf-8") as f:
                yaml.safe_dump(SAMPLE_DSL, f, sort_keys=False)

            wfs = os.path.join(tmp, "workflows")
            dist = os.path.join(tmp, "dist")
            self.runner.invoke(app, ["unpack", "sample_wf", "--file", export_yml, "-w", wfs, "--dist-dir", dist])

            node_path = os.path.join(wfs, "sample_wf", "nodes", "n1_transform_text.py")
            with open(node_path, "w", encoding="utf-8") as f:
                f.write("def main(wrong_arg: str) -> dict:\n    return {'upper': wrong_arg, 'has_token': False}\n")

            r_build = self.runner.invoke(app, ["build", "sample_wf", "-w", wfs, "--dist-dir", dist])
            self.assertNotEqual(r_build.exit_code, 0)
            self.assertIn("Signature mismatch", r_build.output)


if __name__ == "__main__":
    unittest.main()
