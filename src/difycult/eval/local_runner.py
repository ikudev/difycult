"""Run workflow and chatflow E2E cases in-process on graphon, with mocked LLM replies.

Backs `difycult e2e run --local`. graphon is an optional dependency (`difycult[graphon]`), so this
module must only be imported when a local run is requested.
"""
import copy
import json
import logging
import os
import subprocess
import sys
import tempfile
import time
import uuid
from typing import Any, Dict, List, Optional

from difycult.dev.build import build_dsl

try:
    from graphon.dsl import DslError, SandboxCodeExecutionError, SandboxCodeExecutor, SlimDslNodeFactory, inspect
    from graphon.dsl.entities import DslCredentials
    from graphon.engine import Engine
    from graphon.engine.layer import ExecutionLimitsLayer
    from graphon.engine_events.graph import (
        GraphRunAbortedEvent,
        GraphRunFailedEvent,
        GraphRunPartialSucceededEvent,
        GraphRunSucceededEvent,
    )
    from graphon.engine_events.node import (
        NodeRunExceptionEvent,
        NodeRunFailedEvent,
        NodeRunStartedEvent,
        NodeRunSucceededEvent,
    )
    from graphon.graph.graph import Graph
    from graphon.model_runtime.entities.common_entities import I18nObject
    from graphon.model_runtime.entities.llm_entities import (
        LLMResult,
        LLMResultChunk,
        LLMResultChunkDelta,
        LLMResultChunkWithStructuredOutput,
        LLMResultWithStructuredOutput,
        LLMUsage,
    )
    from graphon.model_runtime.entities.message_entities import AssistantPromptMessage
    from graphon.model_runtime.entities.model_entities import AIModelEntity, FetchFrom, ModelPropertyKey, ModelType
    from graphon.nodes.code.code_node import CodeNode
    from graphon.nodes.code.entities import CodeNodeData
    from graphon.nodes.code.limits import CodeNodeLimits
    from graphon.nodes.llm import LLMNode, LLMNodeData
    from graphon.nodes.template_transform.entities import TemplateTransformNodeData
    from graphon.nodes.template_transform.template_transform_node import TemplateTransformNode
    from graphon.runtime import InitParams, RuntimeState, VariablePool
    from graphon.template_rendering import Jinja2TemplateRenderer, TemplateRenderError
    from graphon.variables.factory import build_segment_with_type
    from graphon.variables.types import SegmentType
    from graphon.workflow_type_encoder import WorkflowRuntimeTypeConverter
    from jinja2 import TemplateError
    from jinja2.sandbox import SandboxedEnvironment
except ImportError as exc:
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    raise RuntimeError(
        "`difycult e2e run --local` needs the optional graphon engine, which supports Python 3.12 and 3.13 "
        f"(this is Python {version}). Install it with: "
        f'uv tool install --python 3.13 "difycult[graphon]" ({exc})'
    ) from exc

MODEL_NODE_TYPES = ("llm", "question-classifier", "parameter-extractor")
# Tool nodes are in graphon's default factory, but need Dify's plugin daemon binary and credentials.
SUPPORTED_NODE_TYPES = frozenset(str(t) for t in SlimDslNodeFactory.NODE_BUILDERS) - {"tool"}
CODE_TIMEOUT_SECONDS = 60
MAX_STEPS = 500  # Dify's default WORKFLOW_MAX_EXECUTION_STEPS


class MockReplyError(ValueError):
    """A mocked model node ran without a usable reply."""


# --------------------------------------------------------------------------- code and templates

class _LocalSandbox:
    """Runs the program graphon would send to dify-sandbox in a local subprocess instead."""

    def __init__(self, timeout: float):
        self.timeout = timeout

    def run(self, program) -> str:
        if program.language == "python3":
            cmd = [sys.executable, "-I", "-X", "utf8", "-"]
        else:
            cmd = ["node", "-"]
        try:
            res = subprocess.run(
                cmd,
                input=f"{program.preload}\n{program.code}",
                capture_output=True,
                encoding="utf-8",
                timeout=self.timeout,
            )
        except FileNotFoundError as exc:
            raise SandboxCodeExecutionError(f"'{cmd[0]}' is required to run {program.language} Code nodes") from exc
        except subprocess.TimeoutExpired as exc:
            raise SandboxCodeExecutionError(f"Code node timed out after {self.timeout:g}s") from exc
        if res.returncode != 0:
            raise SandboxCodeExecutionError(res.stderr.strip()[-2000:] or f"exit code {res.returncode}")
        return res.stdout


class _LocalCodeExecutor(SandboxCodeExecutor):
    def __init__(self, timeout: float):
        super().__init__()
        self._client = _LocalSandbox(timeout)


class _TemplateRenderer(Jinja2TemplateRenderer):
    """Renders like Dify: undefined variables become empty text (graphon's default raises)."""

    def render_template(self, template: str, variables) -> str:
        try:
            return SandboxedEnvironment().from_string(template).render(**variables)
        except TemplateError as exc:
            raise TemplateRenderError(str(exc)) from exc


# --------------------------------------------------------------------------- mocked models

def _mock_reply(node_id: str, data: Dict[str, Any], mocks: Dict[str, Any]) -> Any:
    """Return the configured reply, rejecting replies that the real node would silently misread."""
    title = str(data.get("title") or node_id)
    if title not in mocks and node_id not in mocks:
        raise MockReplyError(f"no mock reply for {data['type']} node '{title}'; add it under \"mocks\"")
    reply = mocks[title] if title in mocks else mocks[node_id]
    if data["type"] == "question-classifier":
        # The real node falls back to its first class when a reply is not a known class.
        for cls in data.get("classes") or []:
            if reply in (cls.get("id"), cls.get("name")):
                return {"category_id": cls["id"], "category_name": cls["name"]}
        names = [c.get("name") for c in data.get("classes") or []]
        raise MockReplyError(f"mock reply {reply!r} for '{title}' is not one of its classes {names}")
    needs_object = data["type"] == "parameter-extractor" or data.get("structured_output_enabled")
    if needs_object and not isinstance(reply, dict):
        raise MockReplyError(f"mock reply for '{title}' must be a JSON object, got {reply!r}")
    return reply


class _PromptSerializer:
    def serialize(self, *, model_mode, prompt_messages):
        return list(prompt_messages)


class _MockModel:
    """Implements graphon's LLM protocol by returning one configured reply."""

    provider = "mock"
    stop = None

    def __init__(self, node_id: str, data: Dict[str, Any], mocks: Dict[str, Any], errors: List[str]):
        self.model_name = str((data.get("model") or {}).get("name") or "mock")
        self.parameters: Dict[str, Any] = {}
        self._node_id = node_id
        self._data = data
        self._mocks = mocks
        self._errors = errors

    def _reply(self) -> tuple[Any, AssistantPromptMessage]:
        try:
            reply = _mock_reply(self._node_id, self._data, self._mocks)
        except MockReplyError as exc:
            # Kept apart from the node error, which an error_strategy on the node could swallow.
            if str(exc) not in self._errors:
                self._errors.append(str(exc))
            raise
        text = reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)
        return reply, AssistantPromptMessage(content=text)

    def get_model_schema(self) -> AIModelEntity:
        return AIModelEntity(
            model=self.model_name,
            label=I18nObject(en_US=self.model_name),
            model_type=ModelType.LLM,
            fetch_from=FetchFrom.PREDEFINED_MODEL,
            model_properties={ModelPropertyKey.MODE: "chat", ModelPropertyKey.CONTEXT_SIZE: 1_000_000},
        )

    def get_llm_num_tokens(self, prompt_messages) -> int:
        return 0

    def invoke_llm(self, *, prompt_messages, stream: bool, **_):
        _reply, message = self._reply()
        if not stream:
            return LLMResult(
                model=self.model_name,
                prompt_messages=list(prompt_messages),
                message=message,
                usage=LLMUsage.empty_usage(),
            )
        return iter([LLMResultChunk(model=self.model_name, delta=self._delta(message))])

    def invoke_llm_with_structured_output(self, *, prompt_messages, stream: bool, **_):
        reply, message = self._reply()
        if not stream:
            return LLMResultWithStructuredOutput(
                model=self.model_name,
                prompt_messages=list(prompt_messages),
                message=message,
                usage=LLMUsage.empty_usage(),
                structured_output=reply,
            )
        return iter(
            [
                LLMResultChunkWithStructuredOutput(
                    model=self.model_name, delta=self._delta(message), structured_output=reply
                )
            ]
        )

    @staticmethod
    def _delta(message: AssistantPromptMessage) -> LLMResultChunkDelta:
        return LLMResultChunkDelta(index=0, message=message, usage=LLMUsage.empty_usage(), finish_reason="stop")

    def is_structured_output_parse_error(self, error: Exception) -> bool:
        return False


def _node_factory(mocks: Dict[str, Any], errors: List[str], code_timeout: float):
    """Build a node factory class: graphon creates copies of the factory per container frame."""

    class LocalNodeFactory(SlimDslNodeFactory):
        def _resolve_slim_llm_settings(self, *, node_id, data, node_type_label):
            return dict(data), "mock", "mock", {}

        def _create_slim_llm_runtime(self, *, node_id, data, node_type_label):
            return dict(data), _MockModel(node_id, dict(data), mocks, errors)

        def _local_code_node(self, request):
            limits = self.credentials.code
            return CodeNode(
                node_id=request.node_id,
                data=CodeNodeData.model_validate(request.data_payload),
                init_params=self.init_params,
                runtime_state=self.runtime_state,
                code_executor=_LocalCodeExecutor(code_timeout),
                code_limits=CodeNodeLimits(
                    max_string_length=limits.max_string_length,
                    max_number=limits.max_number,
                    min_number=limits.min_number,
                    max_precision=limits.max_precision,
                    max_depth=limits.max_depth,
                    max_number_array_length=limits.max_number_array_length,
                    max_string_array_length=limits.max_string_array_length,
                    max_object_array_length=limits.max_object_array_length,
                ),
            )

        def _local_template_node(self, request):
            return TemplateTransformNode(
                node_id=request.node_id,
                data=TemplateTransformNodeData.model_validate(request.data_payload),
                init_params=self.init_params,
                runtime_state=self.runtime_state,
                jinja2_template_renderer=_TemplateRenderer(),
            )

        def _local_llm_node(self, request):
            # The stock builder passes no Jinja2 renderer, so Jinja2 prompts would fail.
            return LLMNode(
                node_id=request.node_id,
                data=LLMNodeData.model_validate(request.data_payload),
                init_params=self.init_params,
                runtime_state=self.runtime_state,
                model_instance=_MockModel(request.node_id, request.data_payload, mocks, errors),
                llm_file_saver=None,  # mocked replies never contain files
                prompt_message_serializer=_PromptSerializer(),
                default_query_selector=("sys", "query"),
                jinja2_template_renderer=_TemplateRenderer(),
            )

        NODE_BUILDERS = {
            **SlimDslNodeFactory.NODE_BUILDERS,
            "code": _local_code_node,
            "template-transform": _local_template_node,
            "llm": _local_llm_node,
        }

    return LocalNodeFactory


# --------------------------------------------------------------------------- inputs

def _prepare_start_value(var: Dict[str, Any], value: Any) -> Any:
    """Apply the Start form checks that Dify's API makes before it starts a run."""
    name = var["variable"]
    kind = str(var.get("type") or "text-input")
    if value is None:
        if var.get("required"):
            raise ValueError(f"{name} is required in input form")
        value = var.get("default")
        if value is None:
            return None
    if kind in ("text-input", "paragraph", "select") and not isinstance(value, str):
        raise ValueError(f"(type '{kind}') {name} in input form must be a string")
    if kind == "select" and value not in (var.get("options") or []):
        raise ValueError(f"{name} in input form must be one of the following: {var.get('options') or []}")
    if kind in ("text-input", "paragraph") and var.get("max_length") and len(value) > var["max_length"]:
        raise ValueError(f"{name} in input form must be less than {var['max_length']} characters")
    if kind == "number" and isinstance(value, str):
        if not value.strip():
            return None
        try:
            return float(value) if "." in value else int(value)
        except ValueError:
            raise ValueError(f"{name} in input form must be a valid number") from None
    if kind == "checkbox":
        text = str(value).strip().lower()
        if text in ("true", "1", "1.0", "yes", "on"):
            return True
        if text in ("false", "0", "0.0", "no", "off"):
            return False
    if kind == "json_object" and value and not isinstance(value, dict):
        raise ValueError(f"{name} in input form must be a dict")
    return value


def _typed(var: Dict[str, Any]) -> Any:
    """Keep the declared type, which an empty array or a whole number would otherwise lose."""
    value = var.get("value")
    try:
        segment_type = SegmentType(str(var.get("value_type")))
        return build_segment_with_type(segment_type, value)
    except (ValueError, TypeError):
        return value


def _plain(value: Any) -> Any:
    return WorkflowRuntimeTypeConverter().value_to_json_encodable_recursive(value)


# --------------------------------------------------------------------------- backend

class LocalBackend:
    """Drop-in replacement for the Dify API calls made by ``run_e2e``."""

    label = "local (graphon, mocked LLM replies)"

    def __init__(self, workflow_dir: str):
        with tempfile.TemporaryDirectory(prefix="difycult-local-") as tmp:
            # Built outside dist/, so a local run never replaces the DSL meant for deployment.
            target = build_dsl(
                out_path=os.path.join(tmp, "workflow.yml"), workflow_dir=workflow_dir, output_format="yaml"
            )
            with open(target, encoding="utf-8") as f:
                dsl_text = f.read()

        self._conversations: Dict[str, Dict[str, Any]] = {}
        try:
            plan = inspect(dsl_text)
        except DslError as exc:
            raise ValueError(f"graphon cannot load this workflow: {exc}") from exc
        if plan.document.graph_config is None:
            raise ValueError(f"--local supports only Workflow and Chatflow apps. {plan.load_reason or ''}".strip())

        self._graph: Dict[str, Any] = dict(plan.document.graph_config)
        self._variables = plan.document.runtime_variables
        nodes = self._graph["nodes"]
        unsupported = [
            f"'{n['data'].get('title') or n['id']}' ({n['data']['type']})"
            for n in nodes
            if n["data"]["type"] not in SUPPORTED_NODE_TYPES
        ]
        if unsupported:
            raise ValueError(
                f"--local cannot run these nodes: {', '.join(unsupported)}. "
                "Run the cases against Dify instead (without --local)."
            )
        if not plan.loadable:
            raise ValueError(f"--local cannot run this workflow: {plan.load_reason}")

        starts = [n for n in nodes if n["data"]["type"] == "start"]
        if len(starts) != 1:
            raise ValueError(f"--local needs exactly one Start node, found {len(starts)}")
        self._start = starts[0]
        self._mockable = {
            key for n in nodes if n["data"]["type"] in MODEL_NODE_TYPES for key in (n["data"].get("title"), n["id"])
        }
        self.http_nodes = [
            str(n["data"].get("title") or n["id"]) for n in nodes if n["data"]["type"] == "http-request"
        ]

    def skip_reason(self, case: Dict[str, Any]) -> Optional[str]:
        """Return why a case cannot run locally, or None."""
        for part in [case, *(t for t in case.get("turns") or [] if isinstance(t, dict))]:
            values = list((part.get("inputs") or {}).values())
            flat = [item for v in values for item in (v if isinstance(v, list) else [v])]
            if part.get("files") or any(isinstance(v, dict) and "transfer_method" in v for v in flat):
                return "file inputs are not supported with --local"
        return None

    def run_workflow(self, inputs: Dict[str, Any], mocks: Dict[str, Any], user: str, timeout: int):
        """Return the same tuple as ``e2e_runner.run_workflow``."""
        run_id, finished, nodes, _ = self._run(inputs, mocks, timeout, {"user_id": user})
        return run_id, finished, nodes

    def run_chat_turn(
        self,
        query: str,
        inputs: Dict[str, Any],
        mocks: Dict[str, Any],
        user: str,
        timeout: int,
        conversation_id: str = "",
    ):
        """Return the same tuple as ``e2e_runner.run_chat_turn``, keeping conversation variables."""
        conv_id = conversation_id or str(uuid.uuid4())
        state = self._conversations.setdefault(conv_id, {"turns": 0, "variables": {}})
        state["turns"] += 1
        system = {
            "user_id": user,
            "query": query,
            "conversation_id": conv_id,
            "dialogue_count": state["turns"],
        }
        run_id, finished, nodes, pool = self._run(inputs, mocks, timeout, system, state["variables"])
        for var in self._variables.conversation_variables:
            segment = pool.get(("conversation", var.name))
            if segment is not None:
                state["variables"][var.name] = segment
        answer = str(finished["outputs"].get("answer") or "")
        finished["outputs"]["answer"] = answer
        finished["answer"] = answer
        return conv_id, str(uuid.uuid4()), run_id, finished, nodes

    def _run(
        self,
        inputs: Dict[str, Any],
        mocks: Dict[str, Any],
        timeout: int,
        system: Dict[str, Any],
        conversation: Optional[Dict[str, Any]] = None,
    ):
        unknown = sorted(set(mocks) - self._mockable)
        if unknown:
            raise ValueError(f"mocks: no LLM, question classifier or parameter extractor node named {unknown}")

        run_id = str(uuid.uuid4())
        start_id = self._start["id"]
        pool = VariablePool()
        for name, value in {"files": [], "workflow_run_id": run_id, "timestamp": int(time.time()), **system}.items():
            pool.add(("sys", name), value)
        for var in self._variables.environment_variables:
            pool.add(("env", var.name), _typed({**var.source, "value": var.value}))
        for var in self._variables.conversation_variables:
            stored = (conversation or {}).get(var.name)
            pool.add(
                ("conversation", var.name),
                stored if stored is not None else _typed({**var.source, "value": var.value}),
            )
        for var in self._start["data"].get("variables") or []:
            pool.add((start_id, var["variable"]), _prepare_start_value(var, inputs.get(var["variable"])))

        graph_config = copy.deepcopy(self._graph)
        init_params = InitParams(workflow_id="local", graph_config=graph_config, run_context={}, call_depth=0)
        started = time.time()
        state = RuntimeState(variable_pool=pool, start_at=started, workflow_id="local")
        mock_errors: List[str] = []
        factory = _node_factory(mocks, mock_errors, min(CODE_TIMEOUT_SECONDS, timeout))(
            graph_config=graph_config,
            init_params=init_params,
            runtime_state=state,
            credentials=DslCredentials(),
            dependencies=[],
        )
        engine = Engine(
            graph=Graph.init(graph_config=graph_config, node_factory=factory, root_node_id=start_id),
            runtime_state=state,
        )
        engine.add_layer(ExecutionLimitsLayer(max_steps=MAX_STEPS, max_time=timeout))

        finished, nodes = self._collect(engine)
        finished["elapsed_time"] = round(time.time() - started, 4)
        finished["mock_errors"] = mock_errors
        return run_id, finished, nodes, pool

    @staticmethod
    def _collect(engine) -> tuple[Dict[str, Any], List[Dict[str, Any]]]:
        finished: Dict[str, Any] = {}
        nodes: List[Dict[str, Any]] = []
        titles: Dict[str, str] = {}
        graph_status = {
            GraphRunSucceededEvent: "succeeded",
            GraphRunPartialSucceededEvent: "partial-succeeded",
            GraphRunFailedEvent: "failed",
            GraphRunAbortedEvent: "stopped",
        }
        node_status = {
            NodeRunSucceededEvent: "succeeded",
            NodeRunExceptionEvent: "exception",
            NodeRunFailedEvent: "failed",
        }
        logger = logging.getLogger("graphon")
        previous_level = logger.level
        logger.setLevel(logging.CRITICAL)  # node failures are reported per case, without tracebacks
        try:
            for event in engine.run():
                if isinstance(event, NodeRunStartedEvent):
                    titles[event.node_id] = event.node_title
                elif type(event) in node_status:
                    result = event.node_run_result
                    ended = event.finished_at
                    nodes.append(
                        {
                            "title": titles.get(event.node_id),
                            "node_id": event.node_id,
                            "node_type": str(event.node_type),
                            "status": node_status[type(event)],
                            "elapsed_time": (ended - event.start_at).total_seconds() if ended else None,
                            "error": getattr(event, "error", None),
                            "inputs": _plain(dict(result.inputs or {})),
                            "outputs": _plain(dict(result.outputs or {})),
                        }
                    )
                elif type(event) in graph_status:
                    finished = {
                        "status": graph_status[type(event)],
                        "error": getattr(event, "error", None) or getattr(event, "reason", None),
                        "outputs": _plain(dict(getattr(event, "outputs", None) or {})),
                    }
        except Exception:
            # Engine.run() re-raises after it reports a failed run.
            if not finished:
                raise
        finally:
            logger.setLevel(previous_level)
        if not finished:
            raise RuntimeError("graphon ended the run without a final status")
        return finished, nodes
