"""Tests for `difycult e2e run --local` (graphon engine with mocked LLM replies)."""
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

from typer.testing import CliRunner

from difycult.cli import app
from difycult.core.config import reset_dirs
from difycult.core.template_builder import Graph, dump_template, env, ref
from difycult.eval.analyzer import analyze_run
from difycult.eval.runner import run_e2e_tests

HAS_GRAPHON = importlib.util.find_spec("graphon") is not None
MODEL = {"provider": "langgenius/openai/openai", "name": "gpt-4o-mini", "mode": "chat", "completion_params": {}}
CLASSIFY = '''\
def main(text: str) -> dict:
    if text == "boom":
        raise ValueError("boom happened")
    return {"kind": "question" if text.endswith("?") else "statement", "words": len(text.split())}
'''


def _var(name="text", kind="text-input", **extra):
    return {"variable": name, "label": name, "type": kind, "required": True, "options": [], **extra}


def _dsl(g, mode="workflow", conversation=(), environment=()):
    return {
        "app": {"name": "demo", "mode": mode},
        "kind": "app",
        "version": "0.1.5",
        "dependencies": [],
        "workflow": {
            "features": {},
            "environment_variables": list(environment),
            "conversation_variables": list(conversation),
            "graph": {"nodes": g.nodes, "edges": g.edges, "viewport": {"x": 0, "y": 0, "zoom": 1}},
        },
    }


def _branching(extra_node=None, llm_extra=None):
    """Start -> Code -> If/Else -> (LLM | Template) -> End."""
    g = Graph("1", model=MODEL)
    start = g.add(1, {"type": "start", "title": "Start", "variables": [_var(max_length=40)]}, 0, 0)
    code = g.code(2, "Classify", "classify", [("text", [start, "text"], "string")], {"kind": "string", "words": "number"})
    cond = {"id": "c", "comparison_operator": "is", "value": "question", "varType": "string", "variable_selector": [code, "kind"]}
    branch = g.if_else(3, "Is question", [{"case_id": "true", "id": "true", "logical_operator": "and", "conditions": [cond]}])
    llm = g.llm(4, "Answer it", "Be brief", ref(start, "text"))
    g.nodes[-1]["data"].update(llm_extra or {})
    echo = g.add(
        5,
        {
            "type": "template-transform",
            "title": "Echo",
            "template": "{{ words }} words: {{ text|upper }}{{ missing }} " + "{{ tag }}",
            "variables": [
                {"variable": "words", "value_selector": [code, "words"]},
                {"variable": "text", "value_selector": [start, "text"]},
                {"variable": "tag", "value_selector": ["env", "TAG"]},
            ],
        },
        0,
        0,
    )
    ends = [
        g.add(n, {"type": "end", "title": t, "outputs": [{"variable": "result", "value_selector": sel, "value_type": "string"}]}, 0, 0)
        for n, t, sel in ((6, "End Q", [llm, "text"]), (7, "End S", [echo, "output"]))
    ]
    for src, dst, handle in (
        (start, code, "source"),
        (code, branch, "source"),
        (branch, llm, "true"),
        (branch, echo, "false"),
        (llm, ends[0], "source"),
        (echo, ends[1], "source"),
    ):
        g.connect(src, dst, handle)
    if extra_node:
        g.connect(start, g.add(8, extra_node, 0, 0))
    return _dsl(g, environment=[{"name": "TAG", "value": "", "value_type": "string", "id": "t"}])


class LocalRunMixin:
    def setUp(self):
        reset_dirs()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(reset_dirs)
        self.wf = os.path.join(tmp.name, "demo")
        os.makedirs(os.path.join(self.wf, "nodes"))
        os.makedirs(os.path.join(self.wf, "e2e"))
        self._write("nodes/classify.py", CLASSIFY)
        self._write(".env", "TAG=from-env\n")
        # The .env loader writes to os.environ; keep that inside each test.
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        for key in [k for k in os.environ if k.startswith("DIFY_")] + ["TAG"]:
            os.environ.pop(key, None)

    def _write(self, rel, text):
        with open(os.path.join(self.wf, rel), "w", encoding="utf-8") as f:
            f.write(text)

    def _run(self, dsl, cases, *args, **suite):
        dump_template(dsl, os.path.join(self.wf, "template.yml"))
        self._write("e2e/testcases.json", json.dumps({"workflow": "demo", "cases": cases, **suite}))
        out = io.StringIO()
        with redirect_stdout(out):
            code = run_e2e_tests(extra_args=list(args), workflow_dir=self.wf, local=True)
        return code, out.getvalue()

    def _report(self):
        root = os.path.join(self.wf, "e2e", "output")
        with open(os.path.join(root, sorted(os.listdir(root))[-1], "report.json"), encoding="utf-8") as f:
            return json.load(f)


@unittest.skipUnless(HAS_GRAPHON, "needs the graphon extra")
class TestE2ELocal(LocalRunMixin, unittest.TestCase):
    def test_branches_mocks_env_and_report(self):
        cases = [
            {
                "case_id": "Q",
                "inputs": {"text": "What is Dify?"},
                "mocks": {"Answer it": "Dify is a platform."},
                "expected": {"outputs": {"result": "Dify is a platform."}},
                "expect_nodes": ["Classify", "Answer it"],
                "expect_nodes_absent": ["Echo"],
            },
            {
                "case_id": "S",
                "inputs": {"text": "hello world"},
                "expected": {"outputs": {"result": "2 words: HELLO WORLD from-env"}},
                "expect_nodes": ["Echo"],
                "expect_nodes_absent": ["Answer it"],
            },
        ]
        code, out = self._run(_branching(), cases)
        self.assertEqual(code, 0, out)
        report = self._report()
        self.assertEqual((report["runner"], report["passed"], report["skipped"]), ("local", 2, []))
        self.assertFalse(os.path.exists(os.path.join(self.wf, "dist", "demo.yml")))

    def test_case_mock_overrides_suite_mock(self):
        case = {"inputs": {"text": "Why?"}}
        cases = [
            {**case, "case_id": "A", "expected": {"outputs": {"result": "suite"}}},
            {**case, "case_id": "B", "mocks": {"Answer it": "case"}, "expected": {"outputs": {"result": "case"}}},
        ]
        code, out = self._run(_branching(), cases, mocks={"Answer it": "suite"})
        self.assertEqual(code, 0, out)

    def test_missing_and_unknown_mocks_fail_and_are_triaged(self):
        # default-value would otherwise hide the missing reply behind a successful run.
        fallback = {"error_strategy": "default-value", "default_value": [{"key": "text", "type": "string", "value": "x"}]}
        cases = [
            {"case_id": "NONE", "inputs": {"text": "Why?"}, "expected": {"status": "partial-succeeded"}},
            {"case_id": "TYPO", "inputs": {"text": "Why?"}, "mocks": {"Anser it": "x"}},
        ]
        code, out = self._run(_branching(llm_extra=fallback), cases)
        self.assertEqual(code, 1)
        self.assertIn("no mock reply for llm node 'Answer it'", out)
        self.assertIn("Anser it", out)
        categories = {c["category"] for c in analyze_run(workflow_dir=self.wf)["clusters"]}
        self.assertEqual(categories, {"mock_reply_error"})

    def test_code_error_input_checks_and_wrong_branch(self):
        cases = [
            {"case_id": "BOOM", "inputs": {"text": "boom"}},
            {"case_id": "BOOM-OK", "inputs": {"text": "boom"}, "expected": {"status": "failed"}},
            {"case_id": "REQ", "inputs": {}},
            {"case_id": "LONG", "inputs": {"text": "x" * 41}},
            {"case_id": "BRANCH", "inputs": {"text": "hi"}, "expect_nodes": ["Answer it"]},
        ]
        code, out = self._run(_branching(), cases)
        self.assertEqual(code, 1)
        self.assertIn("[PASS] BOOM-OK", out)
        self.assertIn("boom happened", out)
        self.assertIn("text is required in input form", out)
        self.assertIn("must be less than 40 characters", out)
        self.assertNotIn("deployed app", out)
        by_case = {c["case_id"]: c["category"] for c in analyze_run(workflow_dir=self.wf)["failing_cases"]}
        self.assertEqual((by_case["BOOM"], by_case["BRANCH"]), ("node_error", "branch_mismatch"))

    def test_structured_output_classifier_and_extractor(self):
        g = Graph("1", model=MODEL)
        start = g.add(1, {"type": "start", "title": "Start", "variables": [_var()]}, 0, 0)
        classes = [{"id": "c1", "name": "Billing"}, {"id": "c2", "name": "Support"}]
        base = {"model": MODEL, "query_variable_selector": [start, "text"], "instruction": ""}
        route = g.add(2, {**base, "type": "question-classifier", "title": "Route", "classes": classes, "vision": {"enabled": False}}, 0, 0)
        param = {"name": "city", "type": "string", "description": "City", "required": True}
        extract = g.add(
            3,
            {
                "type": "parameter-extractor",
                "title": "Extract",
                "model": MODEL,
                "query": [start, "text"],
                "parameters": [param],
                "reasoning_mode": "prompt",
                "vision": {"enabled": False},
            },
            0,
            0,
        )
        llm = g.llm(4, "Score", "Score it", ref(extract, "city"))
        schema = {"type": "object", "properties": {"score": {"type": "number"}}, "required": ["score"]}
        g.nodes[-1]["data"].update({"structured_output_enabled": True, "structured_output": {"schema": schema}})
        outputs = [
            {"variable": "city", "value_selector": [extract, "city"], "value_type": "string"},
            {"variable": "score", "value_selector": [llm, "structured_output", "score"], "value_type": "number"},
        ]
        end = g.add(5, {"type": "end", "title": "End", "outputs": outputs}, 0, 0)
        other = g.add(6, {"type": "end", "title": "Billing end", "outputs": []}, 0, 0)
        for src, dst, handle in ((start, route, "source"), (route, extract, "c2"), (route, other, "c1"), (extract, llm, "source"), (llm, end, "source")):
            g.connect(src, dst, handle)
        mocks = {"Route": "Support", "Extract": {"city": "Tokyo"}, "Score": {"score": 7}}
        cases = [
            {"case_id": "OK", "inputs": {"text": "x"}, "expected": {"outputs": {"city": "Tokyo", "score": 7}}},
            {"case_id": "CLASS", "inputs": {"text": "x"}, "mocks": {"Route": "Sales"}},
            {"case_id": "SHAPE", "inputs": {"text": "x"}, "mocks": {"Score": "seven"}},
        ]
        code, out = self._run(_dsl(g), cases, mocks=mocks)
        self.assertEqual(code, 1)
        self.assertIn("[PASS] OK", out)
        self.assertIn("is not one of its classes ['Billing', 'Support']", out)
        self.assertIn("mock reply for 'Score' must be a JSON object", out)

    def test_chatflow_turns_keep_conversation_variables(self):
        g = Graph("1", model=MODEL)
        start = g.add(1, {"type": "start", "title": "Start", "variables": []}, 0, 0)
        llm = g.llm(2, "Reply", "Be brief", "{{#sys.query#}}")
        item = {
            "input_type": "variable",
            "operation": "append",
            "value": ["sys", "query"],
            "variable_selector": ["conversation", "seen"],
            "write_mode": "over-write",
        }
        assign = g.add(3, {"type": "assigner", "title": "Remember", "version": "2", "items": [item]}, 0, 0)
        text = f"{ref(llm, 'text')} #{{{{#sys.dialogue_count#}}}} {{{{#conversation.seen#}}}}"
        answer = g.answer(4, "Answer", text)
        for src, dst in ((start, llm), (llm, assign), (assign, answer)):
            g.connect(src, dst)
        seen = {"id": "s", "name": "seen", "value_type": "array[string]", "value": [], "selector": ["conversation", "seen"]}
        turns = [
            {"query": "alpha", "mocks": {"Reply": "one"}, "expected": {"answer": {"regex": "^one #1 .*alpha"}}},
            {"query": "beta", "expected": {"answer": {"regex": "(?s)^two #2 .*alpha.*beta"}}},
        ]
        case = {"case_id": "T", "mocks": {"Reply": "two"}, "turns": turns}
        # A second conversation must not see the first one's variables.
        fresh = {"case_id": "FRESH", "query": "gamma", "expected": {"answer": {"not_contains": "alpha"}}, "mocks": {"Reply": "x"}}
        code, out = self._run(_dsl(g, "advanced-chat", [seen]), [case, fresh])
        self.assertEqual(code, 0, out)

    def test_iteration_runs_code_for_each_item(self):
        self._write("nodes/split.py", "def main(text: str) -> dict:\n    return {'items': text.split()}\n")
        self._write("nodes/shout.py", "def main(item: str) -> dict:\n    return {'out': item.upper()}\n")
        g = Graph("1")
        start = g.add(1, {"type": "start", "title": "Start", "variables": [_var()]}, 0, 0)
        split = g.code(2, "Split", "split", [("text", [start, "text"], "string")], {"items": "array[string]"})
        loop = g.nid(3)
        inner = {"isInIteration": True, "iteration_id": loop}
        g.add(3, {
            "type": "iteration", "title": "Each", "start_node_id": f"{loop}start", "iterator_selector": [split, "items"],
            "output_selector": [g.nid(4), "out"], "output_type": "array[string]", "is_parallel": False,
            "parallel_nums": 10, "error_handle_mode": "terminated", "flatten_output": True,
        }, 0, 0)
        g.nodes.append({"id": f"{loop}start", "parentId": loop, "type": "custom-iteration-start", "position": {"x": 0, "y": 0}, "data": {"type": "iteration-start", "title": "", **inner}})
        shout = g.code(4, "Shout", "shout", [("item", [loop, "item"], "string")], {"out": "string"})
        g.nodes[-1].update(parentId=loop)
        g.nodes[-1]["data"].update(inner)
        end = g.add(5, {"type": "end", "title": "End", "outputs": [{"variable": "out", "value_selector": [loop, "output"], "value_type": "array[string]"}]}, 0, 0)
        g.connect(start, split)
        g.connect(split, loop)
        g.edges.append({
            "id": "inner", "source": f"{loop}start", "sourceHandle": "source", "target": shout, "targetHandle": "target",
            "type": "custom", "data": {"sourceType": "iteration-start", "targetType": "code", **inner},
        })
        g.connect(loop, end)
        code, out = self._run(_dsl(g), [{"case_id": "I", "inputs": {"text": "a b"}, "expected": {"outputs": {"out": ["A", "B"]}}}])
        self.assertEqual(code, 0, out)

    def test_unsupported_nodes_apps_and_files(self):
        tool = {"type": "tool", "title": "Search", "tool_name": "s", "provider_id": "p"}
        code, out = self._run(_branching(extra_node=tool), [{"case_id": "A", "inputs": {"text": "x"}}])
        self.assertEqual(code, 2)
        self.assertIn("cannot run these nodes: 'Search' (tool)", out)

        doc = {"type": "document", "transfer_method": "local_file", "local_path": "a.pdf"}
        cases = [{"case_id": "F", "inputs": {"text": "x", "doc": [doc]}}, {"case_id": "A", "inputs": {"text": "x"}}]
        code, out = self._run(_branching(), cases)
        self.assertEqual(code, 0, out)
        self.assertIn("[SKIP] F", out)
        self.assertIn("1/1 passed, 1 skipped", out)
        self.assertEqual(self._run(_branching(), cases, "--case", "F")[0], 2)

        chat = {"app": {"name": "d", "mode": "chat"}, "kind": "app", "version": "0.1.5", "model_config": {"model": MODEL, "pre_prompt": "Hi"}}
        code, out = self._run(chat, [{"case_id": "A", "query": "x"}])
        self.assertEqual(code, 2)
        self.assertIn("only Workflow and Chatflow apps", out)

    def test_local_ignores_custom_runner(self):
        self._write("e2e/run_e2e.py", "raise SystemExit(7)\n")
        code, out = self._run(_branching(), [{"case_id": "A", "inputs": {"text": "x"}}])
        self.assertEqual(code, 0, out)

    def test_non_ascii_text_survives_code_and_templates(self):
        text = "\u6771\u4eac \u2603 \U0001f600"
        case = {"case_id": "JA", "inputs": {"text": text}, "expected": {"outputs": {"result": f"3 words: {text} from-env"}}}
        code, out = self._run(_branching(), [case])
        self.assertEqual(code, 0, out)

    @unittest.skipUnless(shutil.which("node"), "needs Node.js")
    def test_javascript_code_node(self):
        g = Graph("1")
        start = g.add(1, {"type": "start", "title": "Start", "variables": [_var()]}, 0, 0)
        code = g.add(
            2,
            {
                "type": "code",
                "title": "JS",
                "code_language": "javascript",
                "code": "function main({text}) {\n  return {out: text + '\u6771', size: text.length}\n}\n",
                "variables": [{"variable": "text", "value_selector": [start, "text"], "value_type": "string"}],
                "outputs": {"out": {"type": "string", "children": None}, "size": {"type": "number", "children": None}},
            },
            0,
            0,
        )
        outputs = [{"variable": k, "value_selector": [code, k], "value_type": t} for k, t in (("out", "string"), ("size", "number"))]
        end = g.add(3, {"type": "end", "title": "End", "outputs": outputs}, 0, 0)
        g.connect(start, code)
        g.connect(code, end)
        case = {"case_id": "JS", "inputs": {"text": "\u4eac"}, "expected": {"outputs": {"out": "\u4eac\u6771", "size": 1}}}
        code_, out = self._run(_dsl(g), [case])
        self.assertEqual(code_, 0, out)

    def test_timeout_stops_a_hanging_code_node(self):
        self._write("nodes/classify.py", "def main(text: str) -> dict:\n    while True:\n        pass\n")
        code, out = self._run(_branching(), [{"case_id": "A", "inputs": {"text": "x"}}], "--timeout", "1")
        self.assertEqual(code, 1)
        self.assertRegex(out, "timed out after 1s|Maximum execution time exceeded")

    def test_dry_run_checks_nodes_without_running(self):
        code, out = self._run(_branching(), [{"case_id": "A", "inputs": {"text": "boom"}}], "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.isdir(os.path.join(self.wf, "e2e", "output")))


class TestE2ELocalWithoutGraphon(LocalRunMixin, unittest.TestCase):
    def test_missing_extra_explains_install(self):
        self._write("e2e/testcases.json", '{"cases": [{"case_id": "A"}]}')
        with mock.patch.dict(sys.modules, {"graphon.dsl": None}):
            sys.modules.pop("difycult.eval.local_runner", None)
            res = CliRunner().invoke(app, ["e2e", "run", "--local", "-C", self.wf])
        self.assertEqual(res.exit_code, 1)
        self.assertIn("difycult[graphon]", res.output)
        self.assertIn("--python 3.13", res.output)

    def test_cli_does_not_import_graphon(self):
        probe = "import sys, difycult.cli; sys.exit(any(m.split('.')[0] == 'graphon' for m in sys.modules))"
        self.assertEqual(subprocess.run([sys.executable, "-c", probe]).returncode, 0)


if __name__ == "__main__":
    unittest.main()
