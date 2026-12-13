"""Tests for Google Dotprompt (.prompt) extraction, linting, building, and pydantic-evals workflows."""
import json
import os
import tempfile
import unittest

import yaml
from dotpromptz import Dotprompt
from pydantic_evals import Case, Dataset
from pydantic_evals.evaluators import Contains, IsInstance
from typer.testing import CliRunner

from difycult.cli import app
from difycult.core.config import reset_dirs
from difycult.core.template_builder import Graph
from difycult.llm.dotprompt import parse_dotprompt_file, render_dotprompt_messages
from difycult.llm.runner import resolve_pydantic_model, run_llm_evals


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

    def test_unpack_extracts_dotprompt_lossless_roundtrip_and_reunpack_preserves_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw_dsl = _make_llm_dsl()
            export_yml = os.path.join(tmp, "export.yml")
            with open(export_yml, "w", encoding="utf-8") as f:
                yaml.safe_dump(raw_dsl, f, sort_keys=False)

            wf_dir = os.path.join(tmp, "wf")
            r_imp = self.runner.invoke(app, ["scaffold", "import", export_yml, wf_dir])
            self.assertEqual(r_imp.exit_code, 0, r_imp.output)
            self.assertIn("1 LLM prompt file(s)", r_imp.output)

            prompt_path = os.path.join(wf_dir, "prompts", "l1_summarize_text.prompt")
            self.assertTrue(os.path.isfile(prompt_path))

            with open(prompt_path, encoding="utf-8") as f:
                prompt_src = f.read()

            # Valid Dotprompt parsed by dotpromptz
            parsed = Dotprompt().parse(prompt_src)
            self.assertEqual(parsed.model, "openai/gpt-4o-mini")
            self.assertEqual(parsed.config, {"temperature": 0.2})
            self.assertEqual(parsed.ext["dify"]["mode"], "chat")
            self.assertEqual(parsed.ext["dify"]["provider"], "openai")
            self.assertEqual(parsed.ext["dify"]["inputs"], {"query": "1001.query"})
            self.assertEqual(parsed.ext["dify"]["message_ids"], ["sys-1", "usr-1"])
            self.assertIn('{{role "system"}}', parsed.template)
            self.assertIn("{{@env.LOCALE}}", parsed.template)
            self.assertIn('{{role "user"}}', parsed.template)
            self.assertIn("{{query}}", parsed.template)

            with open(os.path.join(wf_dir, "template.yml"), encoding="utf-8") as f:
                tpl = yaml.safe_load(f)
            self.assertEqual(
                tpl["workflow"]["graph"]["nodes"][1]["data"]["prompt_template"],
                "@file:prompts/l1_summarize_text.prompt",
            )

            # Strict lint and build pass cleanly with exact lossless DSL roundtrip
            self.assertEqual(self.runner.invoke(app, ["lint", "-C", wf_dir, "--strict"]).exit_code, 0)
            built_path = os.path.join(tmp, "built.yml")
            r_build = self.runner.invoke(app, ["build", "-C", wf_dir, "--no-inject-env", "--out", built_path])
            self.assertEqual(r_build.exit_code, 0, r_build.output)
            self.assertIn("1 LLM prompt file(s)", r_build.output)

            with open(built_path, encoding="utf-8") as f:
                built_dsl = yaml.safe_load(f)
            self.assertEqual(built_dsl, raw_dsl)

            # Editing .prompt frontmatter (model, config, Picoschema output.schema) compiles into dist DSL
            edited_prompt = """---
model: googleai/gemini-2.5-flash
config:
  temperature: 0.5
  maxOutputTokens: 512
input:
  schema:
    query: string
output:
  format: json
  schema:
    answer: string
    tags(array): string
dify.mode: chat
dify.provider: openai
dify.inputs:
  query: 1001.query
dify.message_ids:
  - sys-1
  - usr-1
---
{{role "system"}}
Concise answer. Locale: {{@env.LOCALE}}

{{role "user"}}
Query: {{query}}
"""
            with open(prompt_path, "w", encoding="utf-8") as f:
                f.write(edited_prompt)

            self.assertEqual(self.runner.invoke(app, ["lint", "-C", wf_dir, "--strict"]).exit_code, 0)
            edited_build_path = os.path.join(tmp, "edited_built.yml")
            self.assertEqual(
                self.runner.invoke(
                    app, ["build", "-C", wf_dir, "--no-inject-env", "--out", edited_build_path]
                ).exit_code,
                0,
            )
            with open(edited_build_path, encoding="utf-8") as f:
                edited_dsl = yaml.safe_load(f)
            llm_built = edited_dsl["workflow"]["graph"]["nodes"][1]["data"]
            self.assertEqual(llm_built["model"]["provider"], "google")
            self.assertEqual(llm_built["model"]["name"], "gemini-2.5-flash")
            self.assertEqual(llm_built["model"]["completion_params"], {"temperature": 0.5, "max_tokens": 512})
            self.assertTrue(llm_built["structured_output_enabled"])
            self.assertEqual(llm_built["structured_output"]["schema"]["required"], ["answer", "tags"])
            self.assertEqual(
                llm_built["structured_output"]["schema"]["properties"]["tags"],
                {"type": "array", "items": {"type": "string"}},
            )

            # Rename .prompt file -> re-unpack preserves custom path
            custom_prompt = os.path.join(wf_dir, "prompts", "custom_summarize.prompt")
            os.rename(prompt_path, custom_prompt)
            tpl["workflow"]["graph"]["nodes"][1]["data"]["prompt_template"] = "@file:prompts/custom_summarize.prompt"
            with open(os.path.join(wf_dir, "template.yml"), "w", encoding="utf-8") as f:
                yaml.safe_dump(tpl, f, sort_keys=False)

            r_reunpack = self.runner.invoke(app, ["scaffold", "unpack", "-C", wf_dir, "--file", built_path])
            self.assertEqual(r_reunpack.exit_code, 0, r_reunpack.output)
            with open(os.path.join(wf_dir, "template.yml"), encoding="utf-8") as f:
                tpl2 = yaml.safe_load(f)
            self.assertEqual(
                tpl2["workflow"]["graph"]["nodes"][1]["data"]["prompt_template"],
                "@file:prompts/custom_summarize.prompt",
            )

    def test_lint_catches_invalid_dotprompt_and_mapping_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = os.path.join(tmp, "lint_wf")
            export_yml = os.path.join(tmp, "export.yml")
            with open(export_yml, "w", encoding="utf-8") as f:
                yaml.safe_dump(_make_llm_dsl(), f, sort_keys=False)
            self.assertEqual(self.runner.invoke(app, ["scaffold", "import", export_yml, wf_dir]).exit_code, 0)

            prompt_path = os.path.join(wf_dir, "prompts", "l1_summarize_text.prompt")
            with open(prompt_path, encoding="utf-8") as f:
                valid_src = f.read()

            # 1) Missing upstream node in dify.inputs
            bad_node_ref = valid_src.replace("query: 1001.query", "query: 9999.missing")
            with open(prompt_path, "w", encoding="utf-8") as f:
                f.write(bad_node_ref)
            r1 = self.runner.invoke(app, ["lint", "-C", wf_dir])
            self.assertNotEqual(r1.exit_code, 0)
            self.assertIn("missing node 9999", r1.output)

            # 2) Missing @env variable
            bad_env = valid_src.replace("{{@env.LOCALE}}", "{{@env.UNKNOWN_ENV}}")
            with open(prompt_path, "w", encoding="utf-8") as f:
                f.write(bad_env)
            r2 = self.runner.invoke(app, ["lint", "-C", wf_dir])
            self.assertNotEqual(r2.exit_code, 0)
            self.assertIn("env.UNKNOWN_ENV", r2.output)

            # 3) Raw {{#...#}} Dify token left in body
            bad_raw = valid_src.replace("{{query}}", "{{query}} {{#1001.query#}}")
            with open(prompt_path, "w", encoding="utf-8") as f:
                f.write(bad_raw)
            r3 = self.runner.invoke(app, ["lint", "-C", wf_dir])
            self.assertNotEqual(r3.exit_code, 0)
            self.assertIn("raw Dify token", r3.output)

            # 4) Unmapped {{undeclared_var}} in body
            bad_var = valid_src.replace("{{query}}", "{{query}} {{undeclared_var}}")
            with open(prompt_path, "w", encoding="utf-8") as f:
                f.write(bad_var)
            r4 = self.runner.invoke(app, ["lint", "-C", wf_dir])
            self.assertNotEqual(r4.exit_code, 0)
            self.assertIn("undeclared_var", r4.output)

            # 5) Unclosed Handlebars block
            bad_hb = valid_src + "\n{{#if query}}missing end\n"
            with open(prompt_path, "w", encoding="utf-8") as f:
                f.write(bad_hb)
            r5 = self.runner.invoke(app, ["lint", "-C", wf_dir])
            self.assertNotEqual(r5.exit_code, 0)
            self.assertIn("invalid Dotprompt", r5.output)

    def test_completion_mode_extract_legacy_compat_and_template_builder(self):
        with tempfile.TemporaryDirectory() as tmp:
            # A) Completion-mode extract & lossless roundtrip
            wf_dir = os.path.join(tmp, "comp_wf")
            os.makedirs(wf_dir)
            raw_comp = _make_llm_dsl(completion_mode=True, structured=False)
            with open(os.path.join(wf_dir, "template.yml"), "w", encoding="utf-8") as f:
                yaml.safe_dump(raw_comp, f, sort_keys=False)

            r_strict = self.runner.invoke(app, ["lint", "-C", wf_dir, "--strict"])
            self.assertEqual(r_strict.exit_code, 1)
            self.assertIn("difycult llm extract", r_strict.output)

            r_ext = self.runner.invoke(app, ["llm", "extract", "-C", wf_dir])
            self.assertEqual(r_ext.exit_code, 0, r_ext.output)
            prompt_file = os.path.join(wf_dir, "prompts", "l1_summarize_text.prompt")
            self.assertTrue(os.path.isfile(prompt_file))
            dp_info = parse_dotprompt_file(prompt_file)
            self.assertEqual(dp_info["dify_mode"], "completion")
            self.assertFalse(dp_info["has_role_tags"])
            self.assertEqual(self.runner.invoke(app, ["lint", "-C", wf_dir, "--strict"]).exit_code, 0)

            comp_built = os.path.join(tmp, "comp_built.yml")
            self.assertEqual(
                self.runner.invoke(app, ["build", "-C", wf_dir, "--no-inject-env", "--out", comp_built]).exit_code,
                0,
            )
            with open(comp_built, encoding="utf-8") as f:
                self.assertEqual(yaml.safe_load(f), raw_comp)

            # B) Legacy per-message @file:prompts/<slug>/<role>.md remains buildable/lintable and can migrate
            leg_dir = os.path.join(tmp, "leg_wf")
            os.makedirs(os.path.join(leg_dir, "prompts", "l1_legacy"))
            with open(os.path.join(leg_dir, "prompts", "l1_legacy", "system.md"), "w", encoding="utf-8") as f:
                f.write("Legacy system\n")
            with open(os.path.join(leg_dir, "prompts", "l1_legacy", "user.md"), "w", encoding="utf-8") as f:
                f.write("Legacy user {{#1001.query#}}\n")
            leg_dsl = _make_llm_dsl(structured=False)
            leg_dsl["workflow"]["graph"]["nodes"][1]["data"]["prompt_template"] = [
                {"id": "s1", "role": "system", "text": "@file:prompts/l1_legacy/system.md"},
                {"id": "u1", "role": "user", "text": "@file:prompts/l1_legacy/user.md"},
            ]
            with open(os.path.join(leg_dir, "template.yml"), "w", encoding="utf-8") as f:
                yaml.safe_dump(leg_dsl, f, sort_keys=False)
            self.assertEqual(self.runner.invoke(app, ["lint", "-C", leg_dir, "--strict"]).exit_code, 0)
            self.assertEqual(
                self.runner.invoke(app, ["build", "-C", leg_dir, "--no-inject-env"]).exit_code,
                0,
            )
            # Migrate legacy -> prompts/l1_legacy.prompt via `difycult llm extract`
            self.assertEqual(self.runner.invoke(app, ["llm", "extract", "-C", leg_dir]).exit_code, 0)
            self.assertTrue(os.path.isfile(os.path.join(leg_dir, "prompts", "l1_legacy.prompt")))

            # C) template_builder Graph.llm(..., prompt_file=...)
            g = Graph("17330400", model={"provider": "openai", "name": "gpt-4o-mini", "mode": "chat", "completion_params": {}})
            llm_id = g.llm(2, "Summarize", prompt_file="l1_summarize")
            self.assertEqual(g.by_id[llm_id]["data"]["prompt_template"], "@file:prompts/l1_summarize.prompt")

    def test_dotprompt_typed_generate_dry_run_handlebars_evals_analyze_compare(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = os.path.join(tmp, "eval_wf")
            os.makedirs(os.path.join(wf_dir, "prompts"))

            # Multi-typed input schema + Picoschema nullable output.schema + Handlebars {{#if}}
            prompt_path = os.path.join(wf_dir, "prompts", "l1_summarize_text.prompt")
            with open(prompt_path, "w", encoding="utf-8") as f:
                f.write(
                    """---
model: googleai/gemini-2.5-flash
config:
  temperature: 0.1
input:
  default:
    verbose: false
  schema:
    query: string
    max_words: integer
    verbose?: boolean
output:
  format: json
  schema:
    summary: string
    score: number
    note?: string
dify.mode: chat
dify.provider: google
dify.inputs:
  query: 1001.query
---
{{role "system"}}
Respond in JSON.{{#if verbose}} Include extra note.{{/if}} Locale: {{@env.LOCALE}}

{{role "user"}}
Summarize ({{max_words}} words max): {{query}}
"""
                )

            tpl = _make_llm_dsl(structured=False)
            tpl["workflow"]["graph"]["nodes"][1]["data"]["prompt_template"] = "@file:prompts/l1_summarize_text.prompt"
            with open(os.path.join(wf_dir, "template.yml"), "w", encoding="utf-8") as f:
                yaml.safe_dump(tpl, f, sort_keys=False)

            # Verify resolve_pydantic_model honors Dotprompt googleai/ prefix
            self.assertEqual(
                resolve_pydantic_model({}, dotprompt_model="googleai/gemini-2.5-flash"),
                "google-gla:gemini-2.5-flash",
            )

            # 1) llm status reports dotprompt format and inputs
            r_status = self.runner.invoke(app, ["llm", "status", "-C", wf_dir, "--json"])
            self.assertEqual(r_status.exit_code, 0, r_status.output)
            st = json.loads(r_status.stdout)
            self.assertEqual(st["nodes"][0]["prompt_format"], "dotprompt")
            self.assertEqual(st["nodes"][0]["prompt_file"], "prompts/l1_summarize_text.prompt")
            self.assertEqual(st["nodes"][0]["input_vars"], ["query", "max_words", "verbose"])
            self.assertTrue(st["nodes"][0]["structured_output"])

            # 2) eval generate uses typed schema + defaults
            r_gen = self.runner.invoke(app, ["eval", "generate", "-C", wf_dir])
            self.assertEqual(r_gen.exit_code, 0, r_gen.output)
            eval_yaml = os.path.join(wf_dir, "llm_evals", "eval_l1_summarize_text.yaml")
            reloaded = Dataset[dict, str, dict].from_file(eval_yaml)
            self.assertEqual(reloaded.cases[0].inputs["max_words"], 1)
            self.assertEqual(reloaded.cases[0].inputs["verbose"], False)
            self.assertEqual(reloaded.cases[1].inputs["max_words"], 0)

            # Verify Handlebars {{#if verbose}} renders conditionally via dotpromptz
            with open(prompt_path, encoding="utf-8") as f:
                loaded_prompt_src = f.read()
            rendered_msgs = render_dotprompt_messages(
                loaded_prompt_src,
                {"query": "abc", "max_words": 5, "verbose": True},
                env={"LOCALE": "ja"},
            )
            self.assertIn("Include extra note.", rendered_msgs[0]["text"])
            self.assertIn("Locale: ja", rendered_msgs[0]["text"])
            self.assertIn("(5 words max): abc", rendered_msgs[1]["text"])

            # 3) dry-run renders dotprompt via dotpromptz offline (also verify root -C works cleanly)
            r_dry = self.runner.invoke(app, ["-C", wf_dir, "eval", "run", "--dry-run"])
            self.assertEqual(r_dry.exit_code, 0, r_dry.output)
            self.assertIn("Dry run OK", r_dry.stdout)

            # Info reports Dotprompt readiness
            info_data = json.loads(self.runner.invoke(app, ["info", "-C", wf_dir, "--json"]).stdout)
            self.assertEqual(info_data["llm_prompts"]["extracted"], 1)
            self.assertEqual(info_data["llm_evals"]["ready"], 1)

            # 4) Run evals against Picoschema output.schema (including nullable optional `note?: string`)
            ds_det = Dataset[dict, str, dict](
                name="eval_l1_summarize_text",
                cases=[
                    Case(name="N-01_happy_path", inputs={"query": "hello world", "max_words": 10}),
                    Case(name="E-01_edge_empty_input", inputs={"query": "", "max_words": 0}),
                ],
                evaluators=[
                    IsInstance(type_name="str"),
                    Contains(value="summary", case_sensitive=False),
                ],
            )
            ds_det.to_file(eval_yaml, fmt="yaml", schema_path=None)

            def mock_task_baseline(node_info):
                def _call(inputs):
                    if not inputs.get("query"):
                        return "not json"
                    return json.dumps({"summary": "Valid summary", "score": 0.9, "note": None})
                return _call

            rc_base, rep_base = run_llm_evals(workflow_dir=wf_dir, task_factory=mock_task_baseline)
            self.assertEqual(rc_base, 1)
            self.assertEqual(rep_base["passed"], 1)
            self.assertEqual(rep_base["failed"], 1)
            base_report_path = os.path.join(tmp, "baseline_report.json")
            with open(base_report_path, "w", encoding="utf-8") as f:
                json.dump(rep_base, f)

            r_analyze = self.runner.invoke(app, ["eval", "analyze", rep_base["report_path"], "--json"])
            self.assertEqual(r_analyze.exit_code, 1, r_analyze.output)
            analysis = json.loads(r_analyze.stdout)
            cats = {c["category"]: c for c in analysis["clusters"]}
            self.assertIn("schema_validation_error", cats)
            self.assertEqual(cats["schema_validation_error"]["handoff_skill"], "difycult-eval-llm")

            def mock_task_fixed(node_info):
                def _call(inputs):
                    return json.dumps(
                        {"summary": f"Summary for {inputs.get('query', '')}", "score": 1.0, "note": "ok"}
                    )
                return _call

            rc_cand, rep_cand = run_llm_evals(workflow_dir=wf_dir, task_factory=mock_task_fixed)
            self.assertEqual(rc_cand, 0)
            self.assertEqual(rep_cand["passed"], 2)
            cand_report_path = os.path.join(tmp, "candidate_report.json")
            with open(cand_report_path, "w", encoding="utf-8") as f:
                json.dump(rep_cand, f)

            r_cmp = self.runner.invoke(
                app, ["eval", "compare", base_report_path, cand_report_path, "--json"]
            )
            self.assertEqual(r_cmp.exit_code, 0, r_cmp.output)
            cmp_data = json.loads(r_cmp.stdout)
            self.assertEqual(cmp_data["fixes"], ["l1_summarize_text:E-01_edge_empty_input"])
            self.assertEqual(cmp_data["regressions"], [])
            self.assertEqual(cmp_data["pass_rate_delta"], 50.0)

    def test_eval_and_llm_cli_group_separation(self):
        r_eval = self.runner.invoke(app, ["eval", "--help"])
        self.assertEqual(r_eval.exit_code, 0, r_eval.output)
        for sub in ("generate", "run", "analyze", "compare"):
            self.assertIn(sub, r_eval.stdout)
        self.assertNotIn("validate", r_eval.stdout)

        r_e2e = self.runner.invoke(app, ["e2e", "--help"])
        self.assertEqual(r_e2e.exit_code, 0, r_e2e.output)
        for sub in ("generate", "validate", "run", "analyze", "compare"):
            self.assertIn(sub, r_e2e.stdout)

        r_llm = self.runner.invoke(app, ["llm", "--help"])
        self.assertEqual(r_llm.exit_code, 0, r_llm.output)
        self.assertIn("status", r_llm.stdout)
        self.assertIn("extract", r_llm.stdout)
        self.assertNotIn("generate", r_llm.stdout)
        self.assertNotIn("compare", r_llm.stdout)

    def test_lint_forbids_code_node_prompt_generation_and_allows_data_params(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = os.path.join(tmp, "code_to_llm_wf")
            os.makedirs(os.path.join(wf_dir, "nodes"))
            os.makedirs(os.path.join(wf_dir, "prompts"))

            def _write_wf(
                *,
                code_outputs: list[str],
                prompt_text: str,
                inline_pt: object = None,
            ) -> None:
                args_sig = "raw: str"
                ret_dict = ", ".join(f'"{k}": ""' for k in code_outputs)
                with open(os.path.join(wf_dir, "nodes", "n1_prep.py"), "w", encoding="utf-8") as cf:
                    cf.write(f"def main({args_sig}) -> dict:\n    return {{{ret_dict}}}\n")

                if inline_pt is None:
                    with open(os.path.join(wf_dir, "prompts", "l1_answer.prompt"), "w", encoding="utf-8") as pf:
                        pf.write(prompt_text)
                    pt_val: object = "@file:prompts/l1_answer.prompt"
                else:
                    pt_val = inline_pt

                dsl = {
                    "app": {"mode": "workflow", "name": "code_to_llm_wf"},
                    "kind": "app",
                    "version": "0.1.5",
                    "workflow": {
                        "environment_variables": [],
                        "graph": {
                            "nodes": [
                                {
                                    "id": "1001",
                                    "type": "custom",
                                    "data": {
                                        "type": "start",
                                        "title": "Start",
                                        "variables": [{"variable": "raw", "type": "text-input", "required": True}],
                                    },
                                },
                                {
                                    "id": "1002",
                                    "type": "custom",
                                    "data": {
                                        "type": "code",
                                        "title": "Prepare Data",
                                        "code": "@file:nodes/n1_prep.py",
                                        "code_language": "python3",
                                        "variables": [{"variable": "raw", "value_selector": ["1001", "raw"], "value_type": "string"}],
                                        "outputs": {k: {"type": "string", "children": None} for k in code_outputs},
                                    },
                                },
                                {
                                    "id": "1003",
                                    "type": "custom",
                                    "data": {
                                        "type": "llm",
                                        "title": "Answer LLM",
                                        "model": {"provider": "openai", "name": "gpt-4o-mini", "mode": "chat", "completion_params": {}},
                                        "prompt_template": pt_val,
                                        "variables": [],
                                    },
                                },
                                {
                                    "id": "1004",
                                    "type": "custom",
                                    "data": {
                                        "type": "end",
                                        "title": "End",
                                        "outputs": [{"variable": "result", "value_selector": ["1003", "text"]}],
                                    },
                                },
                            ],
                            "edges": [
                                {"id": "e1", "source": "1001", "sourceHandle": "source", "target": "1002", "targetHandle": "target"},
                                {"id": "e2", "source": "1002", "sourceHandle": "source", "target": "1003", "targetHandle": "target"},
                                {"id": "e3", "source": "1003", "sourceHandle": "source", "target": "1004", "targetHandle": "target"},
                            ],
                        },
                    },
                }
                with open(os.path.join(wf_dir, "template.yml"), "w", encoding="utf-8") as tf:
                    yaml.safe_dump(dsl, tf, sort_keys=False)

            # 0) Legitimate data parameters passed from Code node -> strict lint passes with 0 errors/warnings
            _write_wf(
                code_outputs=["clean_text", "item_count"],
                prompt_text="""---
model: openai/gpt-4o-mini
input:
  schema:
    clean_text: string
    item_count: string
dify.mode: chat
dify.provider: openai
dify.inputs:
  clean_text: 1002.clean_text
  item_count: 1002.item_count
---
{{role "system"}}
You summarize cleaned input items concisely.

{{role "user"}}
Items ({{item_count}}): {{clean_text}}
""",
            )
            r_ok = self.runner.invoke(app, ["lint", "-C", wf_dir, "--strict"])
            self.assertEqual(r_ok.exit_code, 0, r_ok.output)

            # 1) Violation: Code node outputs `user_prompt` wired into LLM `.prompt`
            _write_wf(
                code_outputs=["user_prompt"],
                prompt_text="""---
model: openai/gpt-4o-mini
input:
  schema:
    user_prompt: string
dify.mode: chat
dify.provider: openai
dify.inputs:
  user_prompt: 1002.user_prompt
---
{{role "system"}}
Helpful assistant.

{{role "user"}}
Request: {{user_prompt}}
""",
            )
            r_v1 = self.runner.invoke(app, ["lint", "-C", wf_dir])
            self.assertNotEqual(r_v1.exit_code, 0)
            self.assertIn("generating prompts in Code nodes is forbidden", r_v1.output)

            # 2) Violation: Code node generates the entire `system` message (non-prompt variable name)
            _write_wf(
                code_outputs=["sys_instructions", "payload"],
                prompt_text="""---
model: openai/gpt-4o-mini
input:
  schema:
    sys_instructions: string
    payload: string
dify.mode: chat
dify.provider: openai
dify.inputs:
  sys_instructions: 1002.sys_instructions
  payload: 1002.payload
---
{{role "system"}}
{{sys_instructions}}

{{role "user"}}
Analyze: {{payload}}
""",
            )
            r_v2 = self.runner.invoke(app, ["lint", "-C", wf_dir])
            self.assertNotEqual(r_v2.exit_code, 0)
            self.assertIn("system message is wholly generated by Code node", r_v2.output)

            # 3) Violation: Instructionless pass-through LLM `.prompt` from a Code node
            _write_wf(
                code_outputs=["assembled"],
                prompt_text="""---
model: openai/gpt-4o-mini
input:
  schema:
    assembled: string
dify.mode: chat
dify.provider: openai
dify.inputs:
  assembled: 1002.assembled
---
{{role "user"}}
{{assembled}}
""",
            )
            r_v3 = self.runner.invoke(app, ["lint", "-C", wf_dir])
            self.assertNotEqual(r_v3.exit_code, 0)
            self.assertIn("has no static prompt instructions", r_v3.output)

            # 4) Violation: Inline LLM prompt referencing a Code node's `prompt_text` output
            _write_wf(
                code_outputs=["prompt_text"],
                prompt_text="",
                inline_pt=[
                    {"id": "sys-1", "role": "system", "text": "Follow instructions."},
                    {"id": "usr-1", "role": "user", "text": "Run: {{#1002.prompt_text#}}"},
                ],
            )
            r_v4 = self.runner.invoke(app, ["lint", "-C", wf_dir])
            self.assertNotEqual(r_v4.exit_code, 0)
            self.assertIn("generating prompts in Code nodes is forbidden", r_v4.output)


if __name__ == "__main__":
    unittest.main()
