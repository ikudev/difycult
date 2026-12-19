"""Configuration, workflow-directory path resolution, and shared helpers for difycult."""
import os
from typing import Optional
import yaml

_WORKFLOW_DIR: Optional[str] = None
_DIST_DIR: Optional[str] = None

GRAPH_APP_MODES = ("workflow", "advanced-chat")
MODEL_CONFIG_APP_MODES = ("chat", "agent-chat", "completion")
ROSTER_AGENT_APP_MODES = ("agent",)
CHAT_API_MODES = ("advanced-chat", "chat", "agent-chat", "agent")
ALL_APP_MODES = ("workflow", "advanced-chat", "chat", "agent-chat", "agent", "completion")


def normalize_app_mode(mode: Optional[str]) -> str:
    """Normalize a user-supplied or DSL app mode into a canonical Dify mode."""
    raw = (mode or "workflow").strip().lower()
    if raw == "workflow":
        return "workflow"
    if raw in ("chatflow", "advanced-chat"):
        return "advanced-chat"
    if raw in ("chatbot", "chat"):
        return "chat"
    if raw in ("agent", "agent-chat"):
        return "agent-chat"
    if raw in ("agent-v2", "roster-agent"):
        return "agent"
    if raw in ("completion", "text-generator"):
        return "completion"
    raise ValueError(
        f"Unsupported app mode '{mode}'. Choose 'workflow', 'chatflow' ('advanced-chat'), "
        "'chatbot' ('chat'), 'agent' ('agent-chat'), 'agent-v2' ('roster-agent'), or 'completion'."
    )


def is_roster_agent_dsl(dsl: object) -> bool:
    """Return True if a parsed Dify DSL represents a Roster Agent (`app.mode: agent` with `agent_packages`)."""
    if not isinstance(dsl, dict):
        return False
    mode = str((dsl.get("app") or {}).get("mode") or "").strip().lower()
    if mode == "agent":
        return isinstance(dsl.get("agent_packages"), dict) or isinstance(dsl.get("agent"), dict)
    return False


def is_dify_agent_v2_node(node_data: object) -> bool:
    """Return True if ``node_data`` identifies a Dify Agent V2 workflow node (`version: '2'`, `agent_node_kind: 'dify_agent'`)."""
    if not isinstance(node_data, dict):
        return False
    return (
        node_data.get("type") == "agent"
        and str(node_data.get("version") or "") == "2"
        and node_data.get("agent_node_kind") == "dify_agent"
    )


def is_model_config_dsl(dsl: object) -> bool:
    """Return True if a parsed Dify DSL represents a model_config app (chat, agent-chat, completion)."""
    if not isinstance(dsl, dict):
        return False
    if is_roster_agent_dsl(dsl):
        return False
    mode = str((dsl.get("app") or {}).get("mode") or "").strip().lower()
    if mode in MODEL_CONFIG_APP_MODES:
        return True
    return isinstance(dsl.get("model_config"), dict) and not isinstance(dsl.get("workflow"), dict)


def extract_user_input_form_vars(model_config: object) -> list[dict]:
    """Flatten Dify `model_config.user_input_form` widget entries into Start-like variable dicts."""
    if not isinstance(model_config, dict):
        return []
    raw_form = model_config.get("user_input_form")
    if not isinstance(raw_form, list):
        return []
    out: list[dict] = []
    for entry in raw_form:
        if not isinstance(entry, dict):
            continue
        for wtype, meta in entry.items():
            if not isinstance(meta, dict):
                continue
            var_name = str(meta.get("variable") or "").strip()
            if not var_name:
                continue
            item = dict(meta)
            item["variable"] = var_name
            item["type"] = str(item.get("type") or wtype or "text-input").strip().lower()
            out.append(item)
            break
    return out


class BlockDumper(yaml.SafeDumper):
    """YAML dumper that formats multiline strings using literal block style (|)."""


BlockDumper.add_representer(
    str,
    lambda d, s: d.represent_scalar("tag:yaml.org,2002:str", s, style="|" if "\n" in s else None),
)


def resolve_workflow_dir(specified_dir: Optional[str] = None) -> str:
    """Resolve the workflow directory relative to the current working directory.

    Precedence:
      1. Explicitly specified directory (when non-empty)
      2. DIFYCULT_DIR environment variable
      3. Current working directory (.)
    """
    if specified_dir:
        return os.path.abspath(specified_dir)
    env_dir = os.environ.get("DIFYCULT_DIR", "").strip()
    if env_dir:
        return os.path.abspath(env_dir)
    return os.path.abspath(os.getcwd())


def set_workflow_dir(path: Optional[str] = None) -> str:
    """Set and return the active workflow directory."""
    global _WORKFLOW_DIR
    _WORKFLOW_DIR = resolve_workflow_dir(path)
    return _WORKFLOW_DIR


def get_workflow_dir(specified_dir: Optional[str] = None) -> str:
    """Get the active workflow directory, resolving dynamically if unset."""
    if specified_dir:
        return os.path.abspath(specified_dir)
    if _WORKFLOW_DIR is not None:
        return _WORKFLOW_DIR
    return resolve_workflow_dir()


def require_workflow_dir(workflow_dir: Optional[str] = None) -> str:
    """Return the resolved workflow directory, verifying it exists on disk."""
    path = get_workflow_dir(workflow_dir)
    if not os.path.isdir(path):
        raise FileNotFoundError(f"Workflow directory not found: {path}")
    return path


def get_workflow_name(workflow_dir: Optional[str] = None) -> str:
    """Return a clean workflow name derived from the workflow directory basename."""
    resolved = os.path.abspath(get_workflow_dir(workflow_dir))
    return os.path.basename(resolved) or "workflow"


def resolve_dist_dir(specified_dir: Optional[str] = None, workflow_dir: Optional[str] = None) -> str:
    """Resolve the dist directory for compiled/downloaded artifacts.

    Precedence:
      1. Explicitly specified directory (when non-empty)
      2. DIFYCULT_DIST_DIR environment variable
      3. <workflow_dir>/dist
    """
    if specified_dir:
        return os.path.abspath(specified_dir)
    env_dir = os.environ.get("DIFYCULT_DIST_DIR", "").strip()
    if env_dir:
        return os.path.abspath(env_dir)
    return os.path.abspath(os.path.join(get_workflow_dir(workflow_dir), "dist"))


def set_dist_dir(path: Optional[str] = None, workflow_dir: Optional[str] = None) -> str:
    """Set and return the active dist directory."""
    global _DIST_DIR
    _DIST_DIR = resolve_dist_dir(path, workflow_dir=workflow_dir)
    return _DIST_DIR


def get_dist_dir(workflow_dir: Optional[str] = None) -> str:
    """Get the active dist directory, resolving dynamically if unset."""
    if _DIST_DIR is not None:
        return _DIST_DIR
    return resolve_dist_dir(workflow_dir=workflow_dir)


def reset_dirs() -> None:
    """Clear cached active directories (intended for test isolation)."""
    global _WORKFLOW_DIR, _DIST_DIR
    _WORKFLOW_DIR = None
    _DIST_DIR = None


def load_dotenv(env_path: str) -> dict:
    """Load key=value pairs from a .env file into os.environ without overwriting existing keys."""
    loaded = {}
    if not os.path.isfile(env_path):
        return loaded
    with open(env_path, encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip("'").strip('"')
            loaded[k] = v
            if k not in os.environ:
                os.environ[k] = v
    return loaded


def load_workflow_env(workflow_dir: Optional[str] = None) -> dict:
    """Load .env files with precedence: os.environ > <workflow_dir>/.env > CWD/.env."""
    target_dir = os.path.abspath(get_workflow_dir(workflow_dir))
    wf_env_path = os.path.join(target_dir, ".env")
    cwd_env_path = os.path.join(os.path.abspath(os.getcwd()), ".env")

    wf_loaded = load_dotenv(wf_env_path)
    cwd_loaded = {}
    if os.path.abspath(cwd_env_path) != os.path.abspath(wf_env_path):
        cwd_loaded = load_dotenv(cwd_env_path)

    merged = {}
    merged.update(cwd_loaded)
    merged.update(wf_loaded)
    return merged
