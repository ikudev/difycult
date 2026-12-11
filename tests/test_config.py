"""Tests for CWD-relative path resolution and .env precedence in difycult.core.config."""
import os
import tempfile
import unittest

from difycult.core.config import (
    get_dist_dir,
    get_workflow_dir,
    get_workflows_dir,
    load_workflow_env,
    reset_dirs,
    resolve_dist_dir,
    resolve_workflows_dir,
    set_dist_dir,
    set_workflows_dir,
)


class TestConfigPaths(unittest.TestCase):
    def setUp(self):
        self._orig_cwd = os.getcwd()
        self._orig_env = os.environ.copy()
        reset_dirs()

    def tearDown(self):
        os.chdir(self._orig_cwd)
        os.environ.clear()
        os.environ.update(self._orig_env)
        reset_dirs()

    def test_defaults_resolve_relative_to_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)
            os.environ.pop("DIFYCULT_WORKFLOWS_DIR", None)
            os.environ.pop("DIFYCULT_DIST_DIR", None)
            reset_dirs()

            self.assertEqual(resolve_workflows_dir(), os.path.realpath(os.path.join(tmp, "workflows")))
            self.assertEqual(resolve_dist_dir(), os.path.realpath(os.path.join(tmp, "dist")))
            self.assertEqual(get_workflows_dir(), os.path.realpath(os.path.join(tmp, "workflows")))
            self.assertEqual(get_dist_dir(), os.path.realpath(os.path.join(tmp, "dist")))

    def test_env_var_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_env = os.path.join(tmp, "custom_wf")
            dist_env = os.path.join(tmp, "custom_dist")
            os.environ["DIFYCULT_WORKFLOWS_DIR"] = wf_env
            os.environ["DIFYCULT_DIST_DIR"] = dist_env
            reset_dirs()

            self.assertEqual(resolve_workflows_dir(), os.path.abspath(wf_env))
            self.assertEqual(resolve_dist_dir(), os.path.abspath(dist_env))

            # Explicit CLI path overrides env var
            explicit_wf = os.path.join(tmp, "explicit_wf")
            explicit_dist = os.path.join(tmp, "explicit_dist")
            self.assertEqual(set_workflows_dir(explicit_wf), os.path.abspath(explicit_wf))
            self.assertEqual(set_dist_dir(explicit_dist), os.path.abspath(explicit_dist))

    def test_dotenv_precedence(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)
            wf_root = os.path.join(tmp, "workflows")
            wf_dir = os.path.join(wf_root, "demo")
            os.makedirs(wf_dir)

            with open(os.path.join(tmp, ".env"), "w", encoding="utf-8") as f:
                f.write("SHARED_KEY=from_root\nROOT_ONLY='root_val'\nSHELL_KEY=from_root\n")
            with open(os.path.join(wf_dir, ".env"), "w", encoding="utf-8") as f:
                f.write('SHARED_KEY="from_workflow"\nWF_ONLY=wf_val\nSHELL_KEY=from_workflow\n')

            os.environ["SHELL_KEY"] = "from_shell"
            for k in ("SHARED_KEY", "ROOT_ONLY", "WF_ONLY"):
                os.environ.pop(k, None)

            merged = load_workflow_env("demo", workflows_dir=wf_root)
            self.assertEqual(os.environ["SHELL_KEY"], "from_shell")
            self.assertEqual(os.environ["SHARED_KEY"], "from_workflow")
            self.assertEqual(os.environ["ROOT_ONLY"], "root_val")
            self.assertEqual(os.environ["WF_ONLY"], "wf_val")
            self.assertEqual(merged["SHARED_KEY"], "from_workflow")

    def test_get_workflow_dir_missing_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                get_workflow_dir("nonexistent", workflows_dir=tmp)


if __name__ == "__main__":
    unittest.main()
