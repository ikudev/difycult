"""Tests for Dify Chatflow (`app.mode: advanced-chat`) scaffolding, linting, Dotprompt, E2E runner, and analyzer."""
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
    Graph,
    conv,
    conversation_variables,
    env,
    env_variables,
    ref,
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


class TestChatflow(unittest.TestCase):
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

    def test_create_chatflow_check_info_and_e2e_generate_validate(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = os.path.join(tmp, "my_chat")
            r_create = self.runner.invoke(app, ["create", wf_dir, "--mode", "chatflow"])
            self.assertEqual(r_create.exit_code, 0, r_create.output)
            self.assertIn("chatflow (advanced-chat)", r_create.output)

            with open(os.path.join(wf_dir, "template.yml"), encoding="utf-8") as f:
                tpl = yaml.safe_load(f)
            self.assertEqual(tpl["app"]["mode"], "advanced-chat")
            self.assertIn("conversation_variables", tpl["workflow"])
            node_types = [n["data"]["type"] for n in tpl["workflow"]["graph"]["nodes"]]
            self.assertEqual(node_types, ["start", "code", "answer"])

            # Unit test, lint --strict, build all pass out of the box
            r_chk = self.runner.invoke(app, ["check", "-C", wf_dir, "--strict", "--no-inject-env"])
            self.assertEqual(r_chk.exit_code, 0, r_chk.output)

            # `info --json` reports Chatflow metadata
            r_info = self.runner.invoke(app, ["info", "-C", wf_dir, "--json"])
            self.assertEqual(r_info.exit_code, 0, r_info.output)
            info = json.loads(r_info.stdout)
            self.assertTrue(info["is_chatflow"])
            self.assertEqual(info["app_mode"], "advanced-chat")
            self.assertEqual(info["answer_node_count"], 1)
            self.assertEqual(info["conversation_variables"], [])

            # `e2e generate` produces Chatflow cases (N-01, C-01 multi-turn, B-01, E-01) and validates cleanly
            r_gen = self.runner.invoke(app, ["e2e", "generate", "-C", wf_dir, "--force"])
            self.assertEqual(r_gen.exit_code, 0, r_gen.output)
            with open(os.path.join(wf_dir, "e2e", "testcases.json"), encoding="utf-8") as f:
                suite = json.load(f)
            self.assertEqual(suite.get("app_mode"), "advanced-chat")
            cids = [c["case_id"] for c in suite["cases"]]
            self.assertEqual(cids, ["N-01", "C-01", "B-01", "E-01"])
            self.assertIn("turns", suite["cases"][1])

            r_val = self.runner.invoke(app, ["e2e", "validate", "-C", wf_dir])
            self.assertEqual(r_val.exit_code, 0, r_val.output)
            self.assertIn("4/4 passed", r_val.stdout)

            # Unsupported --mode fails clearly
            r_bad = self.runner.invoke(app, ["create", os.path.join(tmp, "bad"), "--mode", "agent-bogus"])
            self.assertNotEqual(r_bad.exit_code, 0)

    def test_template_builder_chatflow_dotprompt_and_unpack_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = os.path.join(tmp, "chat_builder")
            os.makedirs(os.path.join(wf_dir, "nodes"))
            os.makedirs(os.path.join(wf_dir, "prompts"))

            with open(os.path.join(wf_dir, "prompts", "l1_reply.prompt"), "w", encoding="utf-8") as f:
                f.write(
                    """---
model: openai/gpt-4o-mini
input:
  schema:
    user_note: string
    turn_count: number
dify.mode: chat
dify.provider: openai
dify.inputs:
  user_note: conversation.user_note
  turn_count: conversation.turn_count
---
{{role "system"}}
Remember user note ({{user_note}}) at turn {{turn_count}}.

{{role "user"}}
Respond politely.
"""
                )

            model = {"provider": "openai", "name": "gpt-4o-mini", "mode": "chat", "completion_params": {}}
            g = Graph("1799", model=model)
            n_start = g.add(1, {"type": "start", "title": "Start", "variables": []}, x=0, y=0)
            n_assign = g.assigner(2, "Save Note", [("user_note", ["sys", "query"])], x=300, y=0)
            n_llm = g.llm(
                3,
                "Reply",
                prompt_file="l1_reply",
                memory={"window": {"enabled": True, "size": 5}},
                x=600,
                y=0,
            )
            n_ans = g.answer(4, "Answer", f"{ref(n_llm, 'text')} ({conv('turn_count')})", x=900, y=0)
            g.connect(n_start, n_assign)
            g.connect(n_assign, n_llm)
            g.connect(n_llm, n_ans)

            dsl = {
                "app": {"mode": "advanced-chat", "name": "chat_builder"},
                "kind": "app",
                "version": "0.1.5",
                "workflow": {
                    "conversation_variables": conversation_variables(
                        [("user_note", "string", "", "Last note"), ("turn_count", "number", 0)],
                        "chat_builder",
                    ),
                    "environment_variables": env_variables([], "chat_builder"),
                    "graph": {"nodes": g.nodes, "edges": g.edges, "viewport": {"x": 0, "y": 0, "zoom": 1}},
                },
            }
            with open(os.path.join(wf_dir, "template.yml"), "w", encoding="utf-8") as f:
                yaml.safe_dump(dsl, f, sort_keys=False)

            self.assertEqual(self.runner.invoke(app, ["lint", "-C", wf_dir, "--strict"]).exit_code, 0)
            built_path = os.path.join(tmp, "built_chat.yml")
            r_build = self.runner.invoke(app, ["build", "-C", wf_dir, "--no-inject-env", "--out", built_path])
            self.assertEqual(r_build.exit_code, 0, r_build.output)

            # Re-import compiled Chatflow DSL -> infers Picoschema types from conversation_variables
            reimp_dir = os.path.join(tmp, "reimp")
            self.assertEqual(self.runner.invoke(app, ["scaffold", "import", built_path, reimp_dir]).exit_code, 0)
            with open(os.path.join(reimp_dir, "prompts", "l1_reply.prompt"), encoding="utf-8") as pf:
                reimp_prompt = yaml.safe_load(pf.read().split("---")[1])
            self.assertEqual(reimp_prompt["input"]["schema"]["turn_count"], "number")
            self.assertEqual(reimp_prompt["input"]["schema"]["user_note"], "string")
            self.assertEqual(self.runner.invoke(app, ["lint", "-C", reimp_dir, "--strict"]).exit_code, 0)

    def test_lint_chatflow_and_workflow_mode_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = os.path.join(tmp, "lint_chat")
            self.assertEqual(self.runner.invoke(app, ["create", wf_dir, "--mode", "chatflow"]).exit_code, 0)
            tpl_path = os.path.join(wf_dir, "template.yml")
            with open(tpl_path, encoding="utf-8") as f:
                base_dsl = yaml.safe_load(f)

            # 1) Undeclared conversation variable
            d1 = yaml.safe_load(yaml.safe_dump(base_dsl))
            d1["workflow"]["graph"]["nodes"][2]["data"]["answer"] = "{{#conversation.missing_var#}}"
            with open(tpl_path, "w", encoding="utf-8") as f:
                yaml.safe_dump(d1, f, sort_keys=False)
            r1 = self.runner.invoke(app, ["lint", "-C", wf_dir])
            self.assertNotEqual(r1.exit_code, 0)
            self.assertIn("conversation.missing_var is not in conversation_variables", r1.output)

            # 2) `end` node in advanced-chat -> error, and missing `answer` node -> error
            d2 = yaml.safe_load(yaml.safe_dump(base_dsl))
            d2["workflow"]["graph"]["nodes"][2]["data"] = {"type": "end", "title": "End", "outputs": []}
            with open(tpl_path, "w", encoding="utf-8") as f:
                yaml.safe_dump(d2, f, sort_keys=False)
            r2 = self.runner.invoke(app, ["lint", "-C", wf_dir])
            self.assertNotEqual(r2.exit_code, 0)
            self.assertIn("use 'answer' node(s) instead", r2.output)
            self.assertIn("has no 'answer' node", r2.output)

            # 3) `answer` node in `workflow` mode -> error
            d3 = yaml.safe_load(yaml.safe_dump(base_dsl))
            d3["app"]["mode"] = "workflow"
            with open(tpl_path, "w", encoding="utf-8") as f:
                yaml.safe_dump(d3, f, sort_keys=False)
            r3 = self.runner.invoke(app, ["lint", "-C", wf_dir])
            self.assertNotEqual(r3.exit_code, 0)
            self.assertIn("Chatflow-only 'answer' node in workflow mode", r3.output)

    def test_chatflow_e2e_runner_mocked_sse_multiturn_and_analyze(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = os.path.join(tmp, "e2e_chat")
            self.assertEqual(self.runner.invoke(app, ["create", wf_dir, "--mode", "chatflow"]).exit_code, 0)

            with open(os.path.join(wf_dir, ".env"), "w", encoding="utf-8") as f:
                f.write("DIFY_BASE_URL=https://dify.example/v1\nDIFY_CHATFLOW_API_KEY=app-chat-123\n")

            # Bad case missing query/turns fails `difycult e2e validate`
            bad_suite = {"workflow": "e2e_chat", "app_mode": "advanced-chat", "cases": [{"case_id": "BAD-01", "inputs": {}}]}
            tc_path = os.path.join(wf_dir, "e2e", "testcases.json")
            with open(tc_path, "w", encoding="utf-8") as f:
                json.dump(bad_suite, f)
            r_bad_val = self.runner.invoke(app, ["e2e", "validate", "-C", wf_dir])
            self.assertNotEqual(r_bad_val.exit_code, 0)
            self.assertIn("requires a string 'query'", r_bad_val.output)

            # Passing suite: N-01 single-turn + C-01 2-turn conversation chaining
            good_suite = {
                "workflow": "e2e_chat",
                "app_mode": "advanced-chat",
                "cases": [
                    {
                        "case_id": "N-01",
                        "description": "Single turn",
                        "query": "Hello bot",
                        "inputs": {},
                        "expected": {"status": "succeeded", "answer": {"contains": "ALPHA"}},
                        "expect_nodes": ["Main"],
                    },
                    {
                        "case_id": "C-01",
                        "description": "Multi turn",
                        "turns": [
                            {"query": "Turn 1: secret is ALPHA", "expected": {"answer": {"contains": "Saved ALPHA"}}},
                            {"query": "Turn 2: what is it?", "expected": {"answer": {"contains": "ALPHA"}}},
                        ],
                    },
                ],
            }
            with open(tc_path, "w", encoding="utf-8") as f:
                json.dump(good_suite, f)

            captured_requests: list[dict] = []

            def _fake_urlopen_ok(req, timeout=120):
                body = json.loads(req.data.decode("utf-8"))
                captured_requests.append(body)
                q = body["query"]
                if q == "Hello bot":
                    return _sse_response(
                        [
                            {"event": "node_finished", "conversation_id": "conv-n01", "workflow_run_id": "run-1", "data": {"title": "Main", "node_id": "1002", "node_type": "code", "status": "succeeded"}},
                            {"event": "message", "conversation_id": "conv-n01", "message_id": "msg-1", "answer": "Hi ALPHA"},
                            {"event": "workflow_finished", "conversation_id": "conv-n01", "workflow_run_id": "run-1", "data": {"status": "succeeded", "elapsed_time": 0.2, "outputs": {}}},
                        ]
                    )
                if "Turn 1" in q:
                    return _sse_response(
                        [
                            {"event": "message", "conversation_id": "conv-multi-99", "message_id": "msg-t1", "answer": "Saved "},
                            {"event": "message", "conversation_id": "conv-multi-99", "message_id": "msg-t1", "answer": "ALPHA"},
                            {"event": "workflow_finished", "conversation_id": "conv-multi-99", "workflow_run_id": "run-t1", "data": {"status": "succeeded", "elapsed_time": 0.1, "outputs": {}}},
                        ]
                    )
                return _sse_response(
                    [
                        {"event": "message", "conversation_id": "conv-multi-99", "message_id": "msg-t2", "answer": "Your secret is ALPHA."},
                        {"event": "workflow_finished", "conversation_id": "conv-multi-99", "workflow_run_id": "run-t2", "data": {"status": "succeeded", "elapsed_time": 0.15, "outputs": {}}},
                    ]
                )

            with patch("difycult.core.e2e_runner.urllib.request.urlopen", side_effect=_fake_urlopen_ok):
                r_ok = self.runner.invoke(app, ["e2e", "run", "-C", wf_dir])
            self.assertEqual(r_ok.exit_code, 0, r_ok.output)
            self.assertIn("2/2 passed", r_ok.stdout)
            # Turn 1 of C-01 started with empty conversation_id, Turn 2 chained "conv-multi-99"
            self.assertEqual(captured_requests[1]["conversation_id"], "")
            self.assertEqual(captured_requests[2]["conversation_id"], "conv-multi-99")

            # Failing suite: answer mismatch + LLM node error -> `e2e analyze` classifies properly
            fail_suite = {
                "workflow": "e2e_chat",
                "app_mode": "advanced-chat",
                "cases": [
                    {
                        "case_id": "E-ans",
                        "description": "Answer assertion fail",
                        "query": "Ping",
                        "expected": {"status": "succeeded", "answer": {"contains": "MUST_EXIST"}},
                    },
                    {
                        "case_id": "E-llm",
                        "description": "LLM node fail",
                        "query": "Fail LLM",
                        "expected": {"status": "succeeded"},
                    },
                ],
            }
            with open(tc_path, "w", encoding="utf-8") as f:
                json.dump(fail_suite, f)

            def _fake_urlopen_fail(req, timeout=120):
                q = json.loads(req.data.decode("utf-8"))["query"]
                if q == "Ping":
                    return _sse_response(
                        [
                            {"event": "message", "conversation_id": "conv-f1", "message_id": "m1", "answer": "Pong"},
                            {"event": "workflow_finished", "conversation_id": "conv-f1", "workflow_run_id": "rf1", "data": {"status": "succeeded", "outputs": {}}},
                        ]
                    )
                return _sse_response(
                    [
                        {
                            "event": "node_finished",
                            "conversation_id": "conv-f2",
                            "workflow_run_id": "rf2",
                            "data": {"title": "Reply LLM", "node_id": "1005", "node_type": "llm", "status": "failed", "error": "rate limit"},
                        },
                        {"event": "workflow_finished", "conversation_id": "conv-f2", "workflow_run_id": "rf2", "data": {"status": "failed", "error": "rate limit", "outputs": {}}},
                    ]
                )

            with patch("difycult.core.e2e_runner.urllib.request.urlopen", side_effect=_fake_urlopen_fail):
                r_fail = self.runner.invoke(app, ["e2e", "run", "-C", wf_dir])
            self.assertEqual(r_fail.exit_code, 1, r_fail.output)

            r_an = self.runner.invoke(app, ["e2e", "analyze", "-C", wf_dir, "--json"])
            self.assertEqual(r_an.exit_code, 1, r_an.output)
            analysis = json.loads(r_an.stdout)
            cats = {c["category"]: c for c in analysis["clusters"]}
            self.assertIn("output_assertion_mismatch", cats)
            self.assertEqual(cats["node_error"]["handoff_skill"], "difycult-eval-llm")


if __name__ == "__main__":
    unittest.main()
