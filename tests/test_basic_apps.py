"""Tests for Dify Chatbot (`chat`), Agent (`agent-chat`), and Completion (`completion`) apps."""
import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch

import yaml
from typer.testing import CliRunner

from difycult.cli import app
from difycult.core.config import reset_dirs
from difycult.core.template_builder import (
    agent_tool,
    build_model_config_dsl,
    user_input_field,
    write_template,
)


def _sse_response(events: list[dict]):
    payload = "".join(f"data: {json.dumps(ev)}\n\n" for ev in events).encode("utf-8")

    class _FakeResp:
        def __init__(self, data: bytes):
            self._buf = io.BytesIO(data)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def __iter__(self):
            return iter(self._buf)

    return _FakeResp(payload)


class TestBasicApps(unittest.TestCase):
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

    def test_create_check_deploy_info_eval_and_e2e_for_all_three_modes(self):
        expectations = [
            ("chatbot", "chat", ["N-01", "C-01", "B-01", "E-01"], ["topic"]),
            ("agent", "agent-chat", ["N-01", "C-01", "B-01", "E-01"], []),
            ("completion", "completion", ["N-01", "B-01", "E-01"], ["text"]),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for cli_mode, expected_mode, expected_cases, expected_inputs in expectations:
                wf_dir = os.path.join(tmp, f"app_{cli_mode}")
                r_create = self.runner.invoke(app, ["create", wf_dir, "--mode", cli_mode])
                self.assertEqual(r_create.exit_code, 0, r_create.output)
                self.assertFalse(os.path.exists(os.path.join(wf_dir, "nodes")))
                self.assertFalse(os.path.exists(os.path.join(wf_dir, "tests")))
                self.assertTrue(os.path.isfile(os.path.join(wf_dir, "prompts", "pre_prompt.prompt")))

                with open(os.path.join(wf_dir, "template.yml"), encoding="utf-8") as f:
                    tpl = yaml.safe_load(f)
                self.assertEqual(tpl["app"]["mode"], expected_mode)
                self.assertIn("model_config", tpl)
                self.assertNotIn("workflow", tpl)

                r_chk = self.runner.invoke(app, ["check", "-C", wf_dir, "--strict", "--no-inject-env"])
                self.assertEqual(r_chk.exit_code, 0, r_chk.output)

                with patch("urllib.request.urlopen", side_effect=AssertionError("Must not call network on --dry-run")):
                    r_dep = self.runner.invoke(app, ["deploy", "-C", wf_dir, "--dry-run", "--app-id", "app-mc"])
                self.assertEqual(r_dep.exit_code, 0, r_dep.output)
                self.assertIn("Dry run complete", r_dep.stdout)

                r_info = self.runner.invoke(app, ["info", "-C", wf_dir, "--json"])
                self.assertEqual(r_info.exit_code, 0, r_info.output)
                info = json.loads(r_info.stdout)
                self.assertTrue(info["is_model_config"])
                self.assertEqual(info["app_mode"], expected_mode)
                self.assertEqual(info["start_inputs"], expected_inputs)
                self.assertEqual(info["llm_node_count"], 1)

                r_es = self.runner.invoke(app, ["eval", "status", "-C", wf_dir, "--json"])
                self.assertEqual(r_es.exit_code, 0, r_es.output)
                es = json.loads(r_es.stdout)
                self.assertEqual(es["llm_node_count"], 1)
                self.assertEqual(es["nodes"][0]["slug"], "pre_prompt")

                r_eg = self.runner.invoke(app, ["eval", "generate", "-C", wf_dir, "--force"])
                self.assertEqual(r_eg.exit_code, 0, r_eg.output)
                r_er = self.runner.invoke(app, ["eval", "run", "-C", wf_dir, "--dry-run"])
                self.assertEqual(r_er.exit_code, 0, r_er.output)

                r_e2eg = self.runner.invoke(app, ["e2e", "generate", "-C", wf_dir, "--force"])
                self.assertEqual(r_e2eg.exit_code, 0, r_e2eg.output)
                with open(os.path.join(wf_dir, "e2e", "testcases.json"), encoding="utf-8") as f:
                    suite = json.load(f)
                self.assertEqual(suite["app_mode"], expected_mode)
                self.assertEqual([c["case_id"] for c in suite["cases"]], expected_cases)

                r_e2ev = self.runner.invoke(app, ["e2e", "validate", "-C", wf_dir])
                self.assertEqual(r_e2ev.exit_code, 0, r_e2ev.output)

    def test_template_builder_model_config_build_and_unpack_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = os.path.join(tmp, "my_agent")
            os.makedirs(os.path.join(wf_dir, "prompts"))
            with open(os.path.join(wf_dir, "prompts", "pre_prompt.prompt"), "w", encoding="utf-8") as f:
                f.write(
                    """---
model: openai/gpt-4o
config:
  temperature: 0.2
input:
  schema:
    domain: string
    max_items: number
dify.mode: chat
dify.provider: openai
dify.app_mode: agent-chat
---
{{role "system"}}
Research {{domain}} with at most {{max_items}} items.
"""
                )

            dsl = build_model_config_dsl(
                "my_agent",
                mode="agent",
                prompt_file="pre_prompt",
                user_input_form=[
                    user_input_field("domain", "text-input", required=True),
                    user_input_field("max_items", "number", default=3, required=False),
                ],
                agent_tools=[agent_tool("google_search", "google")],
            )
            write_template(dsl, os.path.join(wf_dir, "template.yml"))

            r_lint = self.runner.invoke(app, ["lint", "-C", wf_dir, "--strict"])
            self.assertEqual(r_lint.exit_code, 0, r_lint.output)

            built_path = os.path.join(tmp, "built_agent.yml")
            r_build = self.runner.invoke(app, ["build", "-C", wf_dir, "--no-inject-env", "--out", built_path])
            self.assertEqual(r_build.exit_code, 0, r_build.output)

            with open(built_path, encoding="utf-8") as f:
                built_dsl = yaml.safe_load(f)
            self.assertEqual(built_dsl["model_config"]["model"]["name"], "gpt-4o")
            self.assertEqual(built_dsl["model_config"]["model"]["completion_params"]["temperature"], 0.2)
            self.assertEqual(
                built_dsl["model_config"]["pre_prompt"].strip(),
                "Research {{domain}} with at most {{max_items}} items.",
            )

            # Re-import compiled DSL -> extracts pre_prompt.prompt with Picoschema inferred from user_input_form
            reimp_dir = os.path.join(tmp, "reimp_agent")
            r_imp = self.runner.invoke(app, ["scaffold", "import", built_path, reimp_dir])
            self.assertEqual(r_imp.exit_code, 0, r_imp.output)
            self.assertFalse(os.path.exists(os.path.join(reimp_dir, "nodes")))
            with open(os.path.join(reimp_dir, "prompts", "pre_prompt.prompt"), encoding="utf-8") as pf:
                reimp_fm = yaml.safe_load(pf.read().split("---")[1])
            self.assertEqual(reimp_fm["input"]["schema"]["domain"], "string")
            self.assertEqual(reimp_fm["input"]["schema"]["max_items"], "number")
            self.assertEqual(reimp_fm["dify.app_mode"], "agent-chat")

            # Agent `e2e generate` includes T-01 tool test case
            r_gen = self.runner.invoke(app, ["e2e", "generate", "-C", reimp_dir, "--force"])
            self.assertEqual(r_gen.exit_code, 0, r_gen.output)
            with open(os.path.join(reimp_dir, "e2e", "testcases.json"), encoding="utf-8") as f:
                suite = json.load(f)
            t01 = next((c for c in suite["cases"] if c["case_id"] == "T-01"), None)
            self.assertIsNotNone(t01)
            self.assertEqual(t01["expect_tools"], ["google_search"])

            self.assertEqual(self.runner.invoke(app, ["lint", "-C", reimp_dir, "--strict"]).exit_code, 0)

    def test_lint_model_config_checks_and_inline_extract(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = os.path.join(tmp, "lint_bot")
            self.assertEqual(self.runner.invoke(app, ["create", wf_dir, "--mode", "chatbot"]).exit_code, 0)
            tpl_path = os.path.join(wf_dir, "template.yml")
            prompt_path = os.path.join(wf_dir, "prompts", "pre_prompt.prompt")
            with open(tpl_path, encoding="utf-8") as f:
                base_dsl = yaml.safe_load(f)

            # 1) Undeclared variable in Dotprompt
            with open(prompt_path, "w", encoding="utf-8") as f:
                f.write("---\nmodel: openai/gpt-4o-mini\n---\n{{role \"system\"}}\nHello {{missing_var}}\n")
            r1 = self.runner.invoke(app, ["lint", "-C", wf_dir])
            self.assertNotEqual(r1.exit_code, 0)
            self.assertIn("missing_var", r1.output)

            # 2) Inline pre_prompt triggers warning, fixed by `difycult eval extract`
            d_inline = yaml.safe_load(yaml.safe_dump(base_dsl))
            d_inline["model_config"]["pre_prompt"] = "You help with {{topic}}."
            with open(tpl_path, "w", encoding="utf-8") as f:
                yaml.safe_dump(d_inline, f, sort_keys=False)
            r_warn = self.runner.invoke(app, ["lint", "-C", wf_dir, "--strict"])
            self.assertNotEqual(r_warn.exit_code, 0)
            self.assertIn("inline instead of @file:", r_warn.output)

            r_ext = self.runner.invoke(app, ["eval", "extract", "-C", wf_dir])
            self.assertEqual(r_ext.exit_code, 0, r_ext.output)
            self.assertEqual(self.runner.invoke(app, ["lint", "-C", wf_dir, "--strict"]).exit_code, 0)

            # 3) agent_mode enabled in chat mode -> error
            d_bad_agent = yaml.safe_load(yaml.safe_dump(base_dsl))
            d_bad_agent["model_config"]["agent_mode"]["enabled"] = True
            with open(tpl_path, "w", encoding="utf-8") as f:
                yaml.safe_dump(d_bad_agent, f, sort_keys=False)
            r_bad_ag = self.runner.invoke(app, ["lint", "-C", wf_dir])
            self.assertNotEqual(r_bad_ag.exit_code, 0)
            self.assertIn("agent_mode.enabled is only valid for mode 'agent-chat'", r_bad_ag.output)

            # 4) agent-chat checks: enabled false, bad strategy, incomplete tool
            d_ag = yaml.safe_load(yaml.safe_dump(base_dsl))
            d_ag["app"]["mode"] = "agent-chat"
            d_ag["model_config"]["agent_mode"] = {
                "enabled": True,
                "strategy": "bogus_strategy",
                "tools": [{"tool_name": "search"}],
            }
            with open(tpl_path, "w", encoding="utf-8") as f:
                yaml.safe_dump(d_ag, f, sort_keys=False)
            r_ag = self.runner.invoke(app, ["lint", "-C", wf_dir])
            self.assertNotEqual(r_ag.exit_code, 0)
            self.assertIn("agent_mode.strategy", r_ag.output)
            self.assertIn("provider_id", r_ag.output)

            # 5) workflow block inside chat mode -> error; missing workflow block in workflow mode -> error
            d_both = yaml.safe_load(yaml.safe_dump(base_dsl))
            d_both["workflow"] = {}
            with open(tpl_path, "w", encoding="utf-8") as f:
                yaml.safe_dump(d_both, f, sort_keys=False)
            r_both = self.runner.invoke(app, ["lint", "-C", wf_dir])
            self.assertNotEqual(r_both.exit_code, 0)
            self.assertIn("must not define a top-level 'workflow' section", r_both.output)

            d_wf_missing = yaml.safe_load(yaml.safe_dump(base_dsl))
            d_wf_missing["app"]["mode"] = "workflow"
            del d_wf_missing["model_config"]
            with open(tpl_path, "w", encoding="utf-8") as f:
                yaml.safe_dump(d_wf_missing, f, sort_keys=False)
            r_wfm = self.runner.invoke(app, ["lint", "-C", wf_dir])
            self.assertNotEqual(r_wfm.exit_code, 0)
            self.assertIn("requires a top-level 'workflow' section", r_wfm.output)

    def test_e2e_mocked_sse_for_chatbot_agent_and_completion(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1) Chatbot multi-turn (message_end without workflow_finished)
            bot_dir = os.path.join(tmp, "bot")
            self.assertEqual(self.runner.invoke(app, ["create", bot_dir, "--mode", "chatbot"]).exit_code, 0)
            with open(os.path.join(bot_dir, ".env"), "w", encoding="utf-8") as f:
                f.write("DIFY_BASE_URL=https://dify.example/v1\nDIFY_CHAT_API_KEY=app-chat-key\n")
            bot_suite = {
                "workflow": "bot",
                "app_mode": "chat",
                "cases": [
                    {
                        "case_id": "C-01",
                        "description": "Chatbot 2-turn",
                        "turns": [
                            {"query": "Hi, my code is ZETA", "expected": {"answer": {"contains": "Noted ZETA"}}},
                            {"query": "Repeat code", "expected": {"answer": {"contains": "ZETA"}}},
                        ],
                    }
                ],
            }
            with open(os.path.join(bot_dir, "e2e", "testcases.json"), "w", encoding="utf-8") as f:
                json.dump(bot_suite, f)

            bot_reqs: list[tuple[str, dict]] = []

            def _bot_urlopen(req, timeout=120):
                body = json.loads(req.data.decode("utf-8"))
                bot_reqs.append((req.full_url, body))
                if "ZETA" in body["query"]:
                    return _sse_response(
                        [
                            {"event": "message", "conversation_id": "conv-bot-1", "message_id": "m1", "answer": "Noted ZETA"},
                            {"event": "message_end", "conversation_id": "conv-bot-1", "message_id": "m1"},
                        ]
                    )
                return _sse_response(
                    [
                        {"event": "message", "conversation_id": "conv-bot-1", "message_id": "m2", "answer": "Code: ZETA"},
                        {"event": "message_end", "conversation_id": "conv-bot-1", "message_id": "m2"},
                    ]
                )

            with patch("difycult.core.e2e_runner.urllib.request.urlopen", side_effect=_bot_urlopen):
                r_bot = self.runner.invoke(app, ["e2e", "run", "-C", bot_dir])
            self.assertEqual(r_bot.exit_code, 0, r_bot.output)
            self.assertTrue(bot_reqs[0][0].endswith("/chat-messages"))
            self.assertEqual(bot_reqs[0][1]["conversation_id"], "")
            self.assertEqual(bot_reqs[1][1]["conversation_id"], "conv-bot-1")

            # 2) Agent: expect_tools pass + expect_tools failure -> tool_assertion_mismatch
            ag_dir = os.path.join(tmp, "agent")
            self.assertEqual(self.runner.invoke(app, ["create", ag_dir, "--mode", "agent"]).exit_code, 0)
            with open(os.path.join(ag_dir, ".env"), "w", encoding="utf-8") as f:
                f.write("DIFY_BASE_URL=https://dify.example/v1\nDIFY_AGENT_API_KEY=app-ag-key\n")
            ag_suite = {
                "workflow": "agent",
                "app_mode": "agent-chat",
                "cases": [
                    {
                        "case_id": "T-01",
                        "description": "Uses search tool",
                        "query": "Search weather",
                        "expect_tools": ["google_search"],
                        "expect_tools_absent": ["dangerous_tool"],
                        "expected": {"answer": {"contains": "Sunny"}},
                    },
                    {
                        "case_id": "T-02",
                        "description": "Missing expected tool",
                        "query": "Skip tool",
                        "expect_tools": ["calculator"],
                    },
                ],
            }
            with open(os.path.join(ag_dir, "e2e", "testcases.json"), "w", encoding="utf-8") as f:
                json.dump(ag_suite, f)

            def _ag_urlopen(req, timeout=120):
                q = json.loads(req.data.decode("utf-8"))["query"]
                if "weather" in q:
                    return _sse_response(
                        [
                            {"event": "agent_thought", "conversation_id": "c-a1", "message_id": "ma1", "tool": "google_search"},
                            {"event": "agent_message", "conversation_id": "c-a1", "message_id": "ma1", "answer": "Sunny today"},
                            {"event": "message_end", "conversation_id": "c-a1", "message_id": "ma1"},
                        ]
                    )
                return _sse_response(
                    [
                        {"event": "agent_message", "conversation_id": "c-a2", "message_id": "ma2", "answer": "42"},
                        {"event": "message_end", "conversation_id": "c-a2", "message_id": "ma2"},
                    ]
                )

            with patch("difycult.core.e2e_runner.urllib.request.urlopen", side_effect=_ag_urlopen):
                r_ag = self.runner.invoke(app, ["e2e", "run", "-C", ag_dir])
            self.assertEqual(r_ag.exit_code, 1, r_ag.output)
            self.assertIn("[PASS] T-01", r_ag.stdout)
            self.assertIn("[FAIL] T-02", r_ag.stdout)

            r_ag_an = self.runner.invoke(app, ["e2e", "analyze", "-C", ag_dir, "--json"])
            self.assertEqual(r_ag_an.exit_code, 1, r_ag_an.output)
            ag_clusters = {c["category"]: c for c in json.loads(r_ag_an.stdout)["clusters"]}
            self.assertIn("tool_assertion_mismatch", ag_clusters)
            self.assertEqual(ag_clusters["tool_assertion_mismatch"]["handoff_skill"], "difycult-eval-llm")

            # 3) Completion: POST /v1/completion-messages + answer mismatch -> difycult-eval-llm
            comp_dir = os.path.join(tmp, "comp")
            self.assertEqual(self.runner.invoke(app, ["create", comp_dir, "--mode", "completion"]).exit_code, 0)
            with open(os.path.join(comp_dir, ".env"), "w", encoding="utf-8") as f:
                f.write("DIFY_BASE_URL=https://dify.example/v1\nDIFY_COMPLETION_API_KEY=app-comp-key\n")
            comp_suite = {
                "workflow": "comp",
                "app_mode": "completion",
                "cases": [
                    {
                        "case_id": "N-01",
                        "description": "Completion pass",
                        "inputs": {"text": "alpha"},
                        "expected": {"status": "succeeded", "answer": {"contains": "OK"}},
                    },
                    {
                        "case_id": "E-01",
                        "description": "Completion fail",
                        "inputs": {"text": "beta"},
                        "expected": {"status": "succeeded", "answer": {"contains": "MISSING"}},
                    },
                ],
            }
            with open(os.path.join(comp_dir, "e2e", "testcases.json"), "w", encoding="utf-8") as f:
                json.dump(comp_suite, f)

            comp_urls: list[str] = []

            def _comp_urlopen(req, timeout=120):
                comp_urls.append(req.full_url)
                text_in = json.loads(req.data.decode("utf-8"))["inputs"]["text"]
                ans = "Result OK" if text_in == "alpha" else "Result wrong"
                return _sse_response(
                    [
                        {"event": "message", "message_id": "mc1", "answer": ans},
                        {"event": "message_end", "message_id": "mc1"},
                    ]
                )

            with patch("difycult.core.e2e_runner.urllib.request.urlopen", side_effect=_comp_urlopen):
                r_comp = self.runner.invoke(app, ["e2e", "run", "-C", comp_dir])
            self.assertEqual(r_comp.exit_code, 1, r_comp.output)
            self.assertTrue(all(u.endswith("/completion-messages") for u in comp_urls))
            self.assertIn("1/2 passed", r_comp.stdout)

            r_comp_an = self.runner.invoke(app, ["e2e", "analyze", "-C", comp_dir, "--json"])
            self.assertEqual(r_comp_an.exit_code, 1, r_comp_an.output)
            comp_clusters = {c["category"]: c for c in json.loads(r_comp_an.stdout)["clusters"]}
            self.assertIn("output_assertion_mismatch", comp_clusters)
            self.assertEqual(comp_clusters["output_assertion_mismatch"]["handoff_skill"], "difycult-eval-llm")


if __name__ == "__main__":
    unittest.main()
