"""Tests for `difycult setup`, `difycult update`, skill bundle, Antigravity linking, and skill sync."""
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import yaml

from difycult import __version__
from difycult._skills_check import (
    check_skills_version,
    discover_installed_skills,
    find_parent_workspace_skills,
    parse_skill_version,
)
from difycult.setup._antigravity import _strip_extended_prefix, link_skills_for_antigravity
from difycult.setup.cmd_setup import _run_captured, run_setup
from difycult.skills._bundle import SKILL_BUNDLE_DIR, get_bundled_skills_dir, list_bundled_skills

EXPECTED_SKILLS = [
    "difycult-deploy",
    "difycult-develop",
    "difycult-eval-llm",
    "difycult-eval-workflow",
    "difycult-local-env",
    "difycult-prompt",
    "difycult-scaffold",
    "difycult-skill",
    "difycult-test",
    "difycult-workflow",
]
REPO_ROOT = Path(__file__).resolve().parent.parent


class TestSetupAndSkills(unittest.TestCase):
    def test_bundled_skills_present(self):
        bundled_dir = get_bundled_skills_dir()
        self.assertIsNotNone(bundled_dir)
        self.assertEqual(bundled_dir, SKILL_BUNDLE_DIR)
        names = [p.name for p in list_bundled_skills()]
        self.assertEqual(names, EXPECTED_SKILLS)

    def test_captured_output_is_decoded_as_utf8(self):
        script = "import sys; sys.stdout.buffer.write('╝█'.encode('utf-8') + bytes([0x90]))"
        res = _run_captured([sys.executable, "-c", script])
        self.assertEqual(res.stdout, "╝█\ufffd")

    def test_cli_output_survives_a_legacy_code_page(self):
        env = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}
        with tempfile.TemporaryDirectory() as tmp:
            env["HOME"] = env["USERPROFILE"] = tmp
            env["PATH"] = tmp
            res = subprocess.run(
                [sys.executable, "-m", "difycult", "setup", "--cli-only"], env=env, cwd=tmp, capture_output=True
            )
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_setup_installs_cli_from_pypi(self):
        done = subprocess.CompletedProcess([], 0, stdout="", stderr="")
        with patch("difycult.setup.cmd_setup.shutil.which", return_value="/usr/bin/uv"):
            with patch("difycult.setup.cmd_setup.subprocess.run", return_value=done) as run, redirect_stdout(io.StringIO()):
                self.assertEqual(run_setup(cli_only=True), 0)
        self.assertEqual(run.call_args.args[0], ["/usr/bin/uv", "tool", "install", "--upgrade", "difycult"])

    def test_setup_workspace_falls_back_to_bundled_copy_when_npx_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp).resolve()
            ws = tmp_path / "workspace"
            fake_home = tmp_path / "home"
            ws.mkdir()
            fake_home.mkdir()
            with patch("difycult.setup.cmd_setup.shutil.which", return_value=None), redirect_stdout(io.StringIO()):
                rc = run_setup(workspace=True, skills_only=True, cwd=ws, home=fake_home)
            self.assertEqual(rc, 0)

            installed_dir = ws / ".agents" / "skills"
            for name in EXPECTED_SKILLS:
                self.assertTrue((installed_dir / name / "SKILL.md").is_file(), f"missing {name}")

            discovered = discover_installed_skills(cwd=ws, home=fake_home)
            self.assertEqual([d["name"] for d in discovered], EXPECTED_SKILLS)
            self.assertTrue(all(d["version"] == __version__ for d in discovered))

            sub_dir = ws / "nested" / "wf"
            sub_dir.mkdir(parents=True)
            self.assertEqual(find_parent_workspace_skills(sub_dir, home=fake_home), ws)

    def test_antigravity_symlink_mirror_and_pruning(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".gemini").mkdir()
            canonical = home / ".agents" / "skills"
            canonical.mkdir(parents=True)
            for name in ("difycult-workflow", "difycult-develop"):
                d = canonical / name
                d.mkdir()
                (d / "SKILL.md").write_text("---\nname: test\n---\n", encoding="utf-8")

            # Real directory must not be overwritten; stale link into canonical must be pruned.
            ide_dir = home / ".gemini" / "config" / "skills"
            ide_dir.mkdir(parents=True)
            real_custom = ide_dir / "custom-user-skill"
            real_custom.mkdir()
            stale_link = ide_dir / "difycult-old"
            os.symlink(canonical / "difycult-old", stale_link, target_is_directory=True)

            summary = link_skills_for_antigravity(home=home, skills_dir=canonical)
            self.assertEqual(len(summary), 2)
            self.assertTrue((ide_dir / "difycult-workflow" / "SKILL.md").is_file())
            self.assertTrue((home / ".gemini" / "antigravity-cli" / "skills" / "difycult-develop" / "SKILL.md").is_file())
            self.assertTrue(real_custom.is_dir())
            self.assertFalse(stale_link.is_symlink())

    def test_extended_length_prefix_is_stripped_from_link_targets(self):
        self.assertEqual(_strip_extended_prefix("\\\\?\\C:\\Users\\a"), "C:\\Users\\a")
        self.assertEqual(_strip_extended_prefix("\\\\?\\UNC\\server\\share"), "\\\\server\\share")
        self.assertEqual(_strip_extended_prefix("/home/a"), "/home/a")

    @unittest.skipUnless(
        os.name == "nt" and sys.version_info >= (3, 12), "junction detection needs Windows and Python 3.12+"
    )
    def test_antigravity_prunes_stale_junctions(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".gemini").mkdir()
            canonical = home / ".agents" / "skills"
            for name in ("difycult-workflow", "difycult-old"):
                (canonical / name).mkdir(parents=True)
                (canonical / name / "SKILL.md").write_text("---\nname: test\n---\n", encoding="utf-8")

            # Without Developer Mode, Windows refuses symlinks and the linker falls back to junctions.
            with patch("difycult.setup._antigravity.os.symlink", side_effect=OSError):
                link_skills_for_antigravity(home=home, skills_dir=canonical)
                ide_dir = home / ".gemini" / "config" / "skills"
                self.assertTrue((ide_dir / "difycult-old").is_junction())

                shutil.rmtree(canonical / "difycult-old")
                link_skills_for_antigravity(home=home, skills_dir=canonical)
            self.assertEqual([p.name for p in ide_dir.iterdir()], ["difycult-workflow"])

    def test_skills_version_drift_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            skill_dir = home / ".agents" / "skills" / "difycult-workflow"
            skill_dir.mkdir(parents=True)
            (skill_dir / "SKILL.md").write_text(
                "---\nname: difycult-workflow\nmetadata:\n  version: \"0.0.1\"\n---\n",
                encoding="utf-8",
            )
            self.assertEqual(parse_skill_version(skill_dir / "SKILL.md"), "0.0.1")

            err = io.StringIO()
            with redirect_stderr(err):
                check_skills_version(cwd=home, home=home, force=True)
            self.assertIn("Skills version mismatch", err.getvalue())
            self.assertIn("difycult update", err.getvalue())

    def test_skills_mirrored_and_versions_in_sync(self):
        top_skills = REPO_ROOT / "skills"
        bundled_skills = REPO_ROOT / "src" / "difycult" / "skills" / "data"

        def tree_files(root: Path) -> dict[str, bytes]:
            files: dict[str, bytes] = {}
            for p in sorted(root.rglob("*")):
                if p.is_file():
                    rel = p.relative_to(root).as_posix()
                    self.assertNotIn(".DS_Store", rel)
                    files[rel] = p.read_bytes()
            return files

        self.assertEqual(tree_files(top_skills), tree_files(bundled_skills))

        for name in EXPECTED_SKILLS:
            skill_root = bundled_skills / name
            skill_md = skill_root / "SKILL.md"
            text = skill_md.read_text(encoding="utf-8")
            parts = text.split("---", 2)
            fm = yaml.safe_load(parts[1])
            self.assertEqual(fm["name"], name)
            self.assertEqual(str(fm["metadata"]["version"]), __version__)
            for ref in re.findall(r"references/[A-Za-z0-9_.\-]+", text):
                self.assertTrue((skill_root / ref).is_file(), f"{name} references missing {ref}")

        for legacy in (
            "dify-code-node",
            "dify-dsl-edit",
            "dify-e2e",
            "dify-release",
            "dify-test-design",
            "dify-workflow-import",
            "difycult-llm",
            "difycult-eval",
        ):
            self.assertFalse((top_skills / legacy).exists())

        for manifest_rel in ("package.json", "plugin.json", ".claude-plugin/plugin.json", "gemini-extension.json"):
            doc = json.loads((REPO_ROOT / manifest_rel).read_text(encoding="utf-8"))
            self.assertEqual(doc["version"], __version__, f"version mismatch in {manifest_rel}")

    def test_graphon_extra_has_intel_macos_wheels(self):
        """Without wheels, installing the extra on an Intel Mac compiles llvmlite, which needs one exact LLVM version."""
        project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        numba = [r for r in project["optional-dependencies"]["graphon"] if r.startswith("numba")]
        self.assertEqual(len(numba), 1, "PyPI installs ignore uv.lock, so the extra itself must cap numba")
        spec, marker = numba[0].split(";")
        self.assertEqual(spec.strip(), "numba<0.63")
        self.assertIn("sys_platform == 'darwin' and platform_machine == 'x86_64'", marker)

        lock = tomllib.loads((REPO_ROOT / "uv.lock").read_text(encoding="utf-8"))
        for name in ("numba", "llvmlite"):
            wheels = [w["url"] for p in lock["package"] if p["name"] == name for w in p["wheels"]]
            # One tag per supported platform: the Intel cap must not cost the others their wheels.
            for platform in (r"macosx_\d+_\d+_x86_64", r"macosx_\d+_\d+_arm64", r"manylinux\S*_x86_64", "win_amd64"):
                for python in ("cp312", "cp313"):
                    with self.subTest(package=name, platform=platform, python=python):
                        self.assertTrue(any(re.search(rf"-{python}-{python}-{platform}\.whl$", url) for url in wheels))


if __name__ == "__main__":
    unittest.main()
