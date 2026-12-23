"""Mirror globally-installed difycult skills into Antigravity's skill directories."""
from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path
from typing import Optional

from difycult.skills._bundle import SKILL_PREFIX

_CANONICAL_SUBPATH = (".agents", "skills")
_ANTIGRAVITY_SUBPATHS = (
    (".gemini", "config", "skills"),
    (".gemini", "antigravity-cli", "skills"),
)


def _display(path: Path, home: Path) -> str:
    try:
        return f"~/{path.relative_to(home)}"
    except ValueError:
        return str(path)


def _is_link(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    if callable(is_junction):
        try:
            return bool(is_junction())
        except OSError:
            return False
    return False


def _strip_extended_prefix(path: str) -> str:
    r"""Drop the ``\\?\`` prefix that Windows adds to link targets, so they compare equal to normal paths."""
    if path.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path[8:]
    return path.removeprefix("\\\\?\\")


def _link_target_into(entry: Path, source_root: Path) -> bool:
    if not _is_link(entry):
        return False
    try:
        target = Path(_strip_extended_prefix(os.readlink(entry)))
        if not target.is_absolute():
            target = (entry.parent / target).resolve()
        else:
            target = target.resolve()
        resolved_source = source_root.resolve()
        return resolved_source == target or resolved_source in target.parents
    except OSError:
        return False


def _link_dir(source: Path, link: Path) -> bool:
    """Point ``link`` at ``source`` with a directory symlink (junction fallback on Windows)."""
    try:
        if link.exists() and os.path.realpath(link) == os.path.realpath(source):
            return True
    except OSError:
        pass

    if _is_link(link):
        try:
            link.unlink()
        except OSError:
            pass
    elif link.exists():
        return False

    link.parent.mkdir(parents=True, exist_ok=True)

    try:
        os.symlink(source, link, target_is_directory=True)
        return True
    except (OSError, NotImplementedError):
        pass

    if os.name == "nt":
        try:
            subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(source)],
                check=True,
                capture_output=True,
                text=True,
            )
            return True
        except (OSError, subprocess.CalledProcessError):
            pass

    logging.warning(
        "Could not link skill '%s' into %s.",
        source.name,
        link.parent,
    )
    return False


def _prune_dead_links(target_root: Path, source_root: Path) -> None:
    if not target_root.is_dir():
        return
    for entry in target_root.iterdir():
        if entry.exists() or not _link_target_into(entry, source_root):
            continue
        try:
            entry.unlink()
        except OSError as exc:
            logging.warning("Could not remove stale skill link %s: %s", entry, exc)


def link_skills_for_antigravity(
    *,
    home: Optional[Path] = None,
    skills_dir: Optional[Path] = None,
) -> list[str]:
    """Link canonical ``difycult-*`` global skills into Antigravity's skill directories.

    No-op when ``~/.gemini`` or the canonical skills store does not exist.
    Never overwrites real (non-link) directories.
    """
    resolved_home = (home or Path.home()).resolve()
    if not (resolved_home / ".gemini").is_dir():
        return []

    source_root = (skills_dir or resolved_home.joinpath(*_CANONICAL_SUBPATH)).resolve()
    if not source_root.is_dir():
        return []

    skill_dirs = [
        d
        for d in sorted(source_root.iterdir(), key=lambda p: p.name)
        if d.is_dir() and d.name.startswith(SKILL_PREFIX) and (d / "SKILL.md").is_file()
    ]

    summary: list[str] = []
    for subpath in _ANTIGRAVITY_SUBPATHS:
        target_root = resolved_home.joinpath(*subpath)
        linked = sum(
            1 for skill_dir in skill_dirs if _link_dir(skill_dir, target_root / skill_dir.name)
        )
        _prune_dead_links(target_root, source_root)
        if linked:
            summary.append(f"Linked {linked} skill(s) into {_display(target_root, resolved_home)}")
    return summary
