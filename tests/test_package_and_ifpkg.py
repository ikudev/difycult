"""Tests for loading, importing, unpacking, downloading, and uploading Dify DSL and .ifpkg files."""
import contextlib
import copy
import hashlib
import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import yaml
from typer.testing import CliRunner

from difycult.cli import app
from difycult.core.config import reset_dirs
from difycult.core.dify_api import get_console_config
from difycult.core.package import derive_workflow_name, load_dify_source
from difycult.core.template_builder import extract_layout, load_dsl, load_tool_shapes
from test_cli_and_roundtrip import SAMPLE_DSL


def _build_ifpkg_bytes(
    dsl: dict,
    *,
    format_name: str = "dify.app",
    format_version: int = 2,
    app_path: str = "app.yaml",
    workflow_tools: list[dict] | None = None,
    icons: list[dict] | None = None,
    agent_resources: dict | None = None,
    tamper_sha: bool = False,
    tamper_size: bool = False,
    extra_members: dict[str, bytes] | None = None,
) -> bytes:
    """Construct a valid Dify .ifpkg ZIP archive in memory."""
    app_bytes = yaml.safe_dump(dsl, sort_keys=False, allow_unicode=True).encode("utf-8")
    app_sha = hashlib.sha256(app_bytes).hexdigest()
    if tamper_sha:
        app_sha = "0" * 64
    app_size = len(app_bytes) + (10 if tamper_size else 0)

    manifest: dict = {
        "format": format_name,
        "format_version": format_version,
        "apps": [{"path": app_path, "size": app_size, "sha256": app_sha}],
    }
    if icons:
        manifest["icons"] = icons
    if agent_resources:
        manifest["agent_resources"] = agent_resources

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(app_path, app_bytes)

        if icons:
            for icon in icons:
                zf.writestr(icon["path"], icon["bytes"])

        if workflow_tools:
            manifest_tools = []
            for idx, tool in enumerate(workflow_tools, start=1):
                rid = tool.get("id", f"w_{idx:06d}")
                tpath = tool.get("path", f"{rid}.ifpkg")
                tool_bytes = _build_ifpkg_bytes(tool["dsl"], format_version=2)
                zf.writestr(tpath, tool_bytes)
                manifest_tools.append(
                    {
                        "id": rid,
                        "path": tpath,
                        "size": len(tool_bytes),
                        "sha256": hashlib.sha256(tool_bytes).hexdigest(),
                        "provider_id": tool.get("provider_id", "11111111-1111-1111-1111-111111111111"),
                        "name": tool.get("name", f"tool_{idx}"),
                        "label": tool.get("label", f"Tool {idx}"),
                    }
                )
            manifest["workflow_tools"] = manifest_tools

        if extra_members:
            for name, content in extra_members.items():
                zf.writestr(name, content)

        zf.writestr("manifest.yaml", yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True))

    return buf.getvalue()


class _FakeHTTPResponse:
    def __init__(self, body: bytes, headers: dict[str, str] | None = None):
        self._body = body
        self.headers = headers or {}

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class TestPackageAndIfpkg(unittest.TestCase):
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

    def test_load_dsl_and_ifpkg_versions(self):
        with tempfile.TemporaryDirectory() as tmp:
            yaml_path = os.path.join(tmp, "sample.yaml")
            with open(yaml_path, "wb") as f:
                f.write(b"\xef\xbb\xbf" + yaml.safe_dump(SAMPLE_DSL, sort_keys=False).encode("utf-8"))
            loaded_yaml = load_dify_source(yaml_path)
            self.assertEqual(loaded_yaml.source_format, "dsl")
            self.assertEqual(loaded_yaml.dsl["app"]["name"], "sample_wf")

            v1_path = os.path.join(tmp, "v1.ifpkg")
            with open(v1_path, "wb") as f:
                f.write(_build_ifpkg_bytes(SAMPLE_DSL, format_version=1))
            loaded_v1 = load_dify_source(v1_path)
            self.assertEqual(loaded_v1.source_format, "ifpkg")
            self.assertEqual(loaded_v1.format_version, 1)
            self.assertEqual(loaded_v1.dsl, SAMPLE_DSL)

            tool_dsl = copy.deepcopy(SAMPLE_DSL)
            tool_dsl["app"]["name"] = "Helper Tool"
            icon_bytes = b"\x89PNG\r\n\x1a\nfake"
            v2_bytes = _build_ifpkg_bytes(
                SAMPLE_DSL,
                format_version=2,
                icons=[
                    {
                        "id": "i_000001",
                        "path": "i_000001.png",
                        "size": len(icon_bytes),
                        "sha256": hashlib.sha256(icon_bytes).hexdigest(),
                        "bytes": icon_bytes,
                    }
                ],
                agent_resources={"agent_1": {"skills": [], "files": []}},
                workflow_tools=[{"name": "helper_tool", "label": "Helper Tool", "dsl": tool_dsl}],
            )
            v2_path = os.path.join(tmp, "v2.ifpkg")
            with open(v2_path, "wb") as f:
                f.write(v2_bytes)
            loaded_v2 = load_dify_source(v2_path)
            self.assertEqual(loaded_v2.format_version, 2)
            self.assertEqual(loaded_v2.icon_paths, ["i_000001.png"])
            self.assertEqual(loaded_v2.agent_resource_refs, ["agent_1"])
            self.assertEqual(len(loaded_v2.workflow_tools), 1)
            self.assertEqual(loaded_v2.workflow_tools[0].name, "helper_tool")
            self.assertEqual(loaded_v2.workflow_tools[0].dsl["app"]["name"], "Helper Tool")

    def test_ifpkg_validation_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad_zip = os.path.join(tmp, "corrupt.ifpkg")
            with open(bad_zip, "wb") as f:
                f.write(b"not a zip")
            with self.assertRaisesRegex(ValueError, "not a valid ZIP"):
                load_dify_source(bad_zip)

            missing_manifest = os.path.join(tmp, "no_manifest.ifpkg")
            with zipfile.ZipFile(missing_manifest, "w") as zf:
                zf.writestr("app.yaml", "kind: app\n")
            with self.assertRaisesRegex(ValueError, "missing manifest.yaml"):
                load_dify_source(missing_manifest)

            roster_pkg = os.path.join(tmp, "roster.ifpkg")
            with open(roster_pkg, "wb") as f:
                f.write(_build_ifpkg_bytes(SAMPLE_DSL, format_name="dify.roster-agent", format_version=1))
            with self.assertRaisesRegex(ValueError, "Roster Agent"):
                load_dify_source(roster_pkg)

            bad_sha = os.path.join(tmp, "bad_sha.ifpkg")
            with open(bad_sha, "wb") as f:
                f.write(_build_ifpkg_bytes(SAMPLE_DSL, tamper_sha=True))
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                load_dify_source(bad_sha)

            bad_size = os.path.join(tmp, "bad_size.ifpkg")
            with open(bad_size, "wb") as f:
                f.write(_build_ifpkg_bytes(SAMPLE_DSL, tamper_size=True))
            with self.assertRaisesRegex(ValueError, "Size mismatch"):
                load_dify_source(bad_size)

            zip_slip = os.path.join(tmp, "slip.ifpkg")
            with open(zip_slip, "wb") as f:
                f.write(_build_ifpkg_bytes(SAMPLE_DSL, extra_members={"../escape.txt": b"boom"}))
            with self.assertRaisesRegex(ValueError, "Unsafe archive member path"):
                load_dify_source(zip_slip)

            non_mapping = os.path.join(tmp, "list.yml")
            with open(non_mapping, "w", encoding="utf-8") as f:
                f.write("- just\n- a list\n")
            with self.assertRaisesRegex(ValueError, "YAML mapping"):
                load_dify_source(non_mapping)

            non_ascii_dsl = copy.deepcopy(SAMPLE_DSL)
            non_ascii_dsl["app"]["name"] = "日本語アプリ"
            non_ascii_yml = os.path.join(tmp, "日本語.yml")
            with open(non_ascii_yml, "w", encoding="utf-8") as f:
                yaml.safe_dump(non_ascii_dsl, f, allow_unicode=True)
            loaded = load_dify_source(non_ascii_yml)
            with self.assertRaisesRegex(ValueError, "Could not derive"):
                derive_workflow_name(loaded)

    def test_init_from_ifpkg_with_tools_and_cwd_default(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            dsl = copy.deepcopy(SAMPLE_DSL)
            dsl["app"]["name"] = "My Sample App"
            tool_dsl = copy.deepcopy(SAMPLE_DSL)
            tool_dsl["app"]["name"] = "Sub Workflow"

            pkg_path = os.path.join(tmp, "export.ifpkg")
            with open(pkg_path, "wb") as f:
                f.write(
                    _build_ifpkg_bytes(
                        dsl,
                        format_version=2,
                        workflow_tools=[{"name": "sub_tool", "label": "Sub Tool", "dsl": tool_dsl}],
                    )
                )

            # 1) `difycult create <dir> --from <file>` without --include-tools skips tools/ and prints hint
            first_dir = os.path.join(tmp, "my_sample_app")
            r1 = self.runner.invoke(app, ["create", first_dir, "--from", pkg_path])
            self.assertEqual(r1.exit_code, 0, r1.output)
            self.assertTrue(os.path.isfile(os.path.join(first_dir, "template.yml")))
            self.assertTrue(os.path.isdir(os.path.join(first_dir, "dist")))
            self.assertFalse(os.path.exists(os.path.join(first_dir, "tools", "sub_tool")))
            self.assertIn("--include-tools", r1.output)

            # 2) `difycult scaffold import <file> <dir> --include-tools` unpacks tools under <dir>/tools/
            custom_dir = os.path.join(tmp, "custom_main")
            r2 = self.runner.invoke(
                app, ["scaffold", "import", pkg_path, custom_dir, "--include-tools"]
            )
            self.assertEqual(r2.exit_code, 0, r2.output)
            self.assertTrue(os.path.isfile(os.path.join(custom_dir, "template.yml")))
            tool_dir = os.path.join(custom_dir, "tools", "sub_tool")
            self.assertTrue(os.path.isfile(os.path.join(tool_dir, "template.yml")))
            r_tool_check = self.runner.invoke(app, ["check", "-C", tool_dir, "--no-inject-env"])
            self.assertEqual(r_tool_check.exit_code, 0, r_tool_check.output)

            # 3) `difycult create --from <file.yml>` with no directory argument initializes CWD (.)
            cwd_wf = os.path.join(tmp, "cwd_from_yml")
            os.makedirs(cwd_wf)
            os.chdir(cwd_wf)
            yml_path = os.path.join(tmp, "plain.yml")
            with open(yml_path, "w", encoding="utf-8") as f:
                yaml.safe_dump(dsl, f, allow_unicode=True)
            r3 = self.runner.invoke(app, ["create", "--from", yml_path])
            self.assertEqual(r3.exit_code, 0, r3.output)
            self.assertTrue(os.path.isfile(os.path.join(cwd_wf, "template.yml")))
            self.assertTrue(os.path.isdir(os.path.join(cwd_wf, "dist")))

    def test_unpack_ifpkg_full_roundtrip_and_default_dist_discovery(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            wf_dir = os.path.join(tmp, "sample_wf")
            dist_dir = os.path.join(wf_dir, "dist")
            os.makedirs(dist_dir, exist_ok=True)

            # Place <name>.ifpkg in <wf_dir>/dist/ and omit --file to test default discovery
            pkg_in_dist = os.path.join(dist_dir, "sample_wf.ifpkg")
            with open(pkg_in_dist, "wb") as f:
                f.write(_build_ifpkg_bytes(SAMPLE_DSL, format_version=2))

            r_unpack = self.runner.invoke(app, ["scaffold", "unpack", "-C", wf_dir])
            self.assertEqual(r_unpack.exit_code, 0, r_unpack.output)

            out_yml = os.path.join(tmp, "rebuilt.yml")
            r_check = self.runner.invoke(
                app, ["check", "-C", wf_dir, "--no-inject-env", "--out", out_yml]
            )
            self.assertEqual(r_check.exit_code, 0, r_check.output)

            expected = copy.deepcopy(SAMPLE_DSL)
            for ev in expected["workflow"]["environment_variables"]:
                ev["value"] = ""
            with open(out_yml, encoding="utf-8") as f:
                self.assertEqual(yaml.safe_load(f), expected)

    def test_template_builder_reads_ifpkg(self):
        with tempfile.TemporaryDirectory() as tmp:
            dsl = copy.deepcopy(SAMPLE_DSL)
            dsl["workflow"]["graph"]["nodes"].append(
                {
                    "id": "1004",
                    "type": "custom",
                    "position": {"x": 400, "y": 100},
                    "data": {
                        "type": "tool",
                        "title": "My Tool",
                        "tool_name": "my_tool",
                        "tool_parameters": {},
                        "tool_configurations": {},
                    },
                }
            )
            dsl["workflow"]["graph"]["viewport"] = {"x": 1, "y": 2, "zoom": 0.9}
            pkg_path = os.path.join(tmp, "studio.ifpkg")
            with open(pkg_path, "wb") as f:
                f.write(_build_ifpkg_bytes(dsl, format_version=2))

            loaded = load_dsl(pkg_path)
            self.assertEqual(loaded["app"]["name"], "sample_wf")
            shapes = load_tool_shapes([pkg_path])
            self.assertIn("my_tool", shapes)

            layout_path = os.path.join(tmp, "layout.json")
            extract_layout(pkg_path, layout_path)
            with open(layout_path, encoding="utf-8") as f:
                layout = json.load(f)
            self.assertEqual(layout["viewport"], {"x": 1, "y": 2, "zoom": 0.9})
            self.assertEqual(layout["nodes"]["1004"]["position"], {"x": 400, "y": 100})

    def test_download_pull_and_upload_mocked_console_api(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            wf_dir = os.path.join(tmp, "sample_wf")
            os.makedirs(wf_dir)
            os.environ["DIFY_CONSOLE_TOKEN"] = "test-console-token"
            os.environ["DIFY_APP_ID"] = "app-uuid-123"

            pkg_bytes = _build_ifpkg_bytes(SAMPLE_DSL, format_version=2)

            # 1) pull with binary .ifpkg response
            captured_urls: list[str] = []

            def fake_urlopen_ifpkg(req, timeout=30):
                captured_urls.append(req.full_url)
                return _FakeHTTPResponse(pkg_bytes, {"Content-Type": "application/zip"})

            with patch("urllib.request.urlopen", side_effect=fake_urlopen_ifpkg):
                r_pull = self.runner.invoke(
                    app, ["-C", wf_dir, "sync", "pull", "--format", "ifpkg"]
                )
            self.assertEqual(r_pull.exit_code, 0, r_pull.output)
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "dist", "sample_wf.ifpkg")))
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "template.yml")))
            self.assertTrue(any("format=ifpkg" in u for u in captured_urls))

            # 2) download with JSON-wrapped YAML response (--format yaml)
            yaml_text = yaml.safe_dump(SAMPLE_DSL, sort_keys=False)

            def fake_urlopen_yaml(req, timeout=30):
                captured_urls.append(req.full_url)
                return _FakeHTTPResponse(
                    json.dumps({"data": yaml_text}).encode("utf-8"),
                    {"Content-Type": "application/json"},
                )

            with patch("urllib.request.urlopen", side_effect=fake_urlopen_yaml):
                r_dl = self.runner.invoke(
                    app, ["sync", "download", "-C", wf_dir, "--format", "yaml"]
                )
            self.assertEqual(r_dl.exit_code, 0, r_dl.output)
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "dist", "sample_wf.yml")))
            self.assertTrue(any("format=yaml" in u for u in captured_urls))

            # 3) upload .ifpkg sends multipart/form-data with filename ending in .ifpkg
            upload_requests: list = []

            def fake_urlopen_upload(req, timeout=30):
                upload_requests.append(req)
                return _FakeHTTPResponse(
                    json.dumps({"id": "imp-1", "status": "completed", "app_id": "app-uuid-123"}).encode("utf-8")
                )

            with patch("urllib.request.urlopen", side_effect=fake_urlopen_upload):
                r_up_pkg = self.runner.invoke(
                    app,
                    ["sync", "upload", "--allow-empty", "DIFY_SHOULD_SKIP", "-C", wf_dir, "--file", os.path.join(wf_dir, "dist", "sample_wf.ifpkg")],
                )
            self.assertEqual(r_up_pkg.exit_code, 0, r_up_pkg.output)
            pkg_req = upload_requests[-1]
            ct = pkg_req.get_header("Content-type") or pkg_req.headers.get("Content-type", "")
            self.assertIn("multipart/form-data", ct)
            self.assertIn(b'filename="sample_wf.ifpkg"', pkg_req.data)
            self.assertIn(b'name="app_id"', pkg_req.data)
            self.assertIn(b"app-uuid-123", pkg_req.data)

            # 4) upload .yml sends JSON yaml-content
            with patch("urllib.request.urlopen", side_effect=fake_urlopen_upload):
                r_up_yml = self.runner.invoke(
                    app,
                    ["sync", "upload", "--allow-empty", "DIFY_SHOULD_SKIP", "-C", wf_dir, "--file", os.path.join(wf_dir, "dist", "sample_wf.yml")],
                )
            self.assertEqual(r_up_yml.exit_code, 0, r_up_yml.output)
            yml_req = upload_requests[-1]
            payload = json.loads(yml_req.data.decode("utf-8"))
            self.assertEqual(payload["mode"], "yaml-content")
            self.assertEqual(payload["app_id"], "app-uuid-123")

    def test_console_api_csrf_and_cookie_headers(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            wf_dir = os.path.join(tmp, "sample_wf")
            r_create = self.runner.invoke(app, ["create", wf_dir])
            self.assertEqual(r_create.exit_code, 0, r_create.output)
            r_build = self.runner.invoke(app, ["build", "-C", wf_dir, "--no-inject-env"])
            self.assertEqual(r_build.exit_code, 0, r_build.output)

            os.environ["DIFY_CONSOLE_TOKEN"] = "test-access-token"
            os.environ["DIFY_APP_ID"] = "app-uuid-456"
            os.environ.pop("DIFY_CONSOLE_CSRF_TOKEN", None)
            orig_console_url = os.environ.get("DIFY_CONSOLE_API_URL")

            try:
                _url, _tok, _aid, hdrs_no_csrf = get_console_config(app_id="app-uuid-456")
                self.assertEqual(hdrs_no_csrf["Authorization"], "Bearer test-access-token")
                self.assertNotIn("X-CSRF-Token", hdrs_no_csrf)
                self.assertNotIn("Cookie", hdrs_no_csrf)

                os.environ["DIFY_CONSOLE_CSRF_TOKEN"] = "csrf-secret-xyz"
                os.environ["DIFY_CONSOLE_API_URL"] = "http://127.0.0.1:18080/console/api"
                _url, _tok, _aid, hdrs_http = get_console_config(app_id="app-uuid-456")
                self.assertEqual(hdrs_http["Authorization"], "Bearer test-access-token")
                self.assertEqual(hdrs_http["X-CSRF-Token"], "csrf-secret-xyz")
                self.assertEqual(
                    hdrs_http["Cookie"],
                    "access_token=test-access-token; csrf_token=csrf-secret-xyz",
                )

                os.environ["DIFY_CONSOLE_API_URL"] = "https://cloud.dify.ai/console/api"
                _url, _tok, _aid, hdrs_https = get_console_config(app_id="app-uuid-456")
                expected_https_cookie = (
                    "access_token=test-access-token; csrf_token=csrf-secret-xyz; "
                    "__Host-access_token=test-access-token; __Host-csrf_token=csrf-secret-xyz"
                )
                self.assertEqual(hdrs_https["Authorization"], "Bearer test-access-token")
                self.assertEqual(hdrs_https["X-CSRF-Token"], "csrf-secret-xyz")
                self.assertEqual(hdrs_https["Cookie"], expected_https_cookie)

                captured_reqs: list = []

                def fake_urlopen(req, timeout=30):
                    captured_reqs.append(req)
                    return _FakeHTTPResponse(
                        json.dumps({"id": "imp-2", "status": "completed", "app_id": "app-uuid-456"}).encode("utf-8")
                    )

                with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                    r_up = self.runner.invoke(
                        app,
                        ["sync", "upload", "--allow-empty", "DIFY_SHOULD_SKIP", "-C", wf_dir, "--file", os.path.join(wf_dir, "dist", "sample_wf.yml")],
                    )
                self.assertEqual(r_up.exit_code, 0, r_up.output)
                req = captured_reqs[-1]
                self.assertEqual(req.get_header("Authorization"), "Bearer test-access-token")
                self.assertEqual(req.get_header("X-csrf-token"), "csrf-secret-xyz")
                self.assertEqual(req.get_header("Cookie"), expected_https_cookie)
            finally:
                os.environ.pop("DIFY_CONSOLE_CSRF_TOKEN", None)
                if orig_console_url is None:
                    os.environ.pop("DIFY_CONSOLE_API_URL", None)
                else:
                    os.environ["DIFY_CONSOLE_API_URL"] = orig_console_url


if __name__ == "__main__":
    unittest.main()
