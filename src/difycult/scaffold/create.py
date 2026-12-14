"""Create a blank workflow directory or scaffold one from a DSL/.ifpkg file."""
import json
import os
from typing import Optional
import yaml

from difycult.core.config import (
    BlockDumper,
    get_workflow_dir,
    get_workflow_name,
    resolve_dist_dir,
)
from difycult.scaffold.unpack import (
    DEFAULT_GITIGNORE,
    NODES_INIT_CODE,
    unpack_dsl,
)

DEFAULT_DSL_VERSION = "0.1.5"

DEFAULT_ENV_TEXT = (
    "DIFY_BASE_URL=https://api.dify.ai/v1\n"
    "DIFY_CONSOLE_API_URL=https://cloud.dify.ai/console/api\n"
    "DIFY_APP_ID=\n"
    "DIFY_CONSOLE_TOKEN=\n"
    "DIFY_WORKFLOW_API_KEY=\n"
)

STARTER_NODE_CODE = '''"""Starter Code node."""


def main(text: str) -> dict:
    return {"result": text}
'''

STARTER_TEST_CODE = '''"""Unit tests for Main (nodes/n1_main.py)."""
import unittest

from nodes.n1_main import main


class Test_n1_main(unittest.TestCase):
    def test_returns_result(self):
        self.assertEqual(main("hello"), {"result": "hello"})


if __name__ == "__main__":
    unittest.main()
'''


STARTER_CHATFLOW_NODE_CODE = '''"""Starter Chatflow Code node."""


def main(query: str) -> dict:
    return {"result": query}
'''

STARTER_CHATFLOW_TEST_CODE = '''"""Unit tests for Main (nodes/n1_main.py)."""
import unittest

from nodes.n1_main import main


class Test_n1_main(unittest.TestCase):
    def test_returns_result(self):
        self.assertEqual(main(query="hello"), {"result": "hello"})


if __name__ == "__main__":
    unittest.main()
'''


def normalize_app_mode(mode: Optional[str]) -> str:
    """Normalize user-supplied app mode ('workflow' | 'chatflow' | 'advanced-chat')."""
    raw = (mode or "workflow").strip().lower()
    if raw == "workflow":
        return "workflow"
    if raw in ("chatflow", "advanced-chat"):
        return "advanced-chat"
    raise ValueError(f"Unsupported app mode '{mode}'. Choose 'workflow' or 'chatflow' ('advanced-chat').")


def _write_if_missing(path: str, content: str) -> None:
    if not os.path.isfile(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)


def build_blank_dsl(workflow_name: str, dsl_version: str = DEFAULT_DSL_VERSION) -> dict:
    """Return a minimal valid Dify Workflow DSL (Start -> Code -> End)."""
    return {
        "app": {
            "description": "",
            "icon": "🤖",
            "icon_background": "#FFEAD5",
            "icon_type": "emoji",
            "mode": "workflow",
            "name": workflow_name,
            "use_icon_as_answer_icon": False,
        },
        "dependencies": [],
        "kind": "app",
        "version": dsl_version,
        "workflow": {
            "conversation_variables": [],
            "environment_variables": [],
            "features": {
                "file_upload": {
                    "enabled": False,
                },
                "opening_statement": "",
                "retriever_resource": {"enabled": False},
                "sensitive_word_avoidance": {"enabled": False},
                "speech_to_text": {"enabled": False},
                "suggested_questions": [],
                "suggested_questions_after_answer": {"enabled": False},
                "text_to_speech": {"enabled": False, "language": "", "voice": ""},
            },
            "graph": {
                "edges": [
                    {
                        "data": {
                            "isInIteration": False,
                            "isInLoop": False,
                            "sourceType": "start",
                            "targetType": "code",
                        },
                        "id": "1001-source-1002-target",
                        "source": "1001",
                        "sourceHandle": "source",
                        "target": "1002",
                        "targetHandle": "target",
                        "type": "custom",
                        "zIndex": 0,
                    },
                    {
                        "data": {
                            "isInIteration": False,
                            "isInLoop": False,
                            "sourceType": "code",
                            "targetType": "end",
                        },
                        "id": "1002-source-1003-target",
                        "source": "1002",
                        "sourceHandle": "source",
                        "target": "1003",
                        "targetHandle": "target",
                        "type": "custom",
                        "zIndex": 0,
                    },
                ],
                "nodes": [
                    {
                        "data": {
                            "desc": "",
                            "selected": False,
                            "title": "Start",
                            "type": "start",
                            "variables": [
                                {
                                    "label": "text",
                                    "max_length": 256,
                                    "options": [],
                                    "required": True,
                                    "type": "text-input",
                                    "variable": "text",
                                }
                            ],
                        },
                        "height": 90,
                        "id": "1001",
                        "position": {"x": 80, "y": 200},
                        "positionAbsolute": {"x": 80, "y": 200},
                        "selected": False,
                        "sourcePosition": "right",
                        "targetPosition": "left",
                        "type": "custom",
                        "width": 242,
                    },
                    {
                        "data": {
                            "code": "@file:nodes/n1_main.py",
                            "code_language": "python3",
                            "desc": "",
                            "outputs": {
                                "result": {"children": None, "type": "string"},
                            },
                            "selected": False,
                            "title": "Main",
                            "type": "code",
                            "variables": [
                                {
                                    "value_selector": ["1001", "text"],
                                    "value_type": "string",
                                    "variable": "text",
                                }
                            ],
                        },
                        "height": 52,
                        "id": "1002",
                        "position": {"x": 380, "y": 200},
                        "positionAbsolute": {"x": 380, "y": 200},
                        "selected": False,
                        "sourcePosition": "right",
                        "targetPosition": "left",
                        "type": "custom",
                        "width": 242,
                    },
                    {
                        "data": {
                            "desc": "",
                            "outputs": [
                                {
                                    "value_selector": ["1002", "result"],
                                    "value_type": "string",
                                    "variable": "result",
                                }
                            ],
                            "selected": False,
                            "title": "End",
                            "type": "end",
                        },
                        "height": 90,
                        "id": "1003",
                        "position": {"x": 680, "y": 200},
                        "positionAbsolute": {"x": 680, "y": 200},
                        "selected": False,
                        "sourcePosition": "right",
                        "targetPosition": "left",
                        "type": "custom",
                        "width": 242,
                    },
                ],
                "viewport": {"x": 0, "y": 0, "zoom": 1},
            },
        },
    }


def build_blank_chatflow_dsl(workflow_name: str, dsl_version: str = DEFAULT_DSL_VERSION) -> dict:
    """Return a minimal valid Dify Chatflow DSL (`mode: advanced-chat`, Start -> Code -> Answer)."""
    return {
        "app": {
            "description": "",
            "icon": "💬",
            "icon_background": "#FFEAD5",
            "icon_type": "emoji",
            "mode": "advanced-chat",
            "name": workflow_name,
            "use_icon_as_answer_icon": False,
        },
        "dependencies": [],
        "kind": "app",
        "version": dsl_version,
        "workflow": {
            "conversation_variables": [],
            "environment_variables": [],
            "features": {
                "file_upload": {
                    "enabled": False,
                },
                "opening_statement": "",
                "retriever_resource": {"enabled": False},
                "sensitive_word_avoidance": {"enabled": False},
                "speech_to_text": {"enabled": False},
                "suggested_questions": [],
                "suggested_questions_after_answer": {"enabled": False},
                "text_to_speech": {"enabled": False, "language": "", "voice": ""},
            },
            "graph": {
                "edges": [
                    {
                        "data": {
                            "isInIteration": False,
                            "isInLoop": False,
                            "sourceType": "start",
                            "targetType": "code",
                        },
                        "id": "1001-source-1002-target",
                        "source": "1001",
                        "sourceHandle": "source",
                        "target": "1002",
                        "targetHandle": "target",
                        "type": "custom",
                        "zIndex": 0,
                    },
                    {
                        "data": {
                            "isInIteration": False,
                            "isInLoop": False,
                            "sourceType": "code",
                            "targetType": "answer",
                        },
                        "id": "1002-source-1003-target",
                        "source": "1002",
                        "sourceHandle": "source",
                        "target": "1003",
                        "targetHandle": "target",
                        "type": "custom",
                        "zIndex": 0,
                    },
                ],
                "nodes": [
                    {
                        "data": {
                            "desc": "",
                            "selected": False,
                            "title": "Start",
                            "type": "start",
                            "variables": [],
                        },
                        "height": 90,
                        "id": "1001",
                        "position": {"x": 80, "y": 200},
                        "positionAbsolute": {"x": 80, "y": 200},
                        "selected": False,
                        "sourcePosition": "right",
                        "targetPosition": "left",
                        "type": "custom",
                        "width": 242,
                    },
                    {
                        "data": {
                            "code": "@file:nodes/n1_main.py",
                            "code_language": "python3",
                            "desc": "",
                            "outputs": {
                                "result": {"children": None, "type": "string"},
                            },
                            "selected": False,
                            "title": "Main",
                            "type": "code",
                            "variables": [
                                {
                                    "value_selector": ["sys", "query"],
                                    "value_type": "string",
                                    "variable": "query",
                                }
                            ],
                        },
                        "height": 52,
                        "id": "1002",
                        "position": {"x": 380, "y": 200},
                        "positionAbsolute": {"x": 380, "y": 200},
                        "selected": False,
                        "sourcePosition": "right",
                        "targetPosition": "left",
                        "type": "custom",
                        "width": 242,
                    },
                    {
                        "data": {
                            "answer": "{{#1002.result#}}",
                            "desc": "",
                            "selected": False,
                            "title": "Answer",
                            "type": "answer",
                            "variables": [],
                        },
                        "height": 103,
                        "id": "1003",
                        "position": {"x": 680, "y": 200},
                        "positionAbsolute": {"x": 680, "y": 200},
                        "selected": False,
                        "sourcePosition": "right",
                        "targetPosition": "left",
                        "type": "custom",
                        "width": 242,
                    },
                ],
                "viewport": {"x": 0, "y": 0, "zoom": 1},
            },
        },
    }


def create_workflow(
    target_dir: Optional[str] = None,
    *,
    from_file: Optional[str] = None,
    dist_dir: Optional[str] = None,
    include_tools: bool = False,
    dsl_version: str = DEFAULT_DSL_VERSION,
    mode: str = "workflow",
) -> str:
    """Initialize a blank workflow/chatflow directory or import a DSL/.ifpkg file into target_dir."""
    workflow_dir = os.path.abspath(target_dir) if target_dir else get_workflow_dir()

    if from_file:
        return unpack_dsl(
            file_path=from_file,
            workflow_dir=workflow_dir,
            dist_dir=dist_dir,
            include_tools=include_tools,
        )

    app_mode = normalize_app_mode(mode)
    is_chatflow = app_mode == "advanced-chat"

    wf_name = get_workflow_name(workflow_dir)
    resolved_dist = resolve_dist_dir(dist_dir, workflow_dir=workflow_dir)
    nodes_dir = os.path.join(workflow_dir, "nodes")
    tests_dir = os.path.join(workflow_dir, "tests")
    e2e_dir = os.path.join(workflow_dir, "e2e")

    os.makedirs(resolved_dist, exist_ok=True)
    os.makedirs(nodes_dir, exist_ok=True)
    os.makedirs(tests_dir, exist_ok=True)
    os.makedirs(os.path.join(e2e_dir, "input"), exist_ok=True)
    os.makedirs(os.path.join(e2e_dir, "output"), exist_ok=True)

    _write_if_missing(os.path.join(workflow_dir, ".gitignore"), DEFAULT_GITIGNORE)
    _write_if_missing(os.path.join(nodes_dir, "__init__.py"), NODES_INIT_CODE)
    _write_if_missing(os.path.join(tests_dir, "__init__.py"), '"""Workflow unit tests."""\n')
    tc_payload = {"workflow": wf_name, **({"app_mode": "advanced-chat"} if is_chatflow else {}), "cases": []}
    _write_if_missing(
        os.path.join(e2e_dir, "testcases.json"),
        json.dumps(tc_payload, ensure_ascii=False, indent=2) + "\n",
    )
    _write_if_missing(os.path.join(workflow_dir, ".env.example"), DEFAULT_ENV_TEXT)
    _write_if_missing(os.path.join(workflow_dir, ".env"), DEFAULT_ENV_TEXT)

    template_path = os.path.join(workflow_dir, "template.yml")
    legacy_path = os.path.join(workflow_dir, "workflow.t.yml")
    if not os.path.isfile(template_path) and not os.path.isfile(legacy_path):
        dsl = (
            build_blank_chatflow_dsl(wf_name, dsl_version=dsl_version)
            if is_chatflow
            else build_blank_dsl(wf_name, dsl_version=dsl_version)
        )
        with open(template_path, "w", encoding="utf-8") as f:
            yaml.dump(dsl, f, Dumper=BlockDumper, allow_unicode=True, sort_keys=False, width=120)
        _write_if_missing(
            os.path.join(nodes_dir, "n1_main.py"),
            STARTER_CHATFLOW_NODE_CODE if is_chatflow else STARTER_NODE_CODE,
        )
        _write_if_missing(
            os.path.join(tests_dir, "test_n1_main.py"),
            STARTER_CHATFLOW_TEST_CODE if is_chatflow else STARTER_TEST_CODE,
        )

    kind_label = "chatflow (advanced-chat)" if is_chatflow else "workflow"
    print(f"[create] Initialized blank {kind_label} '{wf_name}' -> {workflow_dir}")
    return workflow_dir


init_workflow = create_workflow
