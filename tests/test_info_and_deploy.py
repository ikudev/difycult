"""Tests for `difycult info` and `difycult deploy --dry-run`."""
import contextlib
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from typer.testing import CliRunner

from difycult import __version__
from difycult.cli import app
from difycult.core.config import reset_dirs


class TestInfoAndDeploy(unittest.TestCase):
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

    def test_info_outside_and_inside_project_without_leaking_secrets(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            # Outside a workflow dir
            res_empty = self.runner.invoke(app, ["info", "--json", "-C", tmp])
            self.assertEqual(res_empty.exit_code, 0, res_empty.output)
            empty_data = json.loads(res_empty.stdout)
            self.assertEqual(empty_data["cli_version"], __version__)
            self.assertFalse(empty_data["has_project"])

            # Create a workflow dir and populate .env + .difycult-spec.md + make_template.py
            wf_dir = os.path.join(tmp, "demo_wf")
            self.assertEqual(self.runner.invoke(app, ["create", wf_dir]).exit_code, 0)

            secret_workflow_key = "app-SUPERSECRET-WORKFLOW-KEY"
            secret_console_token = "console-SUPERSECRET-TOKEN"
            with open(os.path.join(wf_dir, ".env"), "w", encoding="utf-8") as f:
                f.write(
                    "DIFY_BASE_URL=https://api.dify.ai/v1\n"
                    f"DIFY_WORKFLOW_API_KEY={secret_workflow_key}\n"
                    "DIFY_CONSOLE_API_URL=https://cloud.dify.ai/console/api\n"
                    f"DIFY_CONSOLE_TOKEN={secret_console_token}\n"
                    "DIFY_APP_ID=app-123\n"
                )
            with open(os.path.join(wf_dir, ".difycult-spec.md"), "w", encoding="utf-8") as f:
                f.write("# Spec\n")
            with open(os.path.join(wf_dir, "make_template.py"), "w", encoding="utf-8") as f:
                f.write("# generator\n")

            res_proj = self.runner.invoke(app, ["info", "--json", "-C", wf_dir])
            self.assertEqual(res_proj.exit_code, 0, res_proj.output)
            self.assertNotIn(secret_workflow_key, res_proj.stdout)
            self.assertNotIn(secret_console_token, res_proj.stdout)

            data = json.loads(res_proj.stdout)
            self.assertTrue(data["has_project"])
            self.assertEqual(data["authoring_mode"], "generated")
            self.assertTrue(data["has_spec"])
            self.assertTrue(data["has_testcases"])
            self.assertEqual(data["start_inputs"], ["text"])
            self.assertEqual(data["end_outputs"], ["result"])
            self.assertTrue(data["env_readiness"]["workflow_api_ready"])
            self.assertTrue(data["env_readiness"]["console_api_ready"])

            res_human = self.runner.invoke(app, ["info", "-C", wf_dir])
            self.assertEqual(res_human.exit_code, 0, res_human.output)
            self.assertNotIn(secret_workflow_key, res_human.stdout)
            self.assertIn("Workflow API:     ready", res_human.stdout)

    def test_deploy_dry_run_skips_network_and_builds_dsl(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = os.path.join(tmp, "demo_wf")
            self.assertEqual(self.runner.invoke(app, ["create", wf_dir]).exit_code, 0)

            with patch("urllib.request.urlopen", side_effect=AssertionError("Must not call network on --dry-run")):
                res = self.runner.invoke(app, ["deploy", "-C", wf_dir, "--dry-run", "--app-id", "app-999"])
            self.assertEqual(res.exit_code, 0, res.output)
            self.assertIn("Dry run complete", res.stdout)
            self.assertIn("app-999", res.stdout)
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "dist", "demo_wf.yml")))


if __name__ == "__main__":
    unittest.main()
