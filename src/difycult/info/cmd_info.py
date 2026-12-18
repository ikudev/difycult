"""`difycult info` command — report CLI version, workflow metadata, env readiness, and skills."""
from __future__ import annotations

import json
import os
import platform
from pathlib import Path
from typing import Annotated, Any, Optional

import typer
import yaml

import difycult as _pkg
from difycult import __version__
from difycult._cli_helpers import DistDirOpt, WorkflowDirOpt, resolve_dirs, run_guarded
from difycult._skills_check import discover_installed_skills, find_parent_workspace_skills
from difycult.core.config import (
    CHAT_API_MODES,
    extract_user_input_form_vars,
    get_workflow_dir,
    get_workflow_name,
    is_model_config_dsl,
    is_roster_agent_dsl,
    resolve_dist_dir,
)
from difycult.llm.prompts import inspect_llm_nodes
from difycult.test.runner import inspect_code_nodes

_ENV_STATUS_KEYS = (
    "DIFY_BASE_URL",
    "DIFY_WORKFLOW_API_KEY",
    "DIFY_CHATFLOW_API_KEY",
    "DIFY_CHAT_API_KEY",
    "DIFY_AGENT_API_KEY",
    "DIFY_COMPLETION_API_KEY",
    "DIFY_APP_API_KEY",
    "DIFY_CONSOLE_API_URL",
    "DIFY_CONSOLE_TOKEN",
    "DIFY_CONSOLE_CSRF_TOKEN",
    "DIFY_APP_ID",
)


def _read_dotenv_keys(env_path: Path) -> dict[str, str]:
    """Read key=value pairs from a .env file without mutating os.environ or exposing values."""
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    try:
        with env_path.open(encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                values[k.strip()] = v.strip().strip("'").strip('"')
    except OSError:
        pass
    return values


def _compute_env_readiness(wf_dir: Path) -> dict[str, Any]:
    """Compute boolean readiness flags for Dify API keys (never returning secret values)."""
    cwd_env = _read_dotenv_keys(Path.cwd().resolve() / ".env")
    wf_env = _read_dotenv_keys(wf_dir.resolve() / ".env")
    merged: dict[str, str] = {}
    merged.update(cwd_env)
    merged.update(wf_env)
    for key in _ENV_STATUS_KEYS:
        if os.environ.get(key, "").strip():
            merged[key] = os.environ[key]

    keys_present = {key: bool(merged.get(key, "").strip()) for key in _ENV_STATUS_KEYS}
    has_app_api_key = any(
        keys_present[k]
        for k in (
            "DIFY_WORKFLOW_API_KEY",
            "DIFY_CHATFLOW_API_KEY",
            "DIFY_CHAT_API_KEY",
            "DIFY_AGENT_API_KEY",
            "DIFY_COMPLETION_API_KEY",
            "DIFY_APP_API_KEY",
        )
    )
    return {
        "env_file_exists": (wf_dir / ".env").is_file(),
        "workflow_api_ready": keys_present["DIFY_BASE_URL"] and has_app_api_key,
        "console_api_ready": (
            keys_present["DIFY_CONSOLE_API_URL"]
            and keys_present["DIFY_CONSOLE_TOKEN"]
            and keys_present["DIFY_APP_ID"]
        ),
        "keys": keys_present,
    }


def _find_template_path(wf_dir: Path) -> Optional[Path]:
    for name in ("template.yml", "workflow.t.yml"):
        candidate = wf_dir / name
        if candidate.is_file():
            return candidate
    return None


def collect_info(
    workflow_dir: Optional[str] = None,
    dist_dir: Optional[str] = None,
    *,
    home: Optional[Path] = None,
) -> dict[str, Any]:
    """Collect CLI, workflow project, env readiness, and installed skills metadata."""
    resolved_wf = Path(get_workflow_dir(workflow_dir)).resolve()
    resolved_dist = Path(resolve_dist_dir(dist_dir, workflow_dir=str(resolved_wf))).resolve()
    wf_name = get_workflow_name(str(resolved_wf))

    installed_skills = discover_installed_skills(cwd=resolved_wf, home=home)
    parent_skills_dir = (
        None
        if installed_skills
        else find_parent_workspace_skills(resolved_wf, home=home)
    )

    payload: dict[str, Any] = {
        "cli_version": __version__,
        "cli_install_path": str(Path(_pkg.__file__).resolve().parent),
        "os": platform.platform(),
        "python_version": platform.python_version(),
        "workflow_dir": str(resolved_wf),
        "dist_dir": str(resolved_dist),
        "workflow_name": wf_name,
        "has_project": False,
        "installed_skills": installed_skills,
        "parent_workspace_skills": str(parent_skills_dir) if parent_skills_dir else None,
    }

    template_path = _find_template_path(resolved_wf)
    if template_path is None:
        return payload

    payload["has_project"] = True
    payload["template_path"] = str(template_path)
    payload["authoring_mode"] = "generated" if (resolved_wf / "make_template.py").is_file() else "studio"
    payload["has_spec"] = (resolved_wf / ".difycult-spec.md").is_file()
    payload["has_custom_e2e_runner"] = (resolved_wf / "e2e" / "run_e2e.py").is_file()
    payload["env_readiness"] = _compute_env_readiness(resolved_wf)

    testcases_path = resolved_wf / "e2e" / "testcases.json"
    if testcases_path.is_file():
        try:
            tc_doc = json.loads(testcases_path.read_text(encoding="utf-8"))
            cases = tc_doc.get("cases") if isinstance(tc_doc, dict) else None
            payload["has_testcases"] = True
            payload["testcase_count"] = len(cases) if isinstance(cases, list) else 0
        except Exception:
            payload["has_testcases"] = True
            payload["testcase_count"] = None
    else:
        payload["has_testcases"] = False
        payload["testcase_count"] = 0

    try:
        doc = yaml.safe_load(template_path.read_text(encoding="utf-8")) or {}
    except Exception:
        doc = {}

    if isinstance(doc, dict):
        app_block = doc.get("app") if isinstance(doc.get("app"), dict) else {}
        app_mode = app_block.get("mode")
        app_mode_norm = str(app_mode or "").strip().lower()

        if is_roster_agent_dsl(doc):
            agent_meta = doc.get("agent") if isinstance(doc.get("agent"), dict) else {}
            pkg_ref = str(agent_meta.get("package_ref") or "agent_1")
            pkg = (doc.get("agent_packages") or {}).get(pkg_ref)
            pkg = pkg if isinstance(pkg, dict) else {}
            soul = pkg.get("soul") if isinstance(pkg.get("soul"), dict) else {}
            model_cfg = soul.get("model") if isinstance(soul.get("model"), dict) else {}
            model_name = ":".join(
                p for p in (str(model_cfg.get("model_provider") or "").strip(), str(model_cfg.get("model") or "").strip()) if p
            )
            tools_cfg = soul.get("tools") if isinstance(soul.get("tools"), dict) else {}
            dify_tools = tools_cfg.get("dify_tools") if isinstance(tools_cfg.get("dify_tools"), list) else []
            enabled_tools = [t for t in dify_tools if isinstance(t, dict) and t.get("enabled", True)]
            start_inputs = [
                str(v["name"])
                for v in (soul.get("app_variables") or [])
                if isinstance(v, dict) and v.get("name")
            ]
            payload.update(
                {
                    "app_name": app_block.get("name"),
                    "app_mode": app_mode,
                    "is_chatflow": False,
                    "is_model_config": False,
                    "is_roster_agent": True,
                    "is_chat_api": app_mode_norm in CHAT_API_MODES,
                    "model_name": model_name or None,
                    "agent_tool_count": len(enabled_tools),
                    "dsl_version": doc.get("version"),
                    "node_count": 0,
                    "code_node_count": 0,
                    "answer_node_count": 0,
                    "start_inputs": start_inputs,
                    "end_outputs": [],
                    "environment_variables": [],
                    "conversation_variables": [],
                }
            )
        elif is_model_config_dsl(doc):
            mc = doc.get("model_config") if isinstance(doc.get("model_config"), dict) else {}
            form_vars = extract_user_input_form_vars(mc)
            start_inputs = [str(v["variable"]) for v in form_vars if v.get("variable")]
            model_cfg = mc.get("model") if isinstance(mc.get("model"), dict) else {}
            model_name = ":".join(
                p for p in (str(model_cfg.get("provider") or "").strip(), str(model_cfg.get("name") or "").strip()) if p
            )
            agent_cfg = mc.get("agent_mode") if isinstance(mc.get("agent_mode"), dict) else {}
            agent_tools = agent_cfg.get("tools") if isinstance(agent_cfg.get("tools"), list) else []
            enabled_tools = [t for t in agent_tools if isinstance(t, dict) and t.get("enabled", True)]

            payload.update(
                {
                    "app_name": app_block.get("name"),
                    "app_mode": app_mode,
                    "is_chatflow": False,
                    "is_model_config": True,
                    "is_chat_api": app_mode_norm in CHAT_API_MODES,
                    "model_name": model_name or None,
                    "agent_strategy": agent_cfg.get("strategy") if app_mode_norm == "agent-chat" else None,
                    "agent_tool_count": len(enabled_tools) if app_mode_norm == "agent-chat" else 0,
                    "dsl_version": doc.get("version"),
                    "node_count": 0,
                    "code_node_count": 0,
                    "answer_node_count": 0,
                    "start_inputs": start_inputs,
                    "end_outputs": [],
                    "environment_variables": [],
                    "conversation_variables": [],
                }
            )
        else:
            wf_block = doc.get("workflow") if isinstance(doc.get("workflow"), dict) else {}
            graph_block = wf_block.get("graph") if isinstance(wf_block.get("graph"), dict) else {}
            nodes = graph_block.get("nodes") if isinstance(graph_block.get("nodes"), list) else []

            code_nodes = [
                n for n in nodes if isinstance(n, dict) and (n.get("data") or {}).get("type") == "code"
            ]
            answer_nodes = [
                n for n in nodes if isinstance(n, dict) and (n.get("data") or {}).get("type") == "answer"
            ]
            start_inputs = []
            end_outputs = []
            for n in nodes:
                if not isinstance(n, dict):
                    continue
                data = n.get("data") if isinstance(n.get("data"), dict) else {}
                ntype = data.get("type")
                if ntype == "start":
                    for v in data.get("variables") or []:
                        if isinstance(v, dict) and v.get("variable"):
                            start_inputs.append(str(v["variable"]))
                elif ntype == "end":
                    for o in data.get("outputs") or []:
                        if isinstance(o, dict) and o.get("variable"):
                            end_outputs.append(str(o["variable"]))

            env_names = [
                str(ev["name"])
                for ev in (wf_block.get("environment_variables") or [])
                if isinstance(ev, dict) and ev.get("name")
            ]
            conv_names = [
                str(cv["name"])
                for cv in (wf_block.get("conversation_variables") or [])
                if isinstance(cv, dict) and cv.get("name")
            ]

            payload.update(
                {
                    "app_name": app_block.get("name"),
                    "app_mode": app_mode,
                    "is_chatflow": app_mode_norm == "advanced-chat",
                    "is_model_config": False,
                    "is_roster_agent": False,
                    "is_chat_api": app_mode_norm in CHAT_API_MODES,
                    "dsl_version": doc.get("version"),
                    "node_count": len(nodes),
                    "code_node_count": len(code_nodes),
                    "answer_node_count": len(answer_nodes),
                    "start_inputs": start_inputs,
                    "end_outputs": end_outputs,
                    "environment_variables": env_names,
                    "conversation_variables": conv_names,
                }
            )

    try:
        from difycult.agent_skills.manager import inspect_agent_skills

        inspected_skills = inspect_agent_skills(str(resolved_wf))
        payload["agent_skill_count"] = len(inspected_skills)
        payload["agent_skills"] = [
            {"name": s["name"], "scope": s["scope"], "status": s["status"], "eval_status": s["eval_status"]}
            for s in inspected_skills
        ]
        payload["skill_evals"] = {
            "ready": sum(1 for s in inspected_skills if s["eval_status"] == "ready"),
            "missing": sum(1 for s in inspected_skills if s["eval_status"] != "ready"),
        }
    except Exception:
        payload["agent_skill_count"] = 0
        payload["agent_skills"] = []
        payload["skill_evals"] = {"ready": 0, "missing": 0}

    try:
        inspected = inspect_code_nodes(str(resolved_wf))
        payload["unit_tests"] = {
            "tested": sum(1 for n in inspected if n["status"] == "tested"),
            "stub": sum(1 for n in inspected if n["status"] == "stub"),
            "missing": sum(1 for n in inspected if n["status"] == "missing"),
        }
    except Exception:
        payload["unit_tests"] = {"tested": 0, "stub": 0, "missing": 0}

    try:
        inspected_llm = inspect_llm_nodes(str(resolved_wf))
        agent_count = sum(1 for n in inspected_llm if n.get("source_kind") == "agent_node")
        payload["llm_node_count"] = len(inspected_llm) - agent_count
        payload["agent_node_count"] = agent_count
        payload["llm_prompts"] = {
            "extracted": sum(1 for n in inspected_llm if n["prompt_status"] == "extracted"),
            "inline": sum(1 for n in inspected_llm if n["prompt_status"] in ("inline", "partial")),
            "missing_file": sum(1 for n in inspected_llm if n["prompt_status"] == "missing_file"),
        }
        payload["llm_evals"] = {
            "ready": sum(1 for n in inspected_llm if n["eval_status"] == "ready"),
            "missing": sum(1 for n in inspected_llm if n["eval_status"] != "ready"),
        }
    except Exception:
        payload["llm_node_count"] = 0
        payload["agent_node_count"] = 0
        payload["llm_prompts"] = {"extracted": 0, "inline": 0, "missing_file": 0}
        payload["llm_evals"] = {"ready": 0, "missing": 0}

    return payload


def _print_info_human(info: dict[str, Any]) -> None:
    typer.echo(f"difycult            v{info['cli_version']}")
    typer.echo(f"CLI path:           {info['cli_install_path']}")
    typer.echo(f"OS / Python:        {info['os']} / Python {info['python_version']}")
    typer.echo(f"Workflow directory: {info['workflow_dir']}")
    typer.echo(f"Dist directory:     {info['dist_dir']}")

    if not info.get("has_project"):
        typer.echo("\nProject:            (no template.yml found in workflow directory)")
        typer.echo("Hint:               Run 'difycult create <dir>' or 'difycult scaffold import <file>'")
    else:
        typer.echo("\nWorkflow:")
        typer.echo(f"  App name / mode:  {info.get('app_name') or info['workflow_name']} ({info.get('app_mode') or 'unknown'})")
        typer.echo(f"  DSL version:      {info.get('dsl_version') or 'unknown'}")
        typer.echo(f"  Authoring mode:   {info.get('authoring_mode')}")
        app_mode_str = str(info.get("app_mode") or "").strip().lower()
        is_mc = bool(info.get("is_model_config"))
        is_roster = bool(info.get("is_roster_agent"))
        is_chatflow = bool(info.get("is_chatflow"))
        lp = info.get("llm_prompts") or {}
        le = info.get("llm_evals") or {}
        se = info.get("skill_evals") or {}
        if is_roster:
            typer.echo(f"  Model:            {info.get('model_name') or 'unknown'}")
            typer.echo(f"  Tools:            {info.get('agent_tool_count', 0)} enabled tool(s)")
            typer.echo(
                f"  Agent skills:     {info.get('agent_skill_count', 0)} total "
                f"(evals: {se.get('ready', 0)} ready, {se.get('missing', 0)} missing)"
            )
            typer.echo(f"  Spec (.difycult-spec.md): {'present' if info.get('has_spec') else 'absent'}")
            tc_count = info.get("testcase_count")
            tc_label = f"{tc_count} case(s)" if info.get("has_testcases") else "none"
            typer.echo(f"  E2E testcases:    {tc_label}")
            typer.echo(
                f"  Prompt / Eval:    prompts: {lp.get('extracted', 0)} extracted, {lp.get('inline', 0)} inline; "
                f"evals: {le.get('ready', 0)} ready, {le.get('missing', 0)} missing"
            )
        elif is_mc:
            typer.echo(f"  Model:            {info.get('model_name') or 'unknown'}")
            typer.echo(f"  User inputs:      {', '.join(info.get('start_inputs') or []) or '(none)'}")
            if app_mode_str == "agent-chat":
                typer.echo(
                    f"  Agent strategy:   {info.get('agent_strategy') or 'function_call'} "
                    f"({info.get('agent_tool_count', 0)} enabled tool(s))"
                )
            typer.echo(f"  Spec (.difycult-spec.md): {'present' if info.get('has_spec') else 'absent'}")
            tc_count = info.get("testcase_count")
            tc_label = f"{tc_count} case(s)" if info.get("has_testcases") else "none"
            typer.echo(f"  E2E testcases:    {tc_label}")
            typer.echo(
                f"  Prompt / Eval:    prompts: {lp.get('extracted', 0)} extracted, {lp.get('inline', 0)} inline; "
                f"evals: {le.get('ready', 0)} ready, {le.get('missing', 0)} missing"
            )
        else:
            typer.echo(f"  Nodes / Code:     {info.get('node_count', 0)} total, {info.get('code_node_count', 0)} code")
            if is_chatflow:
                typer.echo(f"  Answer nodes:     {info.get('answer_node_count', 0)}")
            typer.echo(f"  Start inputs:     {', '.join(info.get('start_inputs') or []) or '(none)'}")
            if is_chatflow:
                typer.echo(
                    f"  Conversation vars:{' ' if info.get('conversation_variables') else ' '}"
                    f"{', '.join(info.get('conversation_variables') or []) or '(none)'}"
                )
            else:
                typer.echo(f"  End outputs:      {', '.join(info.get('end_outputs') or []) or '(none)'}")
            typer.echo(f"  Env variables:    {', '.join(info.get('environment_variables') or []) or '(none)'}")
            typer.echo(f"  Spec (.difycult-spec.md): {'present' if info.get('has_spec') else 'absent'}")
            tc_count = info.get("testcase_count")
            tc_label = f"{tc_count} case(s)" if info.get("has_testcases") else "none"
            typer.echo(f"  E2E testcases:    {tc_label}")
            ut = info.get("unit_tests") or {}
            typer.echo(
                f"  Unit tests:       {ut.get('tested', 0)} tested, "
                f"{ut.get('stub', 0)} stub, {ut.get('missing', 0)} missing"
            )
            agent_note = f" + {info['agent_node_count']} Agent" if info.get("agent_node_count") else ""
            typer.echo(
                f"  LLM nodes:        {info.get('llm_node_count', 0)}{agent_note} total "
                f"(prompts: {lp.get('extracted', 0)} extracted, {lp.get('inline', 0)} inline; "
                f"evals: {le.get('ready', 0)} ready, {le.get('missing', 0)} missing)"
            )
            if info.get("agent_skill_count"):
                typer.echo(
                    f"  Agent skills:     {info['agent_skill_count']} total "
                    f"(evals: {se.get('ready', 0)} ready, {se.get('missing', 0)} missing)"
                )

        env_ready = info.get("env_readiness") or {}
        api_labels = {
            "advanced-chat": "Chatflow API:    ",
            "chat": "Chat API:        ",
            "agent-chat": "Agent API:       ",
            "completion": "Completion API:  ",
        }
        api_label = api_labels.get(app_mode_str, "Workflow API:    ")
        typer.echo("\nAPI Readiness (.env / shell):")
        typer.echo(f"  {api_label} {'ready' if env_ready.get('workflow_api_ready') else 'not configured'}")
        typer.echo(f"  Console API:      {'ready' if env_ready.get('console_api_ready') else 'not configured'}")

    skills = info.get("installed_skills") or []
    typer.echo("")
    if not skills:
        typer.echo("Installed skills:   none")
        parent = info.get("parent_workspace_skills")
        if parent:
            typer.echo(f"  Workspace skills found in parent: {parent}")
            typer.echo("  Run 'difycult setup --workspace --skills-only' here if needed.")
    else:
        by_scope: dict[str, list[dict[str, Any]]] = {}
        for s in skills:
            by_scope.setdefault(s.get("scope", "unknown"), []).append(s)
        for scope, entries in sorted(by_scope.items()):
            typer.echo(f"Installed skills ({scope}): {len(entries)}")
            for s in entries:
                ver = f"v{s['version']}" if s.get("version") else "unknown"
                typer.echo(f"  - {s['name']} ({ver})")


def register_info_command(app: typer.Typer) -> None:
    """Register `info` command on the root Typer app."""

    @app.command("info")
    def cmd_info(
        ctx: typer.Context,
        as_json: Annotated[bool, typer.Option("--json", help="Output diagnostics as JSON.")] = False,
        workflow_dir: WorkflowDirOpt = None,
        dist_dir: DistDirOpt = None,
    ) -> None:
        """Show project configuration, paths, API readiness, installed skills, and CLI version."""
        wf_dir, d_dir = resolve_dirs(ctx, workflow_dir, dist_dir)

        def _run() -> int:
            info = collect_info(workflow_dir=wf_dir, dist_dir=d_dir)
            if as_json:
                typer.echo(json.dumps(info, ensure_ascii=False, indent=2))
            else:
                _print_info_human(info)
            return 0

        run_guarded(_run)
