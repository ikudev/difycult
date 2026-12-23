"""Tests for workflow-dir path resolution and .env precedence in difycult.core.config."""
import contextlib
import os
import tempfile
import unittest

from difycult.core.config import (
    get_dist_dir,
    get_workflow_dir,
    get_workflow_name,
    load_workflow_env,
    require_workflow_dir,
    reset_dirs,
    resolve_dist_dir,
    resolve_workflow_dir,
    set_dist_dir,
    set_workflow_dir,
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
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            os.environ.pop("DIFYCULT_DIR", None)
            os.environ.pop("DIFYCULT_DIST_DIR", None)
            reset_dirs()

            # Not `tmp`: macOS resolves its symlink on chdir, and Windows may spell it with 8.3 short names.
            cwd = os.getcwd()
            self.assertEqual(resolve_workflow_dir(), cwd)
            self.assertEqual(resolve_dist_dir(), os.path.join(cwd, "dist"))
            self.assertEqual(get_workflow_dir(), cwd)
            self.assertEqual(get_dist_dir(), os.path.join(cwd, "dist"))
            self.assertEqual(get_workflow_name(), os.path.basename(cwd))

    def test_env_var_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_env = os.path.join(tmp, "custom_wf")
            dist_env = os.path.join(tmp, "custom_dist")
            os.environ["DIFYCULT_DIR"] = wf_env
            os.environ["DIFYCULT_DIST_DIR"] = dist_env
            reset_dirs()

            self.assertEqual(resolve_workflow_dir(), os.path.abspath(wf_env))
            self.assertEqual(resolve_dist_dir(), os.path.abspath(dist_env))

            # Explicit CLI path overrides env var and defaults dist under explicit wf dir
            explicit_wf = os.path.join(tmp, "explicit_wf")
            os.environ.pop("DIFYCULT_DIST_DIR", None)
            self.assertEqual(set_workflow_dir(explicit_wf), os.path.abspath(explicit_wf))
            self.assertEqual(resolve_dist_dir(workflow_dir=explicit_wf), os.path.abspath(os.path.join(explicit_wf, "dist")))

            explicit_dist = os.path.join(tmp, "explicit_dist")
            self.assertEqual(set_dist_dir(explicit_dist), os.path.abspath(explicit_dist))

    def test_dotenv_precedence(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            cwd_dir = os.path.join(tmp, "caller")
            wf_dir = os.path.join(tmp, "demo_wf")
            os.makedirs(cwd_dir)
            os.makedirs(wf_dir)
            os.chdir(cwd_dir)

            with open(os.path.join(cwd_dir, ".env"), "w", encoding="utf-8") as f:
                f.write("SHARED_KEY=from_cwd\nCWD_ONLY='cwd_val'\nSHELL_KEY=from_cwd\n")
            with open(os.path.join(wf_dir, ".env"), "w", encoding="utf-8") as f:
                f.write('SHARED_KEY="from_workflow"\nWF_ONLY=wf_val\nSHELL_KEY=from_workflow\n')

            os.environ["SHELL_KEY"] = "from_shell"
            for k in ("SHARED_KEY", "CWD_ONLY", "WF_ONLY"):
                os.environ.pop(k, None)

            merged = load_workflow_env(wf_dir)
            self.assertEqual(os.environ["SHELL_KEY"], "from_shell")
            self.assertEqual(os.environ["SHARED_KEY"], "from_workflow")
            self.assertEqual(os.environ["CWD_ONLY"], "cwd_val")
            self.assertEqual(os.environ["WF_ONLY"], "wf_val")
            self.assertEqual(merged["SHARED_KEY"], "from_workflow")

    def test_require_workflow_dir_missing_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                require_workflow_dir(os.path.join(tmp, "nonexistent"))


if __name__ == "__main__":
    unittest.main()
