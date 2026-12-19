"""Tests for Agent V2 / Roster Agent skill extraction, creation, validation, packaging, and behavioral evals."""
import hashlib
import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import yaml
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_evals.evaluators import EvaluatorContext
from typer.testing import CliRunner

from difycult.agent_skills.analyzer import analyze_skill_run
from difycult.agent_skills.evaluators import SkillActivated
from difycult.agent_skills.manager import inspect_agent_skills
from difycult.agent_skills.runner import compare_skill_reports, run_skill_evals
from difycult.cli import app
from difycult.core.config import reset_dirs
from difycult.core.package import build_ifpkg_bytes, load_dify_source
from difycult.core.skill_package import unpack_skill_zip
from difycult.llm.prompts import inspect_llm_nodes
from difycult.llm.runner import run_llm_evals


def _make_skill_zip(files: dict[str, str], *, wrapper_dir: str = "") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel, content in files.items():
            path = f"{wrapper_dir}/{rel}" if wrapper_dir else rel
            zf.writestr(path, content.encode("utf-8"))
    return buf.getvalue()


def _roster_agent_dsl(*, pkg_ref: str = "agent_1") -> dict:
    return {
        "version": "0.7.0",
        "kind": "app",
        "app": {
            "mode": "agent",
            "name": "Support Roster Agent",
            "description": "Handles refunds and order tracking",
            "icon": "i_000001",
            "icon_type": "image",
            "icon_background": "#FFEAD5",
            "use_icon_as_answer_icon": False,
        },
        "agent": {"package_ref": pkg_ref},
        "agent_packages": {
            pkg_ref: {
                "schema_version": 1,
                "metadata": {
                    "name": "Support Roster Agent",
                    "description": "Handles refunds and order tracking",
                    "role": "Support",
                    "icon_type": "image",
                    "icon": "i_000001",
                },
                "soul": {
                    "schema_version": 1,
                    "prompt": {
                        "system_prompt": (
                            "You are ACME Support.\n"
                            "Always activate the matching skill before answering.\n"
                        )
                    },
                    "tools": {
                        "dify_tools": [
                            {
                                "enabled": True,
                                "provider_type": "builtin",
                                "provider_id": "orders",
                                "provider": "orders",
                                "tool_name": "lookup_order",
                                "tool_description": "Look up order status and purchase date",
                            }
                        ]
                    },
                    "config_skills": [
                        {
                            "name": "refund-requests",
                            "description": "",
                            "file_kind": "tool_file",
                            "file_id": "s_000001",
                            "is_missing": False,
                            "mime_type": "application/zip",
                        }
                    ],
                    "config_files": [
                        {
                            "name": "handbook.txt",
                            "file_kind": "upload_file",
                            "file_id": "f_000001",
                            "is_missing": False,
                        }
                    ],
                    "model": {
                        "plugin_id": "langgenius/openai",
                        "model_provider": "langgenius/openai/openai",
                        "model": "gpt-4o-mini",
                        "model_settings": {"temperature": 0.2},
                    },
                },
                "workspace_skills": [
                    {
                        "name": "order-tracking",
                        "display_name": "Order Tracking",
                        "description": "Track shipment status and carrier updates. Use when the user asks where their package is.",
                        "priority": 0,
                    }
                ],
            }
        },
        "dependencies": [],
    }


def _agent_v2_workflow_dsl(*, pkg_ref: str = "agent_1") -> dict:
    pkg = _roster_agent_dsl(pkg_ref=pkg_ref)["agent_packages"][pkg_ref]
    pkg["soul"]["config_files"] = []
    pkg["workspace_skills"] = []
    return {
        "version": "0.7.0",
        "kind": "app",
        "app": {"mode": "workflow", "name": "agent_v2_flow"},
        "agent_packages": {pkg_ref: pkg},
        "workflow": {
            "conversation_variables": [],
            "environment_variables": [],
            "graph": {
                "nodes": [
                    {
                        "id": "1001",
                        "type": "custom",
                        "data": {
                            "type": "start",
                            "title": "Start",
                            "variables": [{"variable": "query", "type": "text-input", "required": True}],
                        },
                    },
                    {
                        "id": "1002",
                        "type": "custom",
                        "data": {
                            "type": "agent",
                            "version": "2",
                            "agent_node_kind": "dify_agent",
                            "title": "Triage Agent",
                            "agent_binding": {
                                "binding_type": "inline_agent",
                                "package_ref": pkg_ref,
                            },
                            "agent_job": {
                                "schema_version": 1,
                                "mode": "tell_agent_what_to_do",
                                "workflow_prompt": "Customer asks: {{#1001.query#}}",
                                "continue_agent_session": True,
                                "declared_outputs": [],
                            },
                        },
                    },
                    {
                        "id": "1003",
                        "type": "custom",
                        "data": {
                            "type": "end",
                            "title": "End",
                            "outputs": [{"variable": "text", "value_selector": ["1002", "text"]}],
                        },
                    },
                ],
                "edges": [
                    {"id": "e1", "source": "1001", "sourceHandle": "source", "target": "1002", "targetHandle": "target"},
                    {"id": "e2", "source": "1002", "sourceHandle": "source", "target": "1003", "targetHandle": "target"},
                ],
            },
        },
    }


REFUND_SKILL_MD = """---
name: refund-requests
display_name: Refund Requests
description: >
  Evaluate customer refund eligibility and process refunds. Use when the user
  asks for a refund, return, or money back on an order.
---

# Refund Requests

## Procedure
1. Read `references/policy.md` before quoting any refund rules.
2. Check order purchase date via `@lookup_order`.
3. Follow `scripts/calc.py` guidelines if prorating is required.
"""

TRACKING_SKILL_MD = """---
name: order-tracking
display_name: Order Tracking
description: >
  Look up shipment carrier and delivery ETA. Use when the user asks where
  their package is or requests tracking status.
---

# Order Tracking

## Procedure
1. Check tracking status via `@lookup_order`.
2. Report the current carrier location and ETA clearly.
"""

POLICY_REF_MD = """# Refund Policy Reference

- Orders within 30 days qualify for a full refund.
- SECRET_POLICY_MARKER_42: Always verify order ID first.
"""


class TestAgentSkills(unittest.TestCase):
    def setUp(self):
        self.runner = CliRunner()
        self._orig_cwd = os.getcwd()
        self._orig_env = os.environ.copy()
        os.environ["PYDANTIC_AI_NO_BANNER"] = "1"
        os.environ["PYDANTIC_AI_NO_VERSION_CHECK"] = "1"
        reset_dirs()

    def tearDown(self):
        os.chdir(self._orig_cwd)
        os.environ.clear()
        os.environ.update(self._orig_env)
        reset_dirs()

    def test_roster_agent_ifpkg_extract_lint_and_roundtrip_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            refund_zip = _make_skill_zip(
                {
                    "SKILL.md": REFUND_SKILL_MD,
                    "references/policy.md": POLICY_REF_MD,
                    "scripts/calc.py": "def refund_ratio(days: int) -> float:\n    return 1.0 if days <= 30 else 0.0\n",
                },
                wrapper_dir="refund-requests",
            )
            tracking_zip = _make_skill_zip({"SKILL.md": TRACKING_SKILL_MD})
            icon_bytes = b"\x89PNG\r\n\x1a\nicon"
            file_bytes = b"ACME Support Handbook v1\n"

            pkg_bytes = build_ifpkg_bytes(
                _roster_agent_dsl(),
                package_format="dify.roster-agent",
                skill_archives={
                    "agent_1": [
                        {"id": "s_000001", "path": "s_000001.zip", "scope": "agent_config", "name": "refund-requests", "bytes": refund_zip},
                        {"id": "s_000002", "path": "s_000002.zip", "scope": "workspace", "name": "order-tracking", "bytes": tracking_zip},
                    ]
                },
                file_assets={"agent_1": [{"id": "f_000001", "path": "f_000001.txt", "bytes": file_bytes}]},
                icons=[{"id": "i_000001", "path": "i_000001.png", "bytes": icon_bytes}],
            )
            src_pkg = os.path.join(tmp, "roster_export.ifpkg")
            with open(src_pkg, "wb") as f:
                f.write(pkg_bytes)

            wf_dir = os.path.join(tmp, "support_agent")
            r_imp = self.runner.invoke(app, ["scaffold", "import", src_pkg, wf_dir])
            self.assertEqual(r_imp.exit_code, 0, r_imp.output)
            self.assertIn("2 skill(s)", r_imp.output)

            # Prompts, skills (with wrapper stripped), config_files, and icons extracted
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "prompts", "agent.prompt")))
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "skills", "refund-requests", "SKILL.md")))
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "skills", "refund-requests", "references", "policy.md")))
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "skills", "refund-requests", "scripts", "calc.py")))
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "skills", "order-tracking", "SKILL.md")))
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "assets", "handbook.txt")))
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "assets", "icons", "i_000001.png")))

            with open(os.path.join(wf_dir, "template.yml"), encoding="utf-8") as f:
                tpl = yaml.safe_load(f)
            pkg = tpl["agent_packages"]["agent_1"]
            self.assertEqual(pkg["soul"]["prompt"]["system_prompt"], "@file:prompts/agent.prompt")
            self.assertEqual(pkg["soul"]["config_skills"][0]["file_id"], "@dir:skills/refund-requests")
            self.assertEqual(pkg["workspace_skills"][0]["source"], "@dir:skills/order-tracking")
            self.assertEqual(pkg["soul"]["config_files"][0]["file_id"], "@file:assets/handbook.txt")

            # Info & skill status
            r_info = self.runner.invoke(app, ["info", "-C", wf_dir, "--json"])
            self.assertEqual(r_info.exit_code, 0, r_info.output)
            info = json.loads(r_info.stdout)
            self.assertTrue(info["is_roster_agent"])
            self.assertEqual(info["agent_skill_count"], 2)

            # Check --strict builds valid .ifpkg
            r_chk = self.runner.invoke(app, ["check", "-C", wf_dir, "--strict", "--no-inject-env"])
            self.assertEqual(r_chk.exit_code, 0, r_chk.output)
            built_ifpkg = os.path.join(wf_dir, "dist", "support_agent.ifpkg")
            self.assertTrue(os.path.isfile(built_ifpkg))

            reloaded = load_dify_source(built_ifpkg)
            self.assertEqual(reloaded.package_format, "dify.roster-agent")
            self.assertEqual(len(reloaded.agent_skills["agent_1"]), 2)
            # Local-only `source` stripped in compiled app.yaml
            reloaded_pkg = reloaded.dsl["agent_packages"]["agent_1"]
            self.assertNotIn("source", reloaded_pkg["workspace_skills"][0])
            self.assertIn("You are ACME Support.", reloaded_pkg["soul"]["prompt"]["system_prompt"])

            # Verify YAML-only build strips `source` and marks config_skills missing
            built_yml = os.path.join(tmp, "yaml_only.yml")
            r_byml = self.runner.invoke(
                app, ["build", "-C", wf_dir, "--format", "yaml", "--no-inject-env", "--out", built_yml]
            )
            self.assertEqual(r_byml.exit_code, 0, r_byml.output)
            with open(built_yml, encoding="utf-8") as f:
                yml_doc = yaml.safe_load(f)
            ypkg = yml_doc["agent_packages"]["agent_1"]
            self.assertNotIn("source", ypkg["workspace_skills"][0])
            self.assertTrue(ypkg["soul"]["config_skills"][0]["is_missing"])
            self.assertEqual(ypkg["soul"]["config_skills"][0]["file_id"], "")

    def test_workflow_agent_v2_ifpkg_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            refund_zip = _make_skill_zip(
                {
                    "SKILL.md": REFUND_SKILL_MD,
                    "references/policy.md": POLICY_REF_MD,
                    "scripts/calc.py": "def refund_ratio(days: int) -> float:\n    return 1.0\n",
                }
            )
            pkg_bytes = build_ifpkg_bytes(
                _agent_v2_workflow_dsl(),
                package_format="dify.app",
                format_version=2,
                skill_archives={
                    "agent_1": [
                        {"id": "s_000001", "path": "s_000001.zip", "scope": "agent_config", "name": "refund-requests", "bytes": refund_zip}
                    ]
                },
            )
            src_pkg = os.path.join(tmp, "v2_flow.ifpkg")
            with open(src_pkg, "wb") as f:
                f.write(pkg_bytes)

            wf_dir = os.path.join(tmp, "v2_wf")
            r_imp = self.runner.invoke(app, ["scaffold", "import", src_pkg, wf_dir])
            self.assertEqual(r_imp.exit_code, 0, r_imp.output)
            self.assertIn("1 Agent prompt file(s)", r_imp.output)
            self.assertIn("1 skill(s)", r_imp.output)

            prompt_path = os.path.join(wf_dir, "prompts", "a1_triage_agent.prompt")
            skill_md = os.path.join(wf_dir, "skills", "a1_triage_agent", "refund-requests", "SKILL.md")
            self.assertTrue(os.path.isfile(prompt_path))
            self.assertTrue(os.path.isfile(skill_md))

            r_chk = self.runner.invoke(app, ["check", "-C", wf_dir, "--strict", "--no-inject-env"])
            self.assertEqual(r_chk.exit_code, 0, r_chk.output)
            built_ifpkg = os.path.join(wf_dir, "dist", "v2_wf.ifpkg")
            self.assertTrue(os.path.isfile(built_ifpkg))

            reloaded = load_dify_source(built_ifpkg)
            self.assertEqual(reloaded.package_format, "dify.app")
            nodes = reloaded.dsl["workflow"]["graph"]["nodes"]
            agent_node = next(n for n in nodes if n["data"]["type"] == "agent")
            self.assertEqual(agent_node["data"]["agent_job"]["workflow_prompt"], "Customer asks: {{#1001.query#}}")
            self.assertEqual(len(reloaded.agent_skills["agent_1"]), 1)

    def test_create_blank_roster_agent_passes_check_and_dry_run_deploy(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = os.path.join(tmp, "blank_v2")
            r_create = self.runner.invoke(app, ["create", wf_dir, "--mode", "agent-v2"])
            self.assertEqual(r_create.exit_code, 0, r_create.output)
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "prompts", "agent.prompt")))
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "skills", "sample-skill", "SKILL.md")))

            r_chk = self.runner.invoke(app, ["check", "-C", wf_dir, "--strict", "--no-inject-env"])
            self.assertEqual(r_chk.exit_code, 0, r_chk.output)
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "dist", "blank_v2.ifpkg")))

            with patch("urllib.request.urlopen", side_effect=AssertionError("Must not hit network on --dry-run")):
                r_dep = self.runner.invoke(app, ["deploy", "-C", wf_dir, "--dry-run", "--app-id", "app-1"])
            self.assertEqual(r_dep.exit_code, 0, r_dep.output)

    def test_skill_create_validate_and_pack(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = os.path.join(tmp, "agent_app")
            self.assertEqual(self.runner.invoke(app, ["create", wf_dir, "--mode", "agent-v2"]).exit_code, 0)

            # Create a rich skill with references and scripts
            r_new = self.runner.invoke(
                app,
                [
                    "skill",
                    "create",
                    "billing-audit",
                    "-C",
                    wf_dir,
                    "--description",
                    "Audit invoice discrepancies and tax lines. Use when the user asks to audit an invoice or charge.",
                    "--with-references",
                    "--with-scripts",
                ],
            )
            self.assertEqual(r_new.exit_code, 0, r_new.output)
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "skills", "billing-audit", "references", "guide.md")))
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "skills", "billing-audit", "scripts", "helper.py")))

            # Duplicate & invalid name rejection
            r_dup = self.runner.invoke(app, ["skill", "create", "billing-audit", "-C", wf_dir])
            self.assertNotEqual(r_dup.exit_code, 0)
            r_bad_name = self.runner.invoke(app, ["skill", "create", "Invalid_Name", "-C", wf_dir])
            self.assertNotEqual(r_bad_name.exit_code, 0)

            # Clean validate passes
            r_val = self.runner.invoke(app, ["skill", "validate", "-C", wf_dir, "--strict"])
            self.assertEqual(r_val.exit_code, 0, r_val.output)

            # Pack produces Dify-normalized zip unpackable by unpack_skill_zip
            pack_out = os.path.join(tmp, "billing-audit.zip")
            r_pack = self.runner.invoke(app, ["skill", "pack", "billing-audit", "-C", wf_dir, "--out", pack_out])
            self.assertEqual(r_pack.exit_code, 0, r_pack.output)
            with open(pack_out, "rb") as pf:
                zbytes = pf.read()
            unpacked_dir = os.path.join(tmp, "unpacked_skill")
            meta = unpack_skill_zip(zbytes, unpacked_dir)
            self.assertEqual(meta["name"], "billing-audit")
            self.assertIn("references/guide.md", meta["files"])

            # Validation catches syntax error in script, missing ref, bloated body, and sibling overlap
            broken_py = os.path.join(wf_dir, "skills", "billing-audit", "scripts", "helper.py")
            with open(broken_py, "w", encoding="utf-8") as f:
                f.write("def broken(:\n")
            skill_md = os.path.join(wf_dir, "skills", "billing-audit", "SKILL.md")
            with open(skill_md, "a", encoding="utf-8") as f:
                f.write("\nAlso read `references/does-not-exist.md`.\n")
                f.write("\n".join(f"- Line {i}" for i in range(510)) + "\n")

            r_val_fail = self.runner.invoke(app, ["skill", "validate", "-C", wf_dir, "--json"])
            self.assertNotEqual(r_val_fail.exit_code, 0)
            vdata = json.loads(r_val_fail.stdout)
            joined_errs = "\n".join(vdata["errors"])
            joined_warns = "\n".join(vdata["warnings"])
            self.assertIn("references/does-not-exist.md", joined_errs)
            self.assertIn("Invalid Python script", joined_errs)
            self.assertIn(">500", joined_warns)

            # Test sibling overlap warning in lint
            r_dup_desc = self.runner.invoke(
                app,
                [
                    "skill",
                    "create",
                    "billing-review",
                    "-C",
                    wf_dir,
                    "--description",
                    "Audit invoice discrepancies and tax lines. Use when the user asks to audit an invoice or charge.",
                ],
            )
            self.assertEqual(r_dup_desc.exit_code, 0, r_dup_desc.output)
            r_lint = self.runner.invoke(app, ["lint", "-C", wf_dir])
            self.assertIn("overlapping descriptions", r_lint.output)

    def test_progressive_disclosure_skill_eval_ab_compare_and_analyze(self):
        with tempfile.TemporaryDirectory() as tmp:
            refund_zip = _make_skill_zip(
                {
                    "SKILL.md": REFUND_SKILL_MD,
                    "references/policy.md": POLICY_REF_MD,
                    "scripts/calc.py": "def refund_ratio(days: int) -> float:\n    return 1.0\n",
                }
            )
            tracking_zip = _make_skill_zip({"SKILL.md": TRACKING_SKILL_MD})
            pkg_bytes = build_ifpkg_bytes(
                _roster_agent_dsl(),
                package_format="dify.roster-agent",
                skill_archives={
                    "agent_1": [
                        {"id": "s_000001", "path": "s_000001.zip", "scope": "agent_config", "name": "refund-requests", "bytes": refund_zip},
                        {"id": "s_000002", "path": "s_000002.zip", "scope": "workspace", "name": "order-tracking", "bytes": tracking_zip},
                    ]
                },
            )
            src_pkg = os.path.join(tmp, "roster.ifpkg")
            with open(src_pkg, "wb") as f:
                f.write(pkg_bytes)

            wf_dir = os.path.join(tmp, "eval_agent")
            self.assertEqual(self.runner.invoke(app, ["scaffold", "import", src_pkg, wf_dir]).exit_code, 0)

            r_gen = self.runner.invoke(app, ["skill", "eval", "generate", "-C", wf_dir, "--skill", "refund-requests"])
            self.assertEqual(r_gen.exit_code, 0, r_gen.output)
            eval_yaml = os.path.join(wf_dir, "skill_evals", "eval_refund_requests.yaml")
            self.assertTrue(os.path.isfile(eval_yaml))
            with open(eval_yaml, encoding="utf-8") as f:
                doc = yaml.safe_load(f)
            self.assertEqual(
                [c["name"] for c in doc["cases"]],
                ["T-01_positive_trigger", "T-02_negative_trigger", "T-03_execution_and_refs", "T-04_sibling_disambiguation"],
            )

            # Dry run works offline
            r_dry = self.runner.invoke(app, ["skill", "eval", "run", "-C", wf_dir, "--skill", "refund-requests", "--dry-run"])
            self.assertEqual(r_dry.exit_code, 0, r_dry.output)

            # Replace LLMJudge evaluators with deterministic Str/Contains checks for offline FunctionModel run
            doc["cases"][0]["evaluators"] = [{"SkillActivated": {"expected": ["refund-requests"]}}, {"Contains": "30 days"}]
            doc["cases"][2]["evaluators"] = [
                {"SkillActivated": {"expected": ["refund-requests"], "files_read": ["references/policy.md"]}},
                {"Contains": "SECRET_POLICY_MARKER_42"},
            ]
            with open(eval_yaml, "w", encoding="utf-8") as f:
                yaml.safe_dump(doc, f, sort_keys=False)

            seen_instructions: list[str] = []

            def _smart_model(messages, info: AgentInfo) -> ModelResponse:
                seen_instructions.append(info.instructions or "")
                # Layer 1 progressive disclosure: body/secret must NOT be in instructions before activation!
                assert "SECRET_POLICY_MARKER_42" not in (info.instructions or "")
                assert "## Procedure" not in (info.instructions or "")

                returns = [
                    p
                    for m in messages
                    if isinstance(m, ModelRequest)
                    for p in m.parts
                    if isinstance(p, ToolReturnPart)
                ]
                user_text = next(
                    str(p.content)
                    for m in messages
                    if isinstance(m, ModelRequest)
                    for p in m.parts
                    if p.part_kind == "user-prompt"
                ).lower()

                available_catalog = info.instructions or ""
                if not returns:
                    if "order tracking" in user_text and "`order-tracking`" in available_catalog:
                        return ModelResponse(parts=[ToolCallPart("activate_skill", {"name": "order-tracking"})])
                    if "refund" in user_text and "`refund-requests`" in available_catalog:
                        return ModelResponse(parts=[ToolCallPart("activate_skill", {"name": "refund-requests"})])
                    return ModelResponse(parts=[TextPart("4")])

                last_ret = str(returns[-1].content)
                if "Bundled files" in last_ret and "references/policy.md" in last_ret:
                    return ModelResponse(
                        parts=[ToolCallPart("read_skill_file", {"skill_name": "refund-requests", "path": "references/policy.md"})]
                    )
                if "SECRET_POLICY_MARKER_42" in last_ret:
                    return ModelResponse(parts=[TextPart("Eligible within 30 days (SECRET_POLICY_MARKER_42).")])
                return ModelResponse(parts=[TextPart("Tracked via order-tracking.")])

            # 1) Baseline --without-skill: refund-requests hidden from catalog -> fails positive & execution cases
            rc_base, rep_base = run_skill_evals(
                wf_dir,
                skills=["refund-requests"],
                model=FunctionModel(_smart_model),
                without_skill=True,
            )
            self.assertEqual(rc_base, 1)
            self.assertLess(rep_base["pass_rate"], 100.0)

            # 2) Candidate with skill enabled -> 100% pass, P=1.0, R=1.0
            rc_cand, rep_cand = run_skill_evals(
                wf_dir,
                skills=["refund-requests"],
                model=FunctionModel(_smart_model),
                without_skill=False,
            )
            self.assertEqual(rc_cand, 0)
            self.assertEqual(rep_cand["pass_rate"], 100.0)
            self.assertEqual(rep_cand["trigger_metrics"]["precision"], 1.0)
            self.assertEqual(rep_cand["trigger_metrics"]["recall"], 1.0)

            # 3) A/B compare shows improvement
            cmp_res = compare_skill_reports(rep_base["report_path"], rep_cand["report_path"])
            self.assertGreater(cmp_res["pass_rate_delta"], 0)
            self.assertIn("refund-requests::T-01_positive_trigger", cmp_res["fixes"])
            self.assertEqual(cmp_res["regressions"], [])

            # 4) Analyze baseline failure clusters
            analysis = analyze_skill_run(rep_base["report_path"], workflow_dir=wf_dir)
            cats = {c["category"] for c in analysis["clusters"]}
            self.assertIn("skill_under_triggered", cats)

            # 5) Also test SkillActivated directly for over-trigger, wrong routing, unread ref
            ctx_over = EvaluatorContext(
                name="c", inputs={}, metadata=None, expected_output=None, output="", duration=0.0,
                _span_tree=None, attributes={"activated_skills": ["refund-requests"], "skill_files_read": []}, metrics={},
            )
            self.assertFalse(SkillActivated(forbidden=["refund-requests"]).evaluate(ctx_over).value)

            ctx_unread = EvaluatorContext(
                name="c", inputs={}, metadata=None, expected_output=None, output="", duration=0.0,
                _span_tree=None, attributes={"activated_skills": ["refund-requests"], "skill_files_read": []}, metrics={},
            )
            self.assertFalse(
                SkillActivated(expected=["refund-requests"], files_read=["references/policy.md"]).evaluate(ctx_unread).value
            )

            # 6) Verify `difycult eval run` on Roster Agent also attaches progressive-disclosure skill tools
            r_ev_gen = self.runner.invoke(app, ["eval", "generate", "-C", wf_dir])
            self.assertEqual(r_ev_gen.exit_code, 0, r_ev_gen.output)
            agent_eval_yaml = os.path.join(wf_dir, "llm_evals", "eval_agent.yaml")
            with open(agent_eval_yaml, encoding="utf-8") as f:
                ev_doc = yaml.safe_load(f)
            ev_doc["evaluators"] = [{"IsInstance": "str"}]
            ev_doc["cases"] = [
                {
                    "name": "N-01_refund_with_skill",
                    "inputs": {"query": "Please give me a refund"},
                    "evaluators": [{"SkillActivated": {"expected": ["refund-requests"]}}],
                }
            ]
            with open(agent_eval_yaml, "w", encoding="utf-8") as f:
                yaml.safe_dump(ev_doc, f, sort_keys=False)

            with patch("difycult.llm.runner.resolve_pydantic_model", return_value=FunctionModel(_smart_model)):
                rc_node_ev, rep_node_ev = run_llm_evals(wf_dir)
            self.assertEqual(rc_node_ev, 0)
            self.assertEqual(rep_node_ev["results"][0]["activated_skills"], ["refund-requests"])


class TestPR4ReviewFixes(unittest.TestCase):
    """Regression tests for all 6 findings from PR #4 review."""

    def test_pack_skill_dir_skips_dotfiles(self):
        from difycult.core.skill_package import pack_skill_dir

        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = os.path.join(tmp, "demo-skill")
            os.makedirs(skill_dir, exist_ok=True)
            with open(os.path.join(skill_dir, "SKILL.md"), "w", encoding="utf-8") as f:
                f.write(
                    "---\nname: demo-skill\ndescription: Use when handling demo requests for testing.\n---\n"
                    "# Demo\nRun scripts/run.py.\n"
                )
            with open(os.path.join(skill_dir, ".env"), "w", encoding="utf-8") as f:
                f.write("API_KEY=super-secret\n")
            with open(os.path.join(skill_dir, ".env.local"), "w", encoding="utf-8") as f:
                f.write("TOKEN=local-secret\n")
            os.makedirs(os.path.join(skill_dir, "scripts"), exist_ok=True)
            with open(os.path.join(skill_dir, "scripts", "run.py"), "w", encoding="utf-8") as f:
                f.write("print('ok')\n")
            with open(os.path.join(skill_dir, "scripts", ".secret"), "w", encoding="utf-8") as f:
                f.write("nope\n")

            zbytes, manifest = pack_skill_dir(skill_dir)
            self.assertNotIn(".env", manifest["files"])
            self.assertNotIn(".env.local", manifest["files"])
            self.assertNotIn("scripts/.secret", manifest["files"])
            self.assertIn("SKILL.md", manifest["files"])
            self.assertIn("scripts/run.py", manifest["files"])

            with zipfile.ZipFile(io.BytesIO(zbytes), "r") as zf:
                names = zf.namelist()
            self.assertFalse(any(os.path.basename(n).startswith(".") for n in names))

    def test_unpack_skill_zip_rejects_zip_bomb(self):
        from difycult.core import skill_package

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(
                "SKILL.md",
                "---\nname: bomb-skill\ndescription: Use when testing zip bomb protection.\n---\n# Bomb\n",
            )
            zf.writestr("references/big.txt", b"A" * (200 * 1024))

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(skill_package, "MAX_SKILL_UNCOMPRESSED_BYTES", 50 * 1024):
                with self.assertRaises(ValueError) as ctx:
                    unpack_skill_zip(buf.getvalue(), tmp, source_label="bomb.zip")
                self.assertIn("uncompressed", str(ctx.exception).lower())

    def test_empty_agent_v2_prompt_side_overwrites_file_ref(self):
        from difycult.core.template_builder import build_agent_package
        from difycult.llm.dotprompt import (
            compile_dotprompt_into_agent_v2_node,
            dify_agent_v2_node_to_dotprompt,
        )

        # Case 1: empty system_prompt + non-empty workflow_prompt
        with tempfile.TemporaryDirectory() as tmp:
            pkg = build_agent_package(name="Helper", system_prompt="")
            node = {
                "id": "n1",
                "data": {
                    "type": "agent",
                    "title": "Helper",
                    "agent_node_kind": "dify_agent",
                    "agent_binding": {"package_ref": "agent_1"},
                    "agent_job": {"workflow_prompt": "Do the job"},
                },
            }
            dp_text = dify_agent_v2_node_to_dotprompt(node, pkg, package_ref="agent_1")
            p_path = os.path.join(tmp, "helper.prompt")
            with open(p_path, "w", encoding="utf-8") as f:
                f.write(dp_text)

            pkg["soul"]["prompt"]["system_prompt"] = "@file:prompts/helper.prompt"
            node["data"]["agent_job"]["workflow_prompt"] = "@file:prompts/helper.prompt"
            compile_dotprompt_into_agent_v2_node(p_path, node["data"], pkg)
            self.assertEqual(pkg["soul"]["prompt"]["system_prompt"], "")
            self.assertEqual(node["data"]["agent_job"]["workflow_prompt"], "Do the job")

        # Case 2: non-empty system_prompt + empty workflow_prompt
        with tempfile.TemporaryDirectory() as tmp:
            pkg = build_agent_package(name="Helper", system_prompt="Be concise.")
            node = {
                "id": "n1",
                "data": {
                    "type": "agent",
                    "title": "Helper",
                    "agent_node_kind": "dify_agent",
                    "agent_binding": {"package_ref": "agent_1"},
                    "agent_job": {"workflow_prompt": ""},
                },
            }
            dp_text = dify_agent_v2_node_to_dotprompt(node, pkg, package_ref="agent_1")
            p_path = os.path.join(tmp, "helper.prompt")
            with open(p_path, "w", encoding="utf-8") as f:
                f.write(dp_text)

            pkg["soul"]["prompt"]["system_prompt"] = "@file:prompts/helper.prompt"
            node["data"]["agent_job"]["workflow_prompt"] = "@file:prompts/helper.prompt"
            compile_dotprompt_into_agent_v2_node(p_path, node["data"], pkg)
            self.assertEqual(pkg["soul"]["prompt"]["system_prompt"], "Be concise.")
            self.assertEqual(node["data"]["agent_job"]["workflow_prompt"], "")

    def test_roster_agent_prompt_round_trips_vars_and_dify_refs(self):
        from difycult.core.template_builder import build_agent_package
        from difycult.llm.dotprompt import (
            compile_dotprompt_into_roster_agent,
            dify_roster_agent_to_dotprompt,
            parse_dotprompt_source,
        )

        original = "Hello {{customer_name}}. Today is {{#sys.date#}}."
        pkg = build_agent_package(
            name="Greeter",
            system_prompt=original,
        )
        pkg["soul"]["app_variables"] = [
            {"name": "customer_name", "type": "string", "required": True, "default": "Guest"}
        ]
        dp_text = dify_roster_agent_to_dotprompt(pkg, package_ref="agent_1")
        parsed = parse_dotprompt_source(dp_text, source_name="prompts/agent.prompt")
        self.assertEqual(parsed["raw_dify_tokens"], [])
        self.assertEqual(parsed["dify_inputs"].get("date"), "sys.date")

        with tempfile.TemporaryDirectory() as tmp:
            p_path = os.path.join(tmp, "agent.prompt")
            with open(p_path, "w", encoding="utf-8") as f:
                f.write(dp_text)
            compiled_pkg = build_agent_package(name="Greeter", system_prompt="@file:prompts/agent.prompt")
            compile_dotprompt_into_roster_agent(p_path, compiled_pkg)
            self.assertEqual(compiled_pkg["soul"]["prompt"]["system_prompt"], original)

    def test_v2_node_eval_includes_separate_and_inline_system_prompt(self):
        from difycult.core.template_builder import Graph, build_agent_package
        from difycult.llm.prompts import inspect_llm_nodes, render_llm_messages

        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "prompts"), exist_ok=True)
            sys_prompt_path = os.path.join(tmp, "prompts", "agent_shared.prompt")
            job_prompt_path = os.path.join(tmp, "prompts", "job.prompt")
            with open(sys_prompt_path, "w", encoding="utf-8") as f:
                f.write(
                    "---\n"
                    "model: openai/gpt-4o-mini\n"
                    "dify.node_type: roster_agent\n"
                    "---\n"
                    '{{role "system"}}\n'
                    "SYSTEM_GUARDRAIL_XYZ\n"
                )
            with open(job_prompt_path, "w", encoding="utf-8") as f:
                f.write(
                    "---\n"
                    "model: openai/gpt-4o-mini\n"
                    "dify.node_type: agent_v2\n"
                    "input:\n"
                    "  schema:\n"
                    "    query: string\n"
                    "---\n"
                    '{{role "user"}}\n'
                    "Handle: {{query}}\n"
                )

            g = Graph("wf")
            pkg = build_agent_package(name="Shared", system_prompt="@file:prompts/agent_shared.prompt")
            g.agent_v2(
                2,
                "Worker",
                "agent_1",
                workflow_prompt="@file:prompts/job.prompt",
            )
            dsl = {
                "app": {"name": "v2-sep-sys", "mode": "workflow"},
                "workflow": {"graph": {"nodes": g.nodes, "edges": g.edges}},
            }
            dsl["agent_packages"] = {"agent_1": pkg}
            with open(os.path.join(tmp, "template.yml"), "w", encoding="utf-8") as f:
                yaml.safe_dump(dsl, f, sort_keys=False)

            nodes = inspect_llm_nodes(tmp)
            self.assertEqual(len(nodes), 1)
            msgs = render_llm_messages(nodes[0], {"query": "refund please"})
            self.assertEqual(msgs[0]["role"], "system")
            self.assertIn("SYSTEM_GUARDRAIL_XYZ", msgs[0]["text"])
            self.assertEqual(msgs[1]["role"], "user")
            self.assertIn("refund please", msgs[1]["text"])

            # Also verify inline system_prompt + separate job @file:
            dsl["agent_packages"]["agent_1"]["soul"]["prompt"]["system_prompt"] = "INLINE_SYS_ABC"
            with open(os.path.join(tmp, "template.yml"), "w", encoding="utf-8") as f:
                yaml.safe_dump(dsl, f, sort_keys=False)
            nodes_inline = inspect_llm_nodes(tmp)
            msgs_inline = render_llm_messages(nodes_inline[0], {"query": "check status"})
            self.assertEqual(msgs_inline[0]["role"], "system")
            self.assertEqual(msgs_inline[0]["text"], "INLINE_SYS_ABC")
            self.assertEqual(msgs_inline[1]["role"], "user")
            self.assertIn("check status", msgs_inline[1]["text"])

    def test_skill_eval_slug_stable_when_second_agent_added(self):
        from difycult.core.template_builder import Graph, build_agent_package

        with tempfile.TemporaryDirectory() as tmp:
            skill_a = os.path.join(tmp, "skills", "refunds")
            skill_b = os.path.join(tmp, "skills", "billing")
            for sdir, sname in ((skill_a, "refunds"), (skill_b, "billing")):
                os.makedirs(sdir, exist_ok=True)
                with open(os.path.join(sdir, "SKILL.md"), "w", encoding="utf-8") as f:
                    f.write(
                        f"---\nname: {sname}\ndescription: Use when handling {sname} requests from users.\n---\n# {sname}\n"
                    )
            os.makedirs(os.path.join(tmp, "skill_evals"), exist_ok=True)
            with open(os.path.join(tmp, "skill_evals", "eval_refunds.yaml"), "w", encoding="utf-8") as f:
                yaml.safe_dump({"cases": [{"name": "T-01", "inputs": {"query": "refund"}}]}, f)

            g = Graph("wf")
            pkg_a = build_agent_package(
                name="AgentA",
                system_prompt="Help with refunds.",
                skills=[{"name": "refunds", "file_id": "@dir:skills/refunds"}],
            )
            pkg_b = build_agent_package(
                name="AgentB",
                system_prompt="Help with billing.",
                skills=[{"name": "billing", "file_id": "@dir:skills/billing"}],
            )
            g.agent_v2(2, "AgentA", "agent_a", workflow_prompt="hi")
            g.agent_v2(3, "AgentB", "agent_b", workflow_prompt="hi")
            dsl = {
                "app": {"name": "multi-agent", "mode": "workflow"},
                "workflow": {"graph": {"nodes": g.nodes, "edges": g.edges}},
            }
            dsl["agent_packages"] = {"agent_a": pkg_a, "agent_b": pkg_b}
            with open(os.path.join(tmp, "template.yml"), "w", encoding="utf-8") as f:
                yaml.safe_dump(dsl, f, sort_keys=False)

            skills = inspect_agent_skills(tmp)
            by_name = {s["name"]: s for s in skills}
            self.assertEqual(by_name["refunds"]["eval_slug"], "refunds")
            self.assertEqual(by_name["refunds"]["eval_status"], "ready")
            self.assertEqual(by_name["billing"]["eval_slug"], "billing")


if __name__ == "__main__":
    unittest.main()
