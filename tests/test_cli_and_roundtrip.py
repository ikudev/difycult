"""CLI tests and end-to-end init/unpack/test/lint/build round-trip tests."""
import os
import re
import subprocess
import sys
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
        for cmd in ("setup", "update", "info", "create", "scaffold", "test", "llm", "lint", "build", "check", "eval", "sync", "deploy"):
            self.assertIn(cmd, help_res.stdout)
        for removed in ("init", "e2e", "unpack", "download", "upload", "pull", "push"):
            self.assertIsNone(re.search(rf"^\│\s+{removed}\b", help_res.stdout, re.MULTILINE))
            self.assertNotEqual(self.runner.invoke(app, [removed]).exit_code, 0)
        self.assertNotEqual(self.runner.invoke(app, ["import"]).exit_code, 0)

        for args, subs in (
            (["scaffold"], ("create", "import", "unpack")),
            (["test"], ("run", "generate", "status", "evaluate")),
            (["llm"], ("status", "extract")),
            (["eval"], ("llm", "workflow")),
            (["eval", "llm"], ("generate", "run", "analyze", "compare")),
            (["eval", "workflow"], ("generate", "validate", "run", "analyze", "compare")),
            (["sync"], ("pull", "download", "upload", "unpack")),
        ):
            sub_help = self.runner.invoke(app, [*args, "--help"])
            self.assertEqual(sub_help.exit_code, 0, sub_help.output)
            for sub in subs:
                self.assertIn(sub, sub_help.stdout)

    def test_init_blank_in_target_dir_and_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)

            # 1) Blank create into an explicit directory
            target_dir = os.path.join(tmp, "my_wf")
            res = self.runner.invoke(app, ["create", target_dir])
            self.assertEqual(res.exit_code, 0, res.output)
            for rel in (
                "template.yml",
                ".gitignore",
                ".env",
                ".env.example",
                "nodes/__init__.py",
                "nodes/n1_main.py",
                "tests/__init__.py",
                "tests/test_n1_main.py",
                "e2e/testcases.json",
            ):
                self.assertTrue(os.path.isfile(os.path.join(target_dir, rel)), f"missing {rel}")
            self.assertFalse(os.path.exists(os.path.join(target_dir, "tests", "run_unit_tests.py")))
            self.assertFalse(os.path.exists(os.path.join(target_dir, "e2e", "__init__.py")))
            with open(os.path.join(target_dir, "nodes", "__init__.py"), encoding="utf-8") as f:
                self.assertNotIn("difycult", f.read())
            self.assertTrue(os.path.isdir(os.path.join(target_dir, "dist")))

            # Must run cleanly with bare `python -m unittest` without difycult on PYTHONPATH
            isolated_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
            bare_unit = subprocess.run(
                [sys.executable, "-S", "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py", "-t", "."],
                cwd=target_dir,
                env=isolated_env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(bare_unit.returncode, 0, bare_unit.stderr + bare_unit.stdout)

            # Must pass strict check immediately
            res_check = self.runner.invoke(app, ["check", "-C", target_dir, "--strict"])
            self.assertEqual(res_check.exit_code, 0, res_check.output)
            self.assertTrue(os.path.isfile(os.path.join(target_dir, "dist", "my_wf.yml")))

            # Re-running create must not overwrite existing template.yml or nodes/n1_main.py
            node_file = os.path.join(target_dir, "nodes", "n1_main.py")
            with open(node_file, "a", encoding="utf-8") as f:
                f.write("# user edit\n")
            res_reinit = self.runner.invoke(app, ["create", target_dir])
            self.assertEqual(res_reinit.exit_code, 0, res_reinit.output)
            with open(node_file, encoding="utf-8") as f:
                self.assertIn("# user edit", f.read())

            # 2) Blank create in CWD (.) and running check with no -C
            cwd_wf = os.path.join(tmp, "cwd_wf")
            os.makedirs(cwd_wf)
            os.chdir(cwd_wf)
            self.assertEqual(self.runner.invoke(app, ["create"]).exit_code, 0)
            res_cwd_check = self.runner.invoke(app, ["check", "--strict"])
            self.assertEqual(res_cwd_check.exit_code, 0, res_cwd_check.output)
            self.assertTrue(os.path.isfile(os.path.join(cwd_wf, "dist", "cwd_wf.yml")))

    def test_init_from_file_and_full_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)
            export_yml = os.path.join(tmp, "export.yml")
            with open(export_yml, "w", encoding="utf-8") as f:
                yaml.safe_dump(SAMPLE_DSL, f, sort_keys=False)

            wf_a = os.path.join(tmp, "ws_a")

            # Flags before subcommand
            r_init = self.runner.invoke(
                app, ["-C", wf_a, "create", "--from", export_yml]
            )
            self.assertEqual(r_init.exit_code, 0, r_init.output)

            self.assertTrue(os.path.isfile(os.path.join(wf_a, "template.yml")))
            self.assertTrue(os.path.isfile(os.path.join(wf_a, "nodes", "n1_transform_text.py")))
            self.assertTrue(os.path.isfile(os.path.join(wf_a, "tests", "test_n1_transform_text.py")))

            # Template must blank env values
            with open(os.path.join(wf_a, "template.yml"), encoding="utf-8") as f:
                tpl = yaml.safe_load(f)
            self.assertEqual(tpl["workflow"]["environment_variables"][0]["value"], "")

            # Flags after subcommand: check (--no-inject-env)
            a_yml = os.path.join(tmp, "a.yml")
            r_check = self.runner.invoke(
                app, ["check", "-C", wf_a, "--no-inject-env", "--out", a_yml]
            )
            self.assertEqual(r_check.exit_code, 0, r_check.output)
            self.assertTrue(os.path.isfile(a_yml))

            # Round-trip unpack into ws_b -> test -> lint -> build b.yml -> YAML must match a.yml
            wf_b = os.path.join(tmp, "ws_b")
            b_yml = os.path.join(tmp, "b.yml")

            self.assertEqual(
                self.runner.invoke(app, ["scaffold", "unpack", "-C", wf_b, "--file", a_yml]).exit_code,
                0,
            )
            self.assertEqual(self.runner.invoke(app, ["test", "run", "-C", wf_b]).exit_code, 0)
            self.assertEqual(self.runner.invoke(app, ["lint", "-C", wf_b]).exit_code, 0)
            self.assertEqual(
                self.runner.invoke(
                    app, ["build", "-C", wf_b, "--no-inject-env", "--out", b_yml]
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

            wf_dir = os.path.join(tmp, "sample_wf")
            self.assertEqual(
                self.runner.invoke(app, ["sync", "unpack", "-C", wf_dir, "--file", export_yml]).exit_code,
                0,
            )

            # Write secrets to .env
            with open(os.path.join(wf_dir, ".env"), "w", encoding="utf-8") as f:
                f.write("SECRET_TOKEN=injected-secret\nDIFY_SHOULD_SKIP=must-not-inject\n")

            # Built-in unittest discover runs directly with forwarded flags (e.g. -v)
            self.assertFalse(os.path.exists(os.path.join(wf_dir, "tests", "run_unit_tests.py")))
            r_test = self.runner.invoke(app, ["test", "run", "-C", wf_dir, "-v"])
            self.assertEqual(r_test.exit_code, 0, r_test.output)

            # Build with inject-env (default) -> <wf_dir>/dist/sample_wf.yml
            r_build = self.runner.invoke(app, ["build", "-C", wf_dir])
            self.assertEqual(r_build.exit_code, 0, r_build.output)
            out_path = os.path.join(wf_dir, "dist", "sample_wf.yml")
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

            wf_dir = os.path.join(tmp, "sample_wf")
            self.runner.invoke(app, ["scaffold", "unpack", "-C", wf_dir, "--file", export_yml])

            node_path = os.path.join(wf_dir, "nodes", "n1_transform_text.py")
            with open(node_path, "w", encoding="utf-8") as f:
                f.write("def main(wrong_arg: str) -> dict:\n    return {'upper': wrong_arg, 'has_token': False}\n")

            r_build = self.runner.invoke(app, ["build", "-C", wf_dir])
            self.assertNotEqual(r_build.exit_code, 0)
            self.assertIn("Signature mismatch", r_build.output)


if __name__ == "__main__":
    unittest.main()
