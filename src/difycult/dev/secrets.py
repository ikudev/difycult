"""Heuristics that spot secrets about to leak: hard-coded keys and `.env` files that Git would commit."""
import fnmatch
import os
import re
import subprocess
from typing import Iterator, List, Optional, Tuple

# Values that identify themselves as credentials, wherever they appear.
_KNOWN_KEYS = [
    ("private key", re.compile(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----")),
    ("AWS access key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("Google API key", re.compile(r"\bAIza[\w-]{35}(?![\w-])")),
    ("GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_\w{40,})")),
    ("GitLab token", re.compile(r"\bglpat-[\w-]{20,}")),
    ("Slack token", re.compile(r"\bxox[abprs]-[\w-]{10,}")),
    ("Stripe key", re.compile(r"\b[rs]k_live_[A-Za-z0-9]{16,}")),
    ("API key", re.compile(r"\bsk-(?=[\w-]*\d)[\w-]{20,}")),
    ("Dify API key", re.compile(r"\b(?:app|dataset)-(?=[A-Za-z]*\d)[A-Za-z0-9]{24}\b")),
    ("JSON Web Token", re.compile(r"\beyJ[\w-]{8,}\.eyJ[\w-]{8,}\.[\w-]{8,}")),
]

_SECRET_NAME = (
    r"(?:[\w-]*[_-])?(?:api[_-]?key|apikey|secret(?:[_-]?key)?|access[_-]?key|private[_-]?key|"
    r"token|password|passwd|authorization)"
)
_SECRET_NAME_RE = re.compile(rf"^{_SECRET_NAME}$", re.IGNORECASE)
_AUTH_SCHEME_RE = re.compile(r"^(?:bearer|basic|token)\s+", re.IGNORECASE)
# api_key = "...", "api_key": "...", api_key: str = "...", api_key="..."
_QUOTED_RE = re.compile(
    rf"""(?<![\w-]){_SECRET_NAME}["']?\s*(?::\s*\w+\s*=|[:=])\s*(["'])(?P<value>[^"'\n]+)\1""",
    re.IGNORECASE,
)
# api_key: ... and ?api_key=... in prose, URLs, and HTTP header or parameter lines
_BARE_RE = re.compile(
    rf"(?<![\w-]){_SECRET_NAME}[ \t]*[:=][ \t]*(?P<value>(?:(?:bearer|basic|token)[ \t]+)?[^\s\"'&,;]+)",
    re.IGNORECASE,
)
_PLACEHOLDER_RE = re.compile(
    r"your|example|placeholder|change[_-]?me|dummy|redacted|x{4,}|\*{3,}|\.{3}|^<.*>$|[{}$]|://", re.IGNORECASE
)
# Names of variables rather than values: SERVICE_API_KEY, service_token_v2
_IDENTIFIER_RE = re.compile(r"^(?:[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+|[a-z][a-z0-9]*(?:_[a-z0-9]+)+)$")


def _looks_secret(value: str, *, min_length: int = 8, need_digit: bool = True) -> bool:
    value = _AUTH_SCHEME_RE.sub("", value.strip())
    if len(value) < min_length or re.search(r"\s", value):
        return False
    if _PLACEHOLDER_RE.search(value) or _IDENTIFIER_RE.match(value):
        return False
    return not need_digit or bool(re.search(r"\d", value) and re.search(r"[A-Za-z]", value))


def find_hardcoded_keys(text: str, *, bare_min_length: Optional[int] = 16) -> List[Tuple[int, str]]:
    """Return ``(line, kind)`` for each line of ``text`` with a likely key. Never returns the key itself.

    ``bare_min_length`` is the shortest unquoted value to report, or ``None`` to skip
    unquoted values, which in source code are expressions rather than literals.
    """
    found = []
    for lineno, line in enumerate(text.splitlines(), 1):
        kind = next((k for k, rx in _KNOWN_KEYS if rx.search(line)), None)
        if kind is None and any(_looks_secret(m["value"]) for m in _QUOTED_RE.finditer(line)):
            kind = "secret"
        if kind is None and bare_min_length is not None:
            if any(_looks_secret(m["value"], min_length=bare_min_length) for m in _BARE_RE.finditer(line)):
                kind = "secret"
        if kind:
            found.append((lineno, kind))
    return found


def _leaves(obj: object, path: str = "", parent: str = "") -> Iterator[Tuple[str, str, str]]:
    """Yield ``(path, name, text)`` for every string.

    ``name`` is the string's own key. For a `value` it is what the value belongs to: the
    sibling `key` or `name`, or the enclosing key.
    """
    if isinstance(obj, dict):
        for k, v in obj.items():
            where = f"{path}.{k}" if path else str(k)
            if isinstance(v, str):
                yield where, str(obj.get("key") or obj.get("name") or parent) if k == "value" else str(k), v
            else:
                yield from _leaves(v, where, str(k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            if isinstance(v, str):
                yield f"{path}[{i}]", "", v
            else:
                yield from _leaves(v, f"{path}[{i}]")


def _scan_mapping(obj: object, label: str, *, node_type: str = "") -> List[str]:
    out = []
    is_http = node_type == "http-request"
    for path, name, text in _leaves(obj):
        if is_http and path == "authorization.config.api_key":
            # Whatever is typed here is a credential, so it needs no digits to look like one.
            hits = [(1, "secret")] if _looks_secret(text, min_length=1, need_digit=False) else []
        elif _SECRET_NAME_RE.match(name) and _looks_secret(text):
            hits = [(1, "secret")]
        elif node_type == "code" and path == "code":
            hits = find_hardcoded_keys(text, bare_min_length=None)
        else:
            hits = find_hardcoded_keys(text, bare_min_length=8 if is_http else 16)
        for lineno, kind in hits:
            line = f" line {lineno}" if "\n" in text.strip() else ""
            out.append(_message(f"{label} {path}{line}", kind))
    return out


def _message(where: str, kind: str) -> str:
    return (
        f"{where}: possible hard-coded {kind}; "
        "declare it in environment_variables, keep the value in .env, and refer to it by name"
    )


def lint_hardcoded_keys(workflow_dir: str, dsl: dict) -> List[str]:
    """Warn about likely keys typed into template.yml, `nodes/*.py`, or `prompts/*`."""
    out: List[str] = []
    workflow = dsl.get("workflow") if isinstance(dsl.get("workflow"), dict) else {}
    graph = workflow.get("graph") if isinstance(workflow.get("graph"), dict) else {}
    for node in graph.get("nodes") or []:
        data = node.get("data") if isinstance(node, dict) else None
        if isinstance(data, dict):
            label = f"[{node.get('id', '')}] '{data.get('title', '?')}'"
            out.extend(_scan_mapping(data, label, node_type=str(data.get("type") or "")))
    for section in ("model_config", "agent_packages"):
        out.extend(_scan_mapping(dsl.get(section), section))
    out.extend(_scan_mapping(workflow.get("conversation_variables"), "conversation_variables"))

    for folder, extensions in (("nodes", (".py",)), ("prompts", (".prompt", ".md", ".txt"))):
        for root, dirs, files in os.walk(os.path.join(workflow_dir, folder)):
            dirs.sort()
            for fname in sorted(files):
                if not fname.endswith(extensions):
                    continue
                path = os.path.join(root, fname)
                with open(path, encoding="utf-8", errors="replace") as f:
                    text = f.read()
                rel = os.path.relpath(path, workflow_dir).replace(os.sep, "/")
                for lineno, kind in find_hardcoded_keys(text, bare_min_length=None if folder == "nodes" else 16):
                    out.append(_message(f"{rel}:{lineno}", kind))
    return out


def _ignored_by_file(gitignore_path: str, name: str) -> bool:
    """Approximate Git's rules for a file next to its .gitignore: the last matching pattern wins."""
    ignored = False
    with open(gitignore_path, encoding="utf-8", errors="replace") as f:
        for raw in f:
            pattern = raw.strip()
            if not pattern or pattern.startswith("#") or pattern.endswith("/"):
                continue
            negated = pattern.startswith("!")
            pattern = pattern.lstrip("!").removeprefix("**/").removeprefix("/")
            if fnmatch.fnmatchcase(name, pattern):
                ignored = not negated
    return ignored


def _git_ignores(workflow_dir: str, name: str) -> Optional[bool]:
    """Ask Git whether it ignores the file; ``None`` when Git is missing or this is not a repository."""
    try:
        code = subprocess.run(
            ["git", "check-ignore", "-q", "--", name],
            cwd=workflow_dir,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
        ).returncode
    except (OSError, subprocess.SubprocessError):
        return None
    return {0: True, 1: False}.get(code)


def unignored_env_files(workflow_dir: str) -> List[str]:
    """Names of `.env` files in ``workflow_dir`` that Git tracks or would commit, except `.env.example`."""
    gitignore_path = os.path.join(workflow_dir, ".gitignore")
    out = []
    for name in sorted(os.listdir(workflow_dir)):
        if name != ".env" and not name.startswith(".env."):
            continue
        if name.endswith((".example", ".sample", ".template")) or not os.path.isfile(os.path.join(workflow_dir, name)):
            continue
        ignored = _git_ignores(workflow_dir, name)
        if ignored is None:
            ignored = not os.path.isfile(gitignore_path) or _ignored_by_file(gitignore_path, name)
        if not ignored:
            out.append(name)
    return out


def env_file_warnings(workflow_dir: str) -> List[str]:
    """Warn about each `.env` file that Git tracks or would commit."""
    return [
        f"{name} holds secrets but Git does not ignore it; add '.env', '.env.*' and '!.env.example' to .gitignore "
        f"(if it is already committed, also run 'git rm --cached {name}' and replace its keys)"
        for name in unignored_env_files(workflow_dir)
    ]
