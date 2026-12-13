"""Local skill discovery and version drift detection for difycult."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Optional

import yaml

from difycult.skills._bundle import SKILL_PREFIX

_SKILLS_CHECK_INTERVAL = 12 * 60 * 60  # 12 hours
_CI_ENV_VARS = ("CI", "BUILD_ID", "GITHUB_ACTIONS", "GITLAB_CI")


def parse_skill_version(skill_md: Path) -> Optional[str]:
    """Extract ``metadata.version`` from a SKILL.md YAML frontmatter, or None."""
    try:
        content = skill_md.read_text(encoding="utf-8")
    except OSError:
        return None
    if not content.startswith("---"):
        return None
    parts = content.split("---", 2)
    if len(parts) < 3:
        return None
    try:
        frontmatter = yaml.safe_load(parts[1])
    except yaml.YAMLError:
        return None
    if not isinstance(frontmatter, dict):
        return None
    meta = frontmatter.get("metadata")
    if not isinstance(meta, dict):
        return None
    version = meta.get("version")
    return str(version) if version is not None and str(version).strip() else None


def _skill_search_roots(cwd: Path, home: Path) -> list[tuple[str, Path]]:
    return [
        ("workspace", cwd / ".agents" / "skills"),
        ("global", home / ".agents" / "skills"),
        ("antigravity-ide", home / ".gemini" / "config" / "skills"),
        ("antigravity-cli", home / ".gemini" / "antigravity-cli" / "skills"),
    ]


def discover_installed_skills(
    cwd: Optional[Path] = None,
    home: Optional[Path] = None,
) -> list[dict]:
    """Scan local canonical and Antigravity skill stores for ``difycult-*`` skills."""
    base_cwd = (cwd or Path.cwd()).resolve()
    base_home = (home or Path.home()).resolve()

    found: list[dict] = []
    seen_real_paths: set[str] = set()

    for scope, root in _skill_search_roots(base_cwd, base_home):
        if not root.is_dir():
            continue
        try:
            entries = sorted(root.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        for entry in entries:
            if not entry.name.startswith(SKILL_PREFIX):
                continue
            skill_md = entry / "SKILL.md"
            if not skill_md.is_file():
                continue
            try:
                resolved = str(entry.resolve())
            except OSError:
                resolved = str(entry)
            if resolved in seen_real_paths:
                continue
            seen_real_paths.add(resolved)
            found.append(
                {
                    "name": entry.name,
                    "version": parse_skill_version(skill_md),
                    "scope": scope,
                    "path": str(entry),
                }
            )
    return found


def _has_workspace_skills(directory: Path) -> bool:
    skills_dir = directory / ".agents" / "skills"
    try:
        return any((d / "SKILL.md").is_file() for d in skills_dir.glob(f"{SKILL_PREFIX}*"))
    except OSError:
        return False


def find_parent_workspace_skills(start: Path, *, home: Optional[Path] = None) -> Optional[Path]:
    """Return nearest ancestor of ``start`` (excluding home) containing workspace skills."""
    resolved_start = start.resolve()
    if _has_workspace_skills(resolved_start):
        return None
    resolved_home = (home or Path.home()).resolve()
    for parent in resolved_start.parents:
        if parent != resolved_home and _has_workspace_skills(parent):
            return parent
    return None


def _is_ci_or_disabled() -> bool:
    if os.environ.get("DIFYCULT_NO_SKILLS_CHECK") == "1":
        return True
    return any(os.environ.get(var) for var in _CI_ENV_VARS)


def _stamp_path(home: Optional[Path] = None) -> Path:
    base_home = (home or Path.home()).resolve()
    return base_home / ".agents" / ".difycult_skills_check"


def _skills_check_is_due(stamp_file: Path) -> bool:
    try:
        last = float(stamp_file.read_text(encoding="utf-8").strip())
        return (time.time() - last) > _SKILLS_CHECK_INTERVAL
    except (OSError, ValueError):
        return True


def _record_skills_check(stamp_file: Path) -> None:
    try:
        stamp_file.parent.mkdir(parents=True, exist_ok=True)
        stamp_file.write_text(str(time.time()), encoding="utf-8")
    except OSError:
        pass


def check_skills_version(
    *,
    cwd: Optional[Path] = None,
    home: Optional[Path] = None,
    force: bool = False,
) -> None:
    """Warn to stderr if any locally installed ``difycult-*`` skill version differs from CLI."""
    if not force and _is_ci_or_disabled():
        return
    stamp_file = _stamp_path(home)
    if not force and not _skills_check_is_due(stamp_file):
        return

    try:
        installed = discover_installed_skills(cwd=cwd, home=home)
    except Exception:
        return

    _record_skills_check(stamp_file)
    if not installed:
        return

    from difycult import __version__

    mismatched = [
        (s["name"], s["version"] or "unknown")
        for s in installed
        if s.get("version") != __version__
    ]
    if not mismatched:
        return

    details = "\n".join(f"  - {name} (v{ver})" for name, ver in mismatched)
    print(
        f"[WARN] Skills version mismatch — CLI is v{__version__}, but {len(mismatched)} skill(s) differ:\n"
        f"{details}\n"
        "Run 'difycult update' to sync.",
        file=sys.stderr,
    )
