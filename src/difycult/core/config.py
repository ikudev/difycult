"""Configuration, CWD-relative path resolution, and shared helpers for difycult."""
import os
from typing import Optional
import yaml

_WORKFLOWS_DIR: Optional[str] = None
_DIST_DIR: Optional[str] = None


class BlockDumper(yaml.SafeDumper):
    """YAML dumper that formats multiline strings using literal block style (|)."""


BlockDumper.add_representer(
    str,
    lambda d, s: d.represent_scalar("tag:yaml.org,2002:str", s, style="|" if "\n" in s else None),
)


def resolve_workflows_dir(specified_dir: Optional[str] = None) -> str:
    """Resolve the workflows root directory relative to the current working directory.

    Precedence:
      1. Explicitly specified directory (when non-empty)
      2. DIFYCULT_WORKFLOWS_DIR environment variable
      3. ./workflows relative to the current working directory
    """
    if specified_dir:
        return os.path.abspath(specified_dir)
    env_dir = os.environ.get("DIFYCULT_WORKFLOWS_DIR", "").strip()
    if env_dir:
        return os.path.abspath(env_dir)
    return os.path.abspath(os.path.join(os.getcwd(), "workflows"))


def set_workflows_dir(path: Optional[str] = None) -> str:
    """Set and return the active workflows directory."""
    global _WORKFLOWS_DIR
    _WORKFLOWS_DIR = resolve_workflows_dir(path)
    return _WORKFLOWS_DIR


def get_workflows_dir() -> str:
    """Get the active workflows directory, resolving dynamically if unset."""
    if _WORKFLOWS_DIR is not None:
        return _WORKFLOWS_DIR
    return resolve_workflows_dir()


def resolve_dist_dir(specified_dir: Optional[str] = None) -> str:
    """Resolve the dist directory relative to the current working directory.

    Precedence:
      1. Explicitly specified directory (when non-empty)
      2. DIFYCULT_DIST_DIR environment variable
      3. ./dist relative to the current working directory
    """
    if specified_dir:
        return os.path.abspath(specified_dir)
    env_dir = os.environ.get("DIFYCULT_DIST_DIR", "").strip()
    if env_dir:
        return os.path.abspath(env_dir)
    return os.path.abspath(os.path.join(os.getcwd(), "dist"))


def set_dist_dir(path: Optional[str] = None) -> str:
    """Set and return the active dist directory."""
    global _DIST_DIR
    _DIST_DIR = resolve_dist_dir(path)
    return _DIST_DIR


def get_dist_dir() -> str:
    """Get the active dist directory, resolving dynamically if unset."""
    if _DIST_DIR is not None:
        return _DIST_DIR
    return resolve_dist_dir()


def reset_dirs() -> None:
    """Clear cached active directories (intended for test isolation)."""
    global _WORKFLOWS_DIR, _DIST_DIR
    _WORKFLOWS_DIR = None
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


def load_workflow_env(workflow_name: str, workflows_dir: Optional[str] = None) -> dict:
    """Load .env files with precedence: os.environ > workflow .env > project root .env > CWD .env."""
    base_dir = os.path.abspath(workflows_dir) if workflows_dir else get_workflows_dir()
    workflow_env_path = os.path.join(base_dir, workflow_name, ".env")
    project_root_env_path = os.path.join(os.path.dirname(base_dir), ".env")
    cwd_env_path = os.path.join(os.getcwd(), ".env")

    wf_loaded = load_dotenv(workflow_env_path)
    root_loaded = load_dotenv(project_root_env_path)
    cwd_loaded = {}
    if os.path.abspath(cwd_env_path) != os.path.abspath(project_root_env_path):
        cwd_loaded = load_dotenv(cwd_env_path)

    merged = {}
    merged.update(cwd_loaded)
    merged.update(root_loaded)
    merged.update(wf_loaded)
    return merged


def get_workflow_dir(workflow_name: str, workflows_dir: Optional[str] = None) -> str:
    """Return path to workflow directory, verifying existence."""
    base_dir = os.path.abspath(workflows_dir) if workflows_dir else get_workflows_dir()
    path = os.path.join(base_dir, workflow_name)
    if not os.path.isdir(path):
        raise FileNotFoundError(f"Workflow directory not found: {path} (under {base_dir})")
    return path
