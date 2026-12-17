"""Tests for Agent node (`type: agent`) prompt files, lint, build, and isolated evals with tool mocks."""
import json
import os
import tempfile
import unittest

import yaml
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_evals.evaluators import EvaluatorContext
from typer.testing import CliRunner

from difycult.cli import app
from difycult.core.config import reset_dirs
from difycult.llm.agent_eval import (
    ToolCalls,
    _expand_env_refs,
    agent_tool_definitions,
    execute_agent_node_call,
    resolve_tool_mock,
)
from difycult.llm.analyzer import analyze_llm_run
from difycult.llm.prompts import inspect_llm_nodes, render_llm_messages
from difycult.llm.runner import run_llm_evals

INSTRUCTION = """# Role
You are a support agent for **ACME & Co** <internal>.

## Rules
1. Call `search_docs` before answering.
2. Topic: {{#1001.topic#}}
3. Locale: {{#env.LOCALE#}} / user: {{#sys.user_id#}}

```json
{"answer": "...", "sources": ["..."]}
```
  - keep "quotes" and 'single' quotes \\ backslashes
"""


def _search_tool() -> dict:
    return {
        "enabled": True,
        "extra": {"description": "Search the help center"},
        "parameters": {"query": {"auto": 1, "value": None}, "api_region": {"auto": 0, "value": "eu"}},
        "provider_name": "acme_mcp",
        "schemas": [
            {"name": "query", "type": "string", "form": "llm", "required": True, "llm_description": "Search query"},
            {
                "name": "scope",
                "type": "select",
                "form": "llm",
                "required": False,
                "options": [{"value": "faq"}, {"value": "policy"}],
                "human_description": {"en_US": "Where to search"},
            },
            {"name": "api_region", "type": "string", "form": "llm", "required": True},
            {"name": "api_key", "type": "secret-input", "form": "form", "required": True},
        ],
        "settings": {},
        "tool_label": "Search Docs",
        "tool_name": "search_docs",
        "type": "mcp",
    }


def _agent_data(*, tools=None) -> dict:
    return {
        "type": "agent",
        "title": "Support Agent",
        "agent_strategy_provider_name": "langgenius/agent/agent",
        "agent_strategy_name": "function_calling",
        "agent_strategy_label": "FunctionCalling",
        "agent_parameters": {
            "model": {
                "type": "constant",
                "value": {
                    "provider": "langgenius/openai/openai",
                    "model": "gpt-4o",
                    "model_type": "llm",
                    "mode": "chat",
                    "completion_params": {"temperature": 0.3},
                    "type": "model-selector",
                },
            },
            "tools": {
                "type": "constant",
                "value": tools
                if tools is not None
                else [_search_tool(), {"enabled": False, "tool_name": "disabled_tool", "schemas": []}],
            },
            "instruction": {"type": "mixed", "value": INSTRUCTION},
            "query": {"type": "mixed", "value": "{{#sys.query#}}"},
            "maximum_iterations": {"type": "constant", "value": 5},
        },
    }


def _make_agent_chatflow_dsl() -> dict:
    return {
        "app": {"mode": "advanced-chat", "name": "agent_flow"},
        "kind": "app",
        "version": "0.7.0",
        "workflow": {
            "conversation_variables": [],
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
                            "variables": [{"variable": "topic", "type": "text-input", "required": True}],
                        },
                    },
                    {"id": "1002", "type": "custom", "data": _agent_data()},
                    {
                        "id": "1003",
                        "type": "custom",
                        "data": {"type": "answer", "title": "Answer", "answer": "{{#1002.text#}}", "variables": []},
                    },
                ],
                "edges": [
                    {"id": "e1", "source": "1001", "sourceHandle": "source", "target": "1002", "targetHandle": "target"},
                    {"id": "e2", "source": "1002", "sourceHandle": "source", "target": "1003", "targetHandle": "target"},
                ],
            },
        },
    }


def _scripted_agent_model(seen: dict) -> FunctionModel:
    """Call search_docs once with the user's query, then answer with the tool result."""

    def _respond(messages, info: AgentInfo) -> ModelResponse:
        seen["tools"] = {t.name: t.parameters_json_schema for t in info.function_tools}
        seen["instructions"] = info.instructions
        returns = [p for m in messages if isinstance(m, ModelRequest) for p in m.parts if isinstance(p, ToolReturnPart)]
        if not returns:
            user_text = next(
                str(p.content) for m in messages if isinstance(m, ModelRequest) for p in m.parts if p.part_kind == "user-prompt"
            )
            return ModelResponse(parts=[ToolCallPart("search_docs", {"query": user_text})])
        return ModelResponse(parts=[TextPart(f"Answer: {returns[-1].content}")])

    return FunctionModel(_respond)


class TestAgentNodes(unittest.TestCase):
    def setUp(self):
        self.runner = CliRunner()
        self._orig_cwd = os.getcwd()
        self._orig_env = os.environ.copy()
        # Keep pydantic-ai offline and quiet in tests (no banner, no update check).
        os.environ["PYDANTIC_AI_NO_BANNER"] = "1"
        os.environ["PYDANTIC_AI_NO_VERSION_CHECK"] = "1"
        reset_dirs()

    def tearDown(self):
        os.chdir(self._orig_cwd)
        os.environ.clear()
        os.environ.update(self._orig_env)
        reset_dirs()

    def _import(self, tmp: str, dsl: dict) -> str:
        export_yml = os.path.join(tmp, "export.yml")
        with open(export_yml, "w", encoding="utf-8") as f:
            yaml.safe_dump(dsl, f, sort_keys=False, allow_unicode=True)
        wf_dir = os.path.join(tmp, "wf")
        r_imp = self.runner.invoke(app, ["scaffold", "import", export_yml, wf_dir])
        self.assertEqual(r_imp.exit_code, 0, r_imp.output)
        self.assertIn("1 Agent prompt file(s)", r_imp.output)
        return wf_dir

    def test_unpack_extracts_agent_prompt_lossless_build_and_frontmatter_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw_dsl = _make_agent_chatflow_dsl()
            wf_dir = self._import(tmp, raw_dsl)

            prompt_path = os.path.join(wf_dir, "prompts", "a1_support_agent.prompt")
            with open(prompt_path, encoding="utf-8") as f:
                src = f.read()
            self.assertIn('{{role "system"}}', src)
            self.assertIn("Topic: {{topic}}", src)
            self.assertIn("{{@env.LOCALE}}", src)
            self.assertIn('{{role "user"}}\n{{query}}', src)
            self.assertIn("dify.node_type: agent", src)
            self.assertIn("query: sys.query", src)

            with open(os.path.join(wf_dir, "template.yml"), encoding="utf-8") as f:
                tpl = yaml.safe_load(f)
            params = tpl["workflow"]["graph"]["nodes"][1]["data"]["agent_parameters"]
            self.assertEqual(params["instruction"]["value"], "@file:prompts/a1_support_agent.prompt")
            self.assertEqual(params["query"]["value"], "@file:prompts/a1_support_agent.prompt")
            self.assertEqual(params["tools"], raw_dsl["workflow"]["graph"]["nodes"][1]["data"]["agent_parameters"]["tools"])

            r_lint = self.runner.invoke(app, ["lint", "-C", wf_dir, "--strict"])
            self.assertEqual(r_lint.exit_code, 0, r_lint.output)

            built_path = os.path.join(tmp, "built.yml")
            r_build = self.runner.invoke(app, ["build", "-C", wf_dir, "--no-inject-env", "--out", built_path])
            self.assertEqual(r_build.exit_code, 0, r_build.output)
            self.assertIn("1 Agent prompt file(s)", r_build.output)
            with open(built_path, encoding="utf-8") as f:
                self.assertEqual(yaml.safe_load(f), raw_dsl)

            # Frontmatter model/config edits compile into agent_parameters.model.value
            edited = src.replace("model: openai/gpt-4o", "model: openai/gpt-4.1-mini").replace(
                "temperature: 0.3", "temperature: 0.1"
            )
            with open(prompt_path, "w", encoding="utf-8") as f:
                f.write(edited)
            self.assertEqual(self.runner.invoke(app, ["build", "-C", wf_dir, "--no-inject-env", "--out", built_path]).exit_code, 0)
            with open(built_path, encoding="utf-8") as f:
                model_value = yaml.safe_load(f)["workflow"]["graph"]["nodes"][1]["data"]["agent_parameters"]["model"]["value"]
            self.assertEqual(model_value["provider"], "langgenius/openai/openai")
            self.assertEqual(model_value["model"], "gpt-4.1-mini")
            self.assertEqual(model_value["completion_params"], {"temperature": 0.1})
            self.assertEqual(model_value["type"], "model-selector")

            # A renamed .prompt path survives re-unpacking (sync pull) of the built DSL
            custom = os.path.join(wf_dir, "prompts", "support.prompt")
            os.rename(prompt_path, custom)
            tpl_path = os.path.join(wf_dir, "template.yml")
            with open(tpl_path, encoding="utf-8") as f:
                tpl_text = f.read()
            with open(tpl_path, "w", encoding="utf-8") as f:
                f.write(tpl_text.replace("prompts/a1_support_agent.prompt", "prompts/support.prompt"))
            r_re = self.runner.invoke(app, ["scaffold", "unpack", "-C", wf_dir, "--file", built_path])
            self.assertEqual(r_re.exit_code, 0, r_re.output)
            with open(tpl_path, encoding="utf-8") as f:
                params = yaml.safe_load(f)["workflow"]["graph"]["nodes"][1]["data"]["agent_parameters"]
            self.assertEqual(params["instruction"]["value"], "@file:prompts/support.prompt")
            self.assertEqual(params["query"]["value"], "@file:prompts/support.prompt")
            self.assertFalse(os.path.exists(prompt_path))

    def test_eval_extract_status_and_dry_run_for_inline_agent(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = os.path.join(tmp, "wf")
            os.makedirs(wf_dir)
            with open(os.path.join(wf_dir, "template.yml"), "w", encoding="utf-8") as f:
                yaml.safe_dump(_make_agent_chatflow_dsl(), f, sort_keys=False, allow_unicode=True)

            r_lint = self.runner.invoke(app, ["lint", "-C", wf_dir])
            self.assertEqual(r_lint.exit_code, 0, r_lint.output)
            self.assertIn("inline Agent instruction", r_lint.output)

            inline = inspect_llm_nodes(wf_dir)[0]
            self.assertEqual((inline["source_kind"], inline["prompt_status"]), ("agent_node", "inline"))
            self.assertEqual([m["role"] for m in inline["messages"]], ["system", "user"])

            r_ext = self.runner.invoke(app, ["eval", "extract", "-C", wf_dir])
            self.assertEqual(r_ext.exit_code, 0, r_ext.output)
            self.assertTrue(os.path.isfile(os.path.join(wf_dir, "prompts", "a1_support_agent.prompt")))
            self.assertEqual(self.runner.invoke(app, ["lint", "-C", wf_dir, "--strict"]).exit_code, 0)

            r_status = self.runner.invoke(app, ["eval", "status", "-C", wf_dir, "--json"])
            self.assertEqual(r_status.exit_code, 0, r_status.output)
            node = json.loads(r_status.output)["nodes"][0]
            self.assertEqual(node["kind"], "agent")
            self.assertEqual(node["prompt_status"], "extracted")
            self.assertEqual(node["tools"], ["search_docs"])
            self.assertEqual(node["input_vars"], ["topic", "user_id", "query"])
            self.assertEqual(node["model"], "openai/gpt-4o")

            r_gen = self.runner.invoke(app, ["eval", "generate", "-C", wf_dir])
            self.assertEqual(r_gen.exit_code, 0, r_gen.output)
            self.assertIn("llm_evals/tools_a1_support_agent.yaml", r_gen.output)
            with open(os.path.join(wf_dir, "llm_evals", "eval_a1_support_agent.yaml"), encoding="utf-8") as f:
                generated = yaml.safe_load(f)
            self.assertEqual(generated["cases"][0]["evaluators"], [{"ToolCalls": ["search_docs"]}])

            r_dry = self.runner.invoke(app, ["eval", "run", "-C", wf_dir, "--dry-run"])
            self.assertEqual(r_dry.exit_code, 0, r_dry.output)
            self.assertIn("Dry run OK: a1_support_agent", r_dry.output)

    def test_lint_errors_for_agent_prompt_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = self._import(tmp, _make_agent_chatflow_dsl())
            prompt_path = os.path.join(wf_dir, "prompts", "a1_support_agent.prompt")
            with open(prompt_path, encoding="utf-8") as f:
                good = f.read()
            tpl_path = os.path.join(wf_dir, "template.yml")
            with open(tpl_path, encoding="utf-8") as f:
                good_tpl = f.read()

            def lint_output() -> str:
                return self.runner.invoke(app, ["lint", "-C", wf_dir]).output

            with open(prompt_path, "w", encoding="utf-8") as f:
                f.write(good.replace("Topic: {{topic}}", "Topic: {{#1001.topic#}} {{missing_var}}"))
            out = lint_output()
            self.assertIn("raw Dify token '{{#1001.topic#}}'", out)

            with open(prompt_path, "w", encoding="utf-8") as f:
                f.write(good.replace("Topic: {{topic}}", "Topic: {{topic}} {{missing_var}}").replace("topic: 1001.topic", "topic: 9999.topic"))
            out = lint_output()
            self.assertIn("unmapped template variable '{{missing_var}}'", out)
            self.assertIn("references missing node 9999", out)

            with open(prompt_path, "w", encoding="utf-8") as f:
                f.write(good.replace("query: sys.query", "query: context"))
            self.assertIn("dify.inputs.query='context' is only valid for LLM nodes", lint_output())

            with open(prompt_path, "w", encoding="utf-8") as f:
                f.write(good.replace('{{role "user"}}', '{{role "model"}}'))
            self.assertIn("support only", lint_output())

            with open(prompt_path, "w", encoding="utf-8") as f:
                f.write(good)
            tpl = yaml.safe_load(good_tpl)
            params = tpl["workflow"]["graph"]["nodes"][1]["data"]["agent_parameters"]

            def write_tpl() -> None:
                with open(tpl_path, "w", encoding="utf-8") as f:
                    yaml.safe_dump(tpl, f, sort_keys=False)

            def build_output() -> str:
                r = self.runner.invoke(app, ["build", "-C", wf_dir, "--no-inject-env", "--out", os.path.join(tmp, "b.yml")])
                self.assertNotEqual(r.exit_code, 0, r.output)
                return r.output

            params["instruction"]["value"] = params["query"]["value"] = "@file:prompts/nope.prompt"
            write_tpl()
            self.assertIn("@file prompt target missing", lint_output())

            # query linked to a different file than instruction: lint and build both fail
            with open(os.path.join(wf_dir, "prompts", "other.prompt"), "w", encoding="utf-8") as f:
                f.write(good)
            params["instruction"]["value"] = "@file:prompts/a1_support_agent.prompt"
            params["query"]["value"] = "@file:prompts/other.prompt"
            write_tpl()
            mismatch = "agent_parameters.query links to prompts/other.prompt but agent_parameters.instruction links to prompts/a1_support_agent.prompt"
            self.assertIn(mismatch, lint_output())
            self.assertIn(mismatch, build_output())

            # query linked while instruction is inline: lint and build both fail (no raw @file: in the DSL)
            params["instruction"]["value"] = "Inline"
            params["query"]["value"] = "@file:prompts/a1_support_agent.prompt"
            write_tpl()
            self.assertIn("agent_parameters.query links to prompts/a1_support_agent.prompt", lint_output())
            self.assertIn("agent_parameters.instruction does not", build_output())

            # the file has a user block but query stays inline: ambiguous, so an error
            params["instruction"]["value"] = "@file:prompts/a1_support_agent.prompt"
            params["query"]["value"] = "{{#sys.query#}}"
            write_tpl()
            self.assertIn("has a {{role \"user\"}} block but agent_parameters.query is not linked", lint_output())

    def test_system_only_prompt_with_inline_query_renders_user_turn(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = self._import(tmp, _make_agent_chatflow_dsl())
            prompt_path = os.path.join(wf_dir, "prompts", "a1_support_agent.prompt")
            with open(prompt_path, encoding="utf-8") as f:
                src = f.read()
            with open(prompt_path, "w", encoding="utf-8") as f:
                f.write(src.replace('\n\n{{role "user"}}\n{{query}}\n', "\n").replace("  query: sys.query\n", "").replace("    query: string\n", ""))
            tpl_path = os.path.join(wf_dir, "template.yml")
            with open(tpl_path, encoding="utf-8") as f:
                tpl = yaml.safe_load(f)
            tpl["workflow"]["graph"]["nodes"][1]["data"]["agent_parameters"]["query"] = {
                "type": "variable",
                "value": ["sys", "query"],
            }
            with open(tpl_path, "w", encoding="utf-8") as f:
                yaml.safe_dump(tpl, f, sort_keys=False)

            r_lint = self.runner.invoke(app, ["lint", "-C", wf_dir, "--strict"])
            self.assertEqual(r_lint.exit_code, 0, r_lint.output)
            built = os.path.join(tmp, "built.yml")
            self.assertEqual(self.runner.invoke(app, ["build", "-C", wf_dir, "--no-inject-env", "--out", built]).exit_code, 0)
            with open(built, encoding="utf-8") as f:
                query = yaml.safe_load(f)["workflow"]["graph"]["nodes"][1]["data"]["agent_parameters"]["query"]
            self.assertEqual(query, {"type": "variable", "value": ["sys", "query"]})

            node = inspect_llm_nodes(wf_dir)[0]
            self.assertIn("query", [v["alias"] for v in node["input_vars"]])
            os.environ["LOCALE"] = "en-US"
            messages = render_llm_messages(node, {"topic": "t", "user_id": "u", "query": "Where is my refund?"})
            self.assertEqual([m["role"] for m in messages], ["system", "user"])
            self.assertEqual(messages[-1]["text"], "Where is my refund?")

    def test_eval_generate_adds_missing_tools_fixture_without_force_and_info_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = self._import(tmp, _make_agent_chatflow_dsl())
            evals_dir = os.path.join(wf_dir, "llm_evals")
            os.makedirs(evals_dir, exist_ok=True)
            dataset_path = os.path.join(evals_dir, "eval_a1_support_agent.yaml")
            with open(dataset_path, "w", encoding="utf-8") as f:
                f.write("name: edited\ncases:\n- name: mine\n  inputs: {query: hi}\n")

            r_gen = self.runner.invoke(app, ["eval", "generate", "-C", wf_dir])
            self.assertEqual(r_gen.exit_code, 0, r_gen.output)
            self.assertIn("Skip llm_evals/eval_a1_support_agent.yaml", r_gen.output)
            self.assertIn("Created llm_evals/tools_a1_support_agent.yaml", r_gen.output)
            with open(dataset_path, encoding="utf-8") as f:
                self.assertIn("name: edited", f.read())

            r_info = self.runner.invoke(app, ["info", "-C", wf_dir, "--json"])
            self.assertEqual(r_info.exit_code, 0, r_info.output)
            info = json.loads(r_info.output)
            self.assertEqual((info["llm_node_count"], info["agent_node_count"]), (0, 1))

    def test_tool_definitions_mocks_and_tool_calls_evaluator(self):
        defs = agent_tool_definitions(_agent_data())
        self.assertEqual([d["name"] for d in defs], ["search_docs"])
        self.assertEqual(defs[0]["description"], "Search the help center")
        self.assertEqual(
            defs[0]["parameters"],
            {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"},
                    "scope": {"type": "string", "enum": ["faq", "policy"], "description": "Where to search"},
                },
                "required": ["query"],
            },
        )

        array_tool = dict(_search_tool(), tool_name="tag_items", schemas=[
            {"name": "tags", "type": "array", "form": "llm", "required": True},
            {"name": "filters", "type": "object", "form": "llm",
             "input_schema": {"type": "array", "items": {"type": "integer"}, "description": "IDs"}},
        ])
        props = agent_tool_definitions(_agent_data(tools=[array_tool]))[0]["parameters"]["properties"]
        self.assertEqual(props["tags"], {"type": "array", "items": {}})
        self.assertEqual(props["filters"], {"type": "array", "items": {"type": "integer"}, "description": "IDs"})

        node_mocks = {"search_docs": [{"match": {"query": "refund"}, "result": {"hits": 1}}, {"error": "timeout"}]}
        case_mocks = {"search_docs": "case override"}
        self.assertEqual(resolve_tool_mock("search_docs", {"query": "refund"}, None, node_mocks), (True, '{"hits": 1}'))
        self.assertEqual(resolve_tool_mock("search_docs", {"query": "x"}, None, node_mocks), (True, "Error: timeout"))
        self.assertEqual(resolve_tool_mock("search_docs", {"query": "x"}, case_mocks, node_mocks), (True, "case override"))
        found, text = resolve_tool_mock("other", {"a": 1}, case_mocks, node_mocks)
        self.assertFalse(found)
        self.assertIn("no mock result for tool 'other'", text)

        calls = [
            {"name": "search_docs", "args": {"query": "refund", "scope": "faq"}},
            {"name": "fetch_page", "args": {"id": 3}},
            {"name": "search_docs", "args": {"query": "policy"}},
        ]

        def judge(ev: ToolCalls):
            ctx = EvaluatorContext(
                name="c", inputs={}, metadata=None, expected_output=None, output="",
                duration=0.0, _span_tree=None, attributes={"tool_calls": calls}, metrics={},
            )
            return ev.evaluate(ctx)

        self.assertTrue(judge(ToolCalls(calls=[{"name": "search_docs", "args": {"query": "refund"}}, "fetch_page"], ordered=True)).value)
        self.assertFalse(judge(ToolCalls(calls=["fetch_page", {"name": "search_docs", "args": {"query": "refund"}}], ordered=True)).value)
        self.assertTrue(judge(ToolCalls(counts={"search_docs": {"min": 1, "max": 2}, "fetch_page": 1})).value)
        self.assertFalse(judge(ToolCalls(counts={"search_docs": 1})).value)
        self.assertIn("forbidden", judge(ToolCalls(forbidden=["fetch_page"])).reason)
        self.assertIn("unexpected extra", judge(ToolCalls(calls=["fetch_page"], allow_extra=False)).reason)
        self.assertFalse(judge(ToolCalls(max_total=2)).value)
        # A generic spec must not consume the only call a more specific spec can match (any spec order)
        self.assertTrue(judge(ToolCalls(calls=["search_docs", {"name": "search_docs", "args": {"query": "refund"}}])).value)
        self.assertFalse(judge(ToolCalls(calls=["search_docs", "search_docs", "search_docs"])).value)

    def test_eval_run_with_mocked_tools_records_calls_and_analyze(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = self._import(tmp, _make_agent_chatflow_dsl())
            evals_dir = os.path.join(wf_dir, "llm_evals")
            os.makedirs(evals_dir, exist_ok=True)
            with open(os.path.join(evals_dir, "tools_a1_support_agent.yaml"), "w", encoding="utf-8") as f:
                yaml.safe_dump(
                    {"mocks": {"search_docs": [{"match": {"query": "refund policy"}, "result": "Refunds within 30 days"}]}},
                    f,
                )
            dataset = {
                "name": "eval_a1_support_agent",
                "cases": [
                    {
                        "name": "N-01_refund",
                        "inputs": {"topic": "billing", "user_id": "u1", "query": "refund policy"},
                        "evaluators": [
                            {"ToolCalls": {"calls": [{"name": "search_docs", "args": {"query": "refund policy"}}], "allow_extra": False}},
                            {"Contains": "30 days"},
                        ],
                    },
                    {
                        "name": "N-02_case_mock",
                        "inputs": {
                            "topic": "billing",
                            "user_id": "u1",
                            "query": "shipping",
                            "_tool_mocks": {"search_docs": "Ships in 2 days"},
                        },
                        "evaluators": [{"Contains": "2 days"}],
                    },
                    {
                        "name": "E-01_unmocked",
                        "inputs": {"topic": "billing", "user_id": "u1", "query": "warranty"},
                    },
                ],
                "evaluators": [{"IsInstance": "str"}],
            }
            with open(os.path.join(evals_dir, "eval_a1_support_agent.yaml"), "w", encoding="utf-8") as f:
                yaml.safe_dump(dataset, f, sort_keys=False)

            os.environ["LOCALE"] = "en-US"
            seen: dict = {}

            def factory(node_info):
                return lambda inputs: execute_agent_node_call(
                    node_info, inputs, model_spec=_scripted_agent_model(seen), fixture=_load_fixture(wf_dir)
                )

            rc, report = run_llm_evals(workflow_dir=wf_dir, task_factory=factory)
            self.assertEqual(rc, 1)
            by_case = {r["case_name"]: r for r in report["results"]}
            self.assertTrue(by_case["N-01_refund"]["passed"], by_case["N-01_refund"])
            self.assertEqual(
                by_case["N-01_refund"]["tool_calls"],
                [{"name": "search_docs", "args": {"query": "refund policy"}, "result": "Refunds within 30 days"}],
            )
            self.assertEqual(by_case["N-01_refund"]["output"], "Answer: Refunds within 30 days")
            self.assertTrue(by_case["N-02_case_mock"]["passed"], by_case["N-02_case_mock"])
            self.assertFalse(by_case["E-01_unmocked"]["passed"])
            self.assertFalse(by_case["E-01_unmocked"]["assertions"]["ToolMocksCovered"]["value"])

            self.assertEqual(set(seen["tools"]), {"search_docs"})
            self.assertIn("Topic: billing", seen["instructions"])
            self.assertIn("Locale: en-US / user: u1", seen["instructions"])

            analysis = analyze_llm_run(workflow_dir=wf_dir)
            cats = {c["category"] for c in analysis["clusters"]}
            self.assertIn("tool_mock_missing", cats)

    def test_mcp_header_env_refs_fail_fast(self):
        os.environ["TENANT_ID"] = "t-42"
        os.environ.pop("MISSING_VAR", None)
        self.assertEqual(_expand_env_refs("tenant ${TENANT_ID} %PATH%", "h"), "tenant t-42 %PATH%")
        with self.assertRaisesRegex(RuntimeError, "MISSING_VAR is not set"):
            _expand_env_refs("Bearer ${MISSING_VAR}", "MCP server x header Authorization")

    def test_live_tools_require_mcp_servers(self):
        node_info = {
            "node_id": "1002", "title": "Agent", "slug": "a1_agent", "source_kind": "agent_node",
            "prompt_format": "inline", "missing_files": [], "placeholders": [], "input_vars": [],
            "messages": [{"role": "system", "text": "Be brief."}, {"role": "user", "text": "hi"}],
            "tools": [], "model": {},
        }
        with self.assertRaisesRegex(RuntimeError, "no mcp_servers configured"):
            execute_agent_node_call(
                node_info, {}, model_spec=_scripted_agent_model({}), fixture={"mocks": {}, "mcp_servers": []}, live_tools=True
            )


def _load_fixture(wf_dir: str) -> dict:
    from difycult.llm.agent_eval import load_tools_fixture

    return load_tools_fixture(os.path.join(wf_dir, "llm_evals", "tools_a1_support_agent.yaml"))


if __name__ == "__main__":
    unittest.main()
