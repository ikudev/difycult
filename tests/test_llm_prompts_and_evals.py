"""Tests for LLM prompt extraction, linting, building, and pydantic-evals workflows."""
import copy
import json
import os
import tempfile
import unittest

import yaml
from pydantic_evals import Case, Dataset
from pydantic_evals.evaluators import Contains, IsInstance
from typer.testing import CliRunner

from difycult.cli import app
from difycult.core.config import reset_dirs
from difycult.llm.runner import run_llm_evals


def _make_llm_dsl(*, completion_mode: bool = False, structured: bool = True) -> dict:
    if completion_mode:
        prompt_template = {"text": "Answer concisely: {{#1001.query#}}"}
    else:
        prompt_template = [
            {
                "id": "sys-1",
                "role": "system",
                "text": "You are a helpful summarizer. Locale: {{#env.LOCALE#}}",
            },
            {
                "id": "usr-1",
                "role": "user",
                "text": "Summarize this input: {{#1001.query#}}",
            },
        ]

    llm_data = {
        "type": "llm",
        "title": "Summarize Text",
        "model": {
            "provider": "openai",
            "name": "gpt-4o-mini",
            "mode": "completion" if completion_mode else "chat",
            "completion_params": {"temperature": 0.2},
        },
        "prompt_template": prompt_template,
        "variables": [],
    }
    if structured:
        llm_data["structured_output_enabled"] = True
        llm_data["structured_output"] = {
            "schema": {
                "type": "object",
                "required": ["summary", "score"],
                "properties": {
                    "summary": {"type": "string"},
                    "score": {"type": "number"},
                },
            }
        }

    return {
        "app": {"mode": "workflow", "name": "llm_wf"},
        "kind": "app",
        "version": "0.1.5",
        "workflow": {
            "environment_variables": [
                {"id": "ev-1", "name": "LOCALE", "selector": ["env", "LOCALE"], "value": "", "value_type": "string"}
            ],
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
                    {"id": "1002", "type": "custom", "data": llm_data},
                    {
                        "id": "1003",
                        "type": "custom",
                        "data": {
                            "type": "end",
                            "title": "End",
                            "outputs": [{"variable": "result", "value_selector": ["1002", "text"]}],
                        },
                    },
                ],
                "edges": [
                    {"id": "1001-source-1002-target", "source": "1001", "sourceHandle": "source", "target": "1002", "targetHandle": "target"},
                    {"id": "1002-source-1003-target", "source": "1002", "sourceHandle": "source", "target": "1003", "targetHandle": "target"},
                ],
            },
        },
    }


class TestLlmPromptsAndEvals(unittest.TestCase):
    def setUp(self):
        self.runner = CliRunner()
        reset_dirs()

    def tearDown(self):
        reset_dirs()

    def test_unpack_extracts_prompts_roundtrip_and_lint_checks_prompt_refs(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw_dsl = _make_llm_dsl()
            export_yml = os.path.join(tmp, "export.yml")
            with open(export_yml, "w", encoding="utf-8") as f:
                yaml.safe_dump(raw_dsl, f, sort_keys=False)

            wf_dir = os.path.join(tmp, "wf")
            r_imp = self.runner.invoke(app, ["scaffold", "import", export_yml, wf_dir])
            self.assertEqual(r_imp.exit_code, 0, r_imp.output)
            self.assertIn("1 LLM prompt file(s)" if False else "2 LLM prompt file(s)", r_imp.output)

            sys_md = os.path.join(wf_dir, "prompts", "l1_summarize_text", "system.md")
            usr_md = os.path.join(wf_dir, "prompts", "l1_summarize_text", "user.md")
            self.assertTrue(os.path.isfile(sys_md))
            self.assertTrue(os.path.isfile(usr_md))

            with open(os.path.join(wf_dir, "template.yml"), encoding="utf-8") as f:
                tpl = yaml.safe_load(f)
            pt = tpl["workflow"]["graph"]["nodes"][1]["data"]["prompt_template"]
            self.assertEqual(pt[0]["text"], "@file:prompts/l1_summarize_text/system.md")
            self.assertEqual(pt[1]["text"], "@file:prompts/l1_summarize_text/user.md")

            # Strict lint and build pass cleanly
            self.assertEqual(self.runner.invoke(app, ["lint", "-C", wf_dir, "--strict"]).exit_code, 0)
            built_path = os.path.join(tmp, "built.yml")
            r_build = self.runner.invoke(app, ["build", "-C", wf_dir, "--no-inject-env", "--out", built_path])
            self.assertEqual(r_build.exit_code, 0, r_build.output)
            self.assertIn("2 LLM prompt file(s)", r_build.output)

            with open(built_path, encoding="utf-8") as f:
                built_dsl = yaml.safe_load(f)
            self.assertEqual(built_dsl, raw_dsl)

            # Broken {{#...#}} reference inside user.md is caught by `difycult lint`
            with open(usr_md, "a", encoding="utf-8") as f:
                f.write("\n{{#9999.missing#}}\n")
            r_bad_lint = self.runner.invoke(app, ["lint", "-C", wf_dir])
            self.assertNotEqual(r_bad_lint.exit_code, 0)
            self.assertIn("missing node 9999", r_bad_lint.output)

            # Rename prompt path -> re-unpack preserves custom path
            with open(usr_md, "w", encoding="utf-8") as f:
                f.write("Summarize this input: {{#1001.query#}}\n")
            custom_usr = os.path.join(wf_dir, "prompts", "l1_summarize_text", "custom_user.md")
            os.rename(usr_md, custom_usr)
            pt[1]["text"] = "@file:prompts/l1_summarize_text/custom_user.md"
            with open(os.path.join(wf_dir, "template.yml"), "w", encoding="utf-8") as f:
                yaml.safe_dump(tpl, f, sort_keys=False)

            r_reunpack = self.runner.invoke(app, ["scaffold", "unpack", "-C", wf_dir, "--file", built_path])
            self.assertEqual(r_reunpack.exit_code, 0, r_reunpack.output)
            with open(os.path.join(wf_dir, "template.yml"), encoding="utf-8") as f:
                tpl2 = yaml.safe_load(f)
            self.assertEqual(
                tpl2["workflow"]["graph"]["nodes"][1]["data"]["prompt_template"][1]["text"],
                "@file:prompts/l1_summarize_text/custom_user.md",
            )

    def test_llm_extract_completion_mode_and_inline_lint_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = os.path.join(tmp, "comp_wf")
            os.makedirs(wf_dir)
            with open(os.path.join(wf_dir, "template.yml"), "w", encoding="utf-8") as f:
                yaml.safe_dump(_make_llm_dsl(completion_mode=True, structured=False), f, sort_keys=False)

            # Inline prompt emits lint warning under --strict
            r_strict = self.runner.invoke(app, ["lint", "-C", wf_dir, "--strict"])
            self.assertEqual(r_strict.exit_code, 1)
            self.assertIn("difycult llm extract", r_strict.output)

            # `difycult llm extract` creates prompts/l1_summarize_text/prompt.md
            r_ext = self.runner.invoke(app, ["llm", "extract", "-C", wf_dir])
            self.assertEqual(r_ext.exit_code, 0, r_ext.output)
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "prompts", "l1_summarize_text", "prompt.md")))
            self.assertEqual(self.runner.invoke(app, ["lint", "-C", wf_dir, "--strict"]).exit_code, 0)

    def test_llm_status_generate_dry_run_pydantic_evals_analyze_compare(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = os.path.join(tmp, "eval_wf")
            os.makedirs(wf_dir)
            raw_dsl = _make_llm_dsl(structured=True)
            export_yml = os.path.join(tmp, "export.yml")
            with open(export_yml, "w", encoding="utf-8") as f:
                yaml.safe_dump(raw_dsl, f, sort_keys=False)

            self.assertEqual(self.runner.invoke(app, ["scaffold", "import", export_yml, wf_dir]).exit_code, 0)

            # 1) status before generate
            r_status = self.runner.invoke(app, ["llm", "status", "-C", wf_dir, "--json"])
            self.assertEqual(r_status.exit_code, 0, r_status.output)
            st = json.loads(r_status.stdout)
            self.assertEqual(st["llm_node_count"], 1)
            self.assertEqual(st["nodes"][0]["prompt_status"], "extracted")
            self.assertEqual(st["nodes"][0]["eval_status"], "missing")
            self.assertEqual(st["nodes"][0]["input_vars"], ["query"])

            # 2) generate pydantic-evals YAML and verify Dataset.from_file loads it
            r_gen = self.runner.invoke(app, ["llm", "generate", "-C", wf_dir])
            self.assertEqual(r_gen.exit_code, 0, r_gen.output)
            eval_yaml = os.path.join(wf_dir, "llm_evals", "eval_l1_summarize_text.yaml")
            self.assertTrue(os.path.isfile(eval_yaml))
            reloaded = Dataset.from_file(eval_yaml)
            self.assertEqual(len(reloaded.cases), 2)

            # 3) dry-run validates prompt rendering offline
            r_dry = self.runner.invoke(app, ["llm", "run", "-C", wf_dir, "--dry-run"])
            self.assertEqual(r_dry.exit_code, 0, r_dry.output)
            self.assertIn("Dry run OK", r_dry.stdout)

            # Info reports LLM prompts & evals readiness
            r_info = self.runner.invoke(app, ["info", "-C", wf_dir, "--json"])
            info_data = json.loads(r_info.stdout)
            self.assertEqual(info_data["llm_node_count"], 1)
            self.assertEqual(info_data["llm_prompts"]["extracted"], 1)
            self.assertEqual(info_data["llm_evals"]["ready"], 1)

            # 4) Replace dataset evaluators with deterministic evaluators (no external LLM API calls)
            ds_det = Dataset[dict, str, dict](
                name="eval_l1_summarize_text",
                cases=[
                    Case(name="N-01_happy_path", inputs={"query": "hello world"}),
                    Case(name="E-01_edge_empty_input", inputs={"query": ""}),
                ],
                evaluators=[
                    IsInstance(type_name="str"),
                    Contains(value="summary", case_sensitive=False),
                ],
            )
            ds_det.to_file(eval_yaml, fmt="yaml", schema_path=None)

            # Run 1 (baseline): E-01 returns invalid JSON -> schema_validation_error + deterministic failure
            def mock_task_baseline(node_info):
                def _call(inputs):
                    if not inputs.get("query"):
                        return "not json"
                    return json.dumps({"summary": "Valid summary", "score": 0.9})
                return _call

            rc_base, rep_base = run_llm_evals(workflow_dir=wf_dir, task_factory=mock_task_baseline)
            self.assertEqual(rc_base, 1)
            self.assertEqual(rep_base["passed"], 1)
            self.assertEqual(rep_base["failed"], 1)
            base_report_path = os.path.join(tmp, "baseline_report.json")
            with open(base_report_path, "w", encoding="utf-8") as f:
                json.dump(rep_base, f)

            # Analyze baseline via CLI (`difycult llm analyze`)
            r_analyze = self.runner.invoke(app, ["llm", "analyze", rep_base["report_path"], "--json"])
            self.assertEqual(r_analyze.exit_code, 1, r_analyze.output)
            analysis = json.loads(r_analyze.stdout)
            cats = {c["category"] for c in analysis["clusters"]}
            self.assertIn("schema_validation_error", cats)

            # Run 2 (fixed prompt): both cases pass ValidJsonSchemaEvaluator + deterministic evaluators
            def mock_task_fixed(node_info):
                def _call(inputs):
                    return json.dumps({"summary": f"Summary for {inputs.get('query', '')}", "score": 1.0})
                return _call

            rc_cand, rep_cand = run_llm_evals(workflow_dir=wf_dir, task_factory=mock_task_fixed)
            self.assertEqual(rc_cand, 0)
            self.assertEqual(rep_cand["passed"], 2)
            self.assertEqual(rep_cand["failed"], 0)
            cand_report_path = os.path.join(tmp, "candidate_report.json")
            with open(cand_report_path, "w", encoding="utf-8") as f:
                json.dump(rep_cand, f)

            # Compare baseline -> candidate shows fix and +50% pass rate delta
            r_cmp = self.runner.invoke(
                app, ["llm", "compare", base_report_path, cand_report_path, "--json"]
            )
            self.assertEqual(r_cmp.exit_code, 0, r_cmp.output)
            cmp_data = json.loads(r_cmp.stdout)
            self.assertEqual(cmp_data["fixes"], ["l1_summarize_text:E-01_edge_empty_input"])
            self.assertEqual(cmp_data["regressions"], [])
            self.assertEqual(cmp_data["pass_rate_delta"], 50.0)


if __name__ == "__main__":
    unittest.main()
