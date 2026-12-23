"""Tests for hard-coded key detection, `.env` ignore checks, and uploads with empty environment variables."""
import json
import os
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import yaml
from typer.testing import CliRunner

from difycult.cli import app
from difycult.core.config import reset_dirs
from difycult.dev.lint import lint_workflow_dir
from difycult.dev.secrets import find_hardcoded_keys, unignored_env_files

# Assembled at run time so that secret scanners don't flag this file.
FAKE_KEY = "sk-" + "a1B2c3D4" * 4
FAKE_VALUE = "q9" + "Zx81kd02mfPw"


def _env_var(name: str, value_type: str = "secret") -> dict:
    return {"id": f"id-{name}", "name": name, "selector": ["env", name], "value": "", "value_type": value_type}


class _WorkflowCase(unittest.TestCase):
    def setUp(self):
        self.runner = CliRunner()
        self._orig_env = os.environ.copy()
        reset_dirs()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.wf_dir = os.path.join(tmp.name, "wf")
        self.run_cli("create", self.wf_dir)
        self.template = os.path.join(self.wf_dir, "template.yml")

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._orig_env)
        reset_dirs()

    def run_cli(self, *args: str, code: int = 0):
        # Commands load `.env` into os.environ, where values left by an earlier command or test would win.
        os.environ.clear()
        os.environ.update({k: v for k, v in self._orig_env.items() if not k.startswith("DIFY") and k not in ("SERVICE_KEY", "MODE")})
        res = self.runner.invoke(app, list(args))
        self.assertEqual(res.exit_code, code, res.output)
        return res

    def write(self, rel: str, text: str) -> None:
        with open(os.path.join(self.wf_dir, rel), "w", encoding="utf-8") as f:
            f.write(text)

    def edit_template(self, change) -> None:
        with open(self.template, encoding="utf-8") as f:
            dsl = yaml.safe_load(f)
        change(dsl["workflow"])
        with open(self.template, "w", encoding="utf-8") as f:
            yaml.safe_dump(dsl, f, sort_keys=False)

    def warnings(self) -> str:
        errors, warnings = lint_workflow_dir(self.wf_dir)
        self.assertEqual(errors, [])
        return "\n".join(warnings)


class TestEmptyEnvironmentVariables(_WorkflowCase):
    def setUp(self):
        super().setUp()
        self.edit_template(
            lambda wf: wf.update(environment_variables=[_env_var("SERVICE_KEY"), _env_var("MODE", "string")])
        )

    def write_env(self, **values: str) -> None:
        self.write(".env", "".join(f"{k}={v}\n" for k, v in {"DIFY_CONSOLE_TOKEN": "t", **values}.items()))

    def upload(self, *args: str, code: int = 0):
        """Run a command against a fake Console API; return the result and the values Dify was sent."""
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b'{"status": "completed", "app_id": "app-1"}'
        with patch("urllib.request.urlopen", return_value=response) as urlopen:
            res = self.run_cli(*args, "-C", self.wf_dir, "--app-id", "app-1", code=code)
        if not urlopen.called:
            return res, None
        dsl = yaml.safe_load(json.loads(urlopen.call_args.args[0].data)["yaml_content"])
        return res, {ev["name"]: ev["value"] for ev in dsl["workflow"]["environment_variables"]}

    def test_deploy_stops_and_names_only_the_empty_variable(self):
        self.write_env(SERVICE_KEY="", MODE="fast")
        res, sent = self.upload("deploy", code=1)
        self.assertIsNone(sent)
        self.assertIn("with no value: SERVICE_KEY.", res.output)

    def test_deploy_sends_complete_values(self):
        self.write_env(SERVICE_KEY="v1", MODE="fast")
        _, sent = self.upload("deploy")
        self.assertEqual(sent, {"SERVICE_KEY": "v1", "MODE": "fast"})

    def test_allow_empty_covers_only_the_named_variable(self):
        self.write_env(SERVICE_KEY="v1")
        _, sent = self.upload("deploy", "--allow-empty", "MODE")
        self.assertEqual(sent, {"SERVICE_KEY": "v1", "MODE": ""})

        self.write_env()
        res, sent = self.upload("deploy", "--allow-empty", "MODE", code=1)
        self.assertIsNone(sent)
        self.assertIn("with no value: SERVICE_KEY.", res.output)

    def test_no_inject_env_stops_even_when_env_is_complete(self):
        self.write_env(SERVICE_KEY="v1", MODE="fast")
        res, sent = self.upload("deploy", "--no-inject-env", code=1)
        self.assertIsNone(sent)
        self.assertIn("SERVICE_KEY, MODE", res.output)

    def test_sync_upload_checks_yaml_and_ifpkg(self):
        self.write_env(SERVICE_KEY="v1")
        for fmt in ("yaml", "ifpkg"):
            with self.subTest(fmt=fmt):
                self.run_cli("build", "-C", self.wf_dir, "--format", fmt)
                built = os.path.join(self.wf_dir, "dist", "wf.yml" if fmt == "yaml" else "wf.ifpkg")
                res, sent = self.upload("sync", "upload", "--file", built, code=1)
                self.assertIsNone(sent)
                self.assertIn("with no value: MODE.", res.output)
        _, sent = self.upload("sync", "upload", "--file", os.path.join(self.wf_dir, "dist", "wf.yml"), "--allow-empty", "MODE")
        self.assertEqual(sent["MODE"], "")

    def test_dry_run_warns_but_still_builds(self):
        self.write_env(MODE="fast")
        res, sent = self.upload("deploy", "--dry-run")
        self.assertIsNone(sent)
        self.assertIn("A real deploy would stop here", res.output)
        self.assertIn("SERVICE_KEY", res.output)

    def test_reserved_name_is_explained(self):
        self.edit_template(lambda wf: wf.update(environment_variables=[_env_var("DIFY_MINE")]))
        self.write_env(DIFY_MINE="v1")
        res, sent = self.upload("deploy", code=1)
        self.assertIsNone(sent)
        self.assertIn("rename", res.output)


class TestHardcodedKeys(_WorkflowCase):
    def test_reports_where_without_printing_the_key(self):
        self.write("nodes/n1_main.py", f'API_KEY = "{FAKE_VALUE}"\n\n\ndef main(text: str) -> dict:\n    return {{"result": text}}\n')
        os.makedirs(os.path.join(self.wf_dir, "prompts"), exist_ok=True)
        self.write("prompts/a.prompt", f"Hello\nUse {FAKE_KEY} to sign in.\n")

        def add_nodes(wf):
            wf["graph"]["nodes"] += [
                {"id": "2001", "data": {
                    "type": "http-request", "title": "Call", "url": f"https://x.test/?api_key={FAKE_VALUE}",
                    "authorization": {"type": "api-key", "config": {"type": "bearer", "api_key": "letters-only"}},
                    "headers": f"Accept:text/plain\nX-Api-Key:{FAKE_VALUE}", "params": "",
                    "body": {"type": "form-data", "data": [{"key": "password", "type": "text", "value": FAKE_VALUE}]},
                }},
                {"id": "2002", "data": {
                    "type": "tool", "title": "Tool", "tool_parameters": {"token": {"type": "constant", "value": FAKE_VALUE}},
                }},
            ]

        self.edit_template(add_nodes)
        out = self.warnings()
        for where in (
            "nodes/n1_main.py:1:",
            "prompts/a.prompt:2:",
            "[2001] 'Call' url:",
            "[2001] 'Call' authorization.config.api_key:",
            "[2001] 'Call' headers line 2:",
            "[2001] 'Call' body.data[0].value:",
            "[2002] 'Tool' tool_parameters.token.value:",
        ):
            self.assertIn(where, out)
        self.assertEqual(out.count("possible hard-coded"), 7, out)
        for secret in (FAKE_KEY, FAKE_VALUE, "letters-only"):
            self.assertNotIn(secret, out)

    def test_references_and_placeholders_are_not_reported(self):
        def add_node(wf):
            wf["environment_variables"] = [_env_var("SERVICE_KEY")]
            wf["graph"]["nodes"].append({"id": "2001", "data": {
                "type": "http-request", "title": "Call", "url": "https://x.test/v1?token={{#1001.text#}}",
                "authorization": {"type": "api-key", "config": {"type": "bearer", "api_key": "{{#env.SERVICE_KEY#}}"}},
                "headers": "Authorization:Bearer {{#env.SERVICE_KEY#}}\nContent-Type:application/json",
                "body": {"type": "json", "data": [{"type": "text", "value": '{"token": "{{#env.SERVICE_KEY#}}", "max_tokens": 4096}'}]},
            }})

        self.edit_template(add_node)
        self.assertNotIn("hard-coded", self.warnings())

        for line in (
            'api_key = os.environ["SERVICE_API_KEY_2"]',
            'headers = {"Authorization": f"Bearer {token1}"}',
            'key = {"api_key": "SERVICE_API_KEY_2"}',
            'def main(api_key: str, token: str = "") -> dict:',
            'token = response_2.json()["token"]',
            'api_key = "your-api-key-123"',
            'token_url = "https://auth.test/oauth2/token"',
            "max_tokens = 4096",
        ):
            with self.subTest(line=line):
                self.assertEqual(find_hardcoded_keys(line, bare_min_length=None), [])


class TestEnvFilesIgnored(_WorkflowCase):
    def git(self, *args: str) -> None:
        subprocess.run(["git", *args], cwd=self.wf_dir, check=True, capture_output=True)

    def test_generated_gitignore_covers_backups_but_not_the_example(self):
        self.write(".env.remote.bak", "KEY=1\n")
        self.assertEqual(unignored_env_files(self.wf_dir), [])
        self.git("init", "-q")
        self.assertEqual(unignored_env_files(self.wf_dir), [])
        self.git("add", ".")
        listed = subprocess.run(["git", "ls-files"], cwd=self.wf_dir, check=True, capture_output=True, text=True).stdout.split()
        self.assertEqual([n for n in listed if n.startswith(".env")], [".env.example"])

    def test_gap_is_found_with_and_without_a_repository(self):
        self.write(".env.remote.bak", "KEY=1\n")
        for in_repo in (False, True):
            if in_repo:
                self.git("init", "-q")
            for rules, expected in (
                ("dist/\n", [".env", ".env.remote.bak"]),
                (".env\n", [".env.remote.bak"]),
                (".env*\n!.env.example\n", []),
                (".env*\n!.env\n", [".env"]),
            ):
                with self.subTest(in_repo=in_repo, rules=rules):
                    self.write(".gitignore", rules)
                    self.assertEqual(unignored_env_files(self.wf_dir), expected)

    def test_committed_env_file_is_reported_even_if_ignored(self):
        self.git("init", "-q")
        self.git("add", "-f", ".env")
        self.assertEqual(unignored_env_files(self.wf_dir), [".env"])

    def test_create_unpack_and_lint_warn_about_an_existing_gitignore(self):
        self.write(".gitignore", "dist/\n")
        self.assertIn(".env holds secrets", self.warnings())
        self.assertIn(".env holds secrets", self.run_cli("create", self.wf_dir).output)
        self.run_cli("build", "-C", self.wf_dir)
        self.assertIn(".env holds secrets", self.run_cli("sync", "unpack", "-C", self.wf_dir).output)
        with open(os.path.join(self.wf_dir, ".gitignore"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "dist/\n")


if __name__ == "__main__":
    unittest.main()
