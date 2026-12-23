"""Create a blank workflow directory or scaffold one from a DSL/.ifpkg file."""
import json
import os
from typing import Optional
import yaml

from difycult.core.config import (
    BlockDumper,
    MODEL_CONFIG_APP_MODES,
    ROSTER_AGENT_APP_MODES,
    get_workflow_dir,
    get_workflow_name,
    normalize_app_mode,
    resolve_dist_dir,
)
from difycult.core.template_builder import build_roster_agent_dsl
from difycult.dev.secrets import env_file_warnings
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

STARTER_CHATBOT_PROMPT = """---
model: openai/gpt-4o-mini
config:
  temperature: 0.7
input:
  schema:
    topic: string
  default:
    topic: general topics
dify.mode: chat
dify.provider: openai
dify.app_mode: chat
---
{{role "system"}}
You are a helpful AI assistant specializing in {{topic}}. Answer concisely and accurately.
"""

STARTER_AGENT_PROMPT = """---
model: openai/gpt-4o-mini
config:
  temperature: 0.3
dify.mode: chat
dify.provider: openai
dify.app_mode: agent-chat
---
{{role "system"}}
You are a capable AI agent. Use the configured tools carefully when needed and cite facts accurately.
"""

STARTER_ROSTER_AGENT_PROMPT = """---
model: openai/gpt-4o-mini
config:
  temperature: 0.3
dify.node_type: roster_agent
dify.package_ref: agent_1
dify.mode: chat
dify.provider: langgenius/openai/openai
dify.plugin_id: langgenius/openai
---
{{role "system"}}
You are a capable AI agent. Review available skills and activate the matching skill before following its procedure.
"""

STARTER_AGENT_SKILL_MD = """---
name: sample-skill
display_name: Sample Skill
description: >
  Example starter skill demonstrating Dify Agent Skill conventions. Use when the
  user asks for a structured example or starter checklist.
---

# Sample Skill

## Procedure
1. Acknowledge the user's request and clarify any missing constraints.
2. Produce a concise, structured response grounded only in provided facts.
"""

STARTER_COMPLETION_PROMPT = """---
model: openai/gpt-4o-mini
config:
  temperature: 0.5
input:
  schema:
    text: string
dify.mode: chat
dify.provider: openai
dify.app_mode: completion
---
Respond clearly and concisely to the following input:

{{text}}
"""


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


def _base_model_config(
    *,
    temperature: float,
    agent_enabled: bool,
    agent_strategy: str,
    user_input_form: list[dict],
) -> dict:
    return {
        "agent_mode": {
            "enabled": agent_enabled,
            "max_iteration": 5,
            "strategy": agent_strategy,
            "tools": [],
        },
        "chat_prompt_config": {},
        "completion_prompt_config": {},
        "dataset_configs": {"datasets": {"datasets": []}, "retrieval_model": "multiple"},
        "dataset_query_variable": "",
        "external_data_tools": [],
        "file_upload": {"enabled": False, "number_limits": 3, "allowed_file_types": ["image"]},
        "model": {
            "completion_params": {"temperature": temperature},
            "mode": "chat",
            "name": "gpt-4o-mini",
            "provider": "openai",
        },
        "more_like_this": {"enabled": False},
        "opening_statement": "",
        "pre_prompt": "@file:prompts/pre_prompt.prompt",
        "prompt_type": "simple",
        "retriever_resource": {"enabled": False},
        "sensitive_word_avoidance": {"configs": [], "enabled": False, "type": ""},
        "speech_to_text": {"enabled": False},
        "suggested_questions": [],
        "suggested_questions_after_answer": {"enabled": False},
        "text_to_speech": {"enabled": False, "language": "", "voice": ""},
        "user_input_form": user_input_form,
    }


def build_blank_chatbot_dsl(workflow_name: str, dsl_version: str = DEFAULT_DSL_VERSION) -> dict:
    """Return a minimal valid Dify Chatbot DSL (`mode: chat`)."""
    return {
        "app": {
            "description": "",
            "icon": "🤖",
            "icon_background": "#FFEAD5",
            "icon_type": "emoji",
            "mode": "chat",
            "name": workflow_name,
            "use_icon_as_answer_icon": False,
        },
        "dependencies": [],
        "kind": "app",
        "model_config": _base_model_config(
            temperature=0.7,
            agent_enabled=False,
            agent_strategy="react",
            user_input_form=[
                {
                    "text-input": {
                        "default": "general topics",
                        "label": "topic",
                        "max_length": 128,
                        "required": False,
                        "variable": "topic",
                    }
                }
            ],
        ),
        "version": dsl_version,
    }


def build_blank_agent_dsl(workflow_name: str, dsl_version: str = DEFAULT_DSL_VERSION) -> dict:
    """Return a minimal valid Dify Agent DSL (`mode: agent-chat`)."""
    return {
        "app": {
            "description": "",
            "icon": "🕵️",
            "icon_background": "#FFEAD5",
            "icon_type": "emoji",
            "mode": "agent-chat",
            "name": workflow_name,
            "use_icon_as_answer_icon": False,
        },
        "dependencies": [],
        "kind": "app",
        "model_config": _base_model_config(
            temperature=0.3,
            agent_enabled=True,
            agent_strategy="function_call",
            user_input_form=[],
        ),
        "version": dsl_version,
    }


def build_blank_completion_dsl(workflow_name: str, dsl_version: str = DEFAULT_DSL_VERSION) -> dict:
    """Return a minimal valid Dify Completion DSL (`mode: completion`)."""
    return {
        "app": {
            "description": "",
            "icon": "✍️",
            "icon_background": "#FFEAD5",
            "icon_type": "emoji",
            "mode": "completion",
            "name": workflow_name,
            "use_icon_as_answer_icon": False,
        },
        "dependencies": [],
        "kind": "app",
        "model_config": _base_model_config(
            temperature=0.5,
            agent_enabled=False,
            agent_strategy="react",
            user_input_form=[
                {
                    "text-input": {
                        "default": "",
                        "label": "text",
                        "max_length": 1000,
                        "required": True,
                        "variable": "text",
                    }
                }
            ],
        ),
        "version": dsl_version,
    }


def build_blank_roster_agent_dsl(workflow_name: str, dsl_version: str = "0.7.0") -> dict:
    """Return a minimal valid Dify Roster Agent DSL (`mode: agent`) with a starter skill."""
    return build_roster_agent_dsl(
        workflow_name,
        package_ref="agent_1",
        prompt_file="agent",
        skills=[
            {
                "name": "sample-skill",
                "description": (
                    "Example starter skill demonstrating Dify Agent Skill conventions. "
                    "Use when the user asks for a structured example or starter checklist."
                ),
                "file_kind": "tool_file",
                "file_id": "@dir:skills/sample-skill",
                "is_missing": False,
                "mime_type": "application/zip",
            }
        ],
        dsl_version=dsl_version,
    )


def create_workflow(
    target_dir: Optional[str] = None,
    *,
    from_file: Optional[str] = None,
    dist_dir: Optional[str] = None,
    include_tools: bool = False,
    dsl_version: str = DEFAULT_DSL_VERSION,
    mode: str = "workflow",
) -> str:
    """Initialize a blank Dify app directory or import a DSL/.ifpkg file into target_dir."""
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
    is_model_config = app_mode in MODEL_CONFIG_APP_MODES
    is_roster_agent = app_mode in ROSTER_AGENT_APP_MODES

    wf_name = get_workflow_name(workflow_dir)
    resolved_dist = resolve_dist_dir(dist_dir, workflow_dir=workflow_dir)
    e2e_dir = os.path.join(workflow_dir, "e2e")

    os.makedirs(resolved_dist, exist_ok=True)
    os.makedirs(os.path.join(e2e_dir, "input"), exist_ok=True)
    os.makedirs(os.path.join(e2e_dir, "output"), exist_ok=True)

    _write_if_missing(os.path.join(workflow_dir, ".gitignore"), DEFAULT_GITIGNORE)
    tc_payload = {
        "workflow": wf_name,
        **({"app_mode": app_mode} if app_mode != "workflow" else {}),
        "cases": [],
    }
    _write_if_missing(
        os.path.join(e2e_dir, "testcases.json"),
        json.dumps(tc_payload, ensure_ascii=False, indent=2) + "\n",
    )
    _write_if_missing(os.path.join(workflow_dir, ".env.example"), DEFAULT_ENV_TEXT)
    _write_if_missing(os.path.join(workflow_dir, ".env"), DEFAULT_ENV_TEXT)

    template_path = os.path.join(workflow_dir, "template.yml")
    legacy_path = os.path.join(workflow_dir, "workflow.t.yml")

    if is_roster_agent:
        prompts_dir = os.path.join(workflow_dir, "prompts")
        starter_skill_dir = os.path.join(workflow_dir, "skills", "sample-skill")
        os.makedirs(prompts_dir, exist_ok=True)
        os.makedirs(starter_skill_dir, exist_ok=True)
        if not os.path.isfile(template_path) and not os.path.isfile(legacy_path):
            effective_ver = "0.7.0" if dsl_version == DEFAULT_DSL_VERSION else dsl_version
            dsl = build_blank_roster_agent_dsl(wf_name, dsl_version=effective_ver)
            with open(template_path, "w", encoding="utf-8") as f:
                yaml.dump(dsl, f, Dumper=BlockDumper, allow_unicode=True, sort_keys=False, width=120)
            _write_if_missing(os.path.join(prompts_dir, "agent.prompt"), STARTER_ROSTER_AGENT_PROMPT)
            _write_if_missing(os.path.join(starter_skill_dir, "SKILL.md"), STARTER_AGENT_SKILL_MD)
        kind_label = "roster agent (agent)"
    elif is_model_config:
        prompts_dir = os.path.join(workflow_dir, "prompts")
        os.makedirs(prompts_dir, exist_ok=True)
        if not os.path.isfile(template_path) and not os.path.isfile(legacy_path):
            if app_mode == "chat":
                dsl = build_blank_chatbot_dsl(wf_name, dsl_version=dsl_version)
                starter_prompt = STARTER_CHATBOT_PROMPT
            elif app_mode == "agent-chat":
                dsl = build_blank_agent_dsl(wf_name, dsl_version=dsl_version)
                starter_prompt = STARTER_AGENT_PROMPT
            else:
                dsl = build_blank_completion_dsl(wf_name, dsl_version=dsl_version)
                starter_prompt = STARTER_COMPLETION_PROMPT
            with open(template_path, "w", encoding="utf-8") as f:
                yaml.dump(dsl, f, Dumper=BlockDumper, allow_unicode=True, sort_keys=False, width=120)
            _write_if_missing(os.path.join(prompts_dir, "pre_prompt.prompt"), starter_prompt)
        mode_labels = {
            "chat": "chatbot (chat)",
            "agent-chat": "agent (agent-chat)",
            "completion": "completion (completion)",
        }
        kind_label = mode_labels[app_mode]
    else:
        nodes_dir = os.path.join(workflow_dir, "nodes")
        tests_dir = os.path.join(workflow_dir, "tests")
        os.makedirs(nodes_dir, exist_ok=True)
        os.makedirs(tests_dir, exist_ok=True)
        _write_if_missing(os.path.join(nodes_dir, "__init__.py"), NODES_INIT_CODE)
        _write_if_missing(os.path.join(tests_dir, "__init__.py"), '"""Workflow unit tests."""\n')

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

    for warning in env_file_warnings(workflow_dir):
        print(f"[create] Warning: {warning}")
    print(f"[create] Initialized blank {kind_label} '{wf_name}' -> {workflow_dir}")
    return workflow_dir


init_workflow = create_workflow
