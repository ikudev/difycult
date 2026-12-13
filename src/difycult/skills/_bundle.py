"""Locate the bundled difycult skills shipped inside the package."""
from __future__ import annotations

from pathlib import Path

SKILL_PREFIX = "difycult-"
SKILL_BUNDLE_DIR = Path(__file__).resolve().parent / "data"


def is_skill_dir(path: Path) -> bool:
    """Return True if ``path`` is a bundled ``difycult-*`` skill directory with SKILL.md."""
    return (
        path.is_dir()
        and path.name.startswith(SKILL_PREFIX)
        and (path / "SKILL.md").is_file()
    )


def get_bundled_skills_dir() -> Path | None:
    """Return the bundled skills directory if it exists and contains skills, else None."""
    if not SKILL_BUNDLE_DIR.is_dir():
        return None
    return (
        SKILL_BUNDLE_DIR
        if any(is_skill_dir(entry) for entry in SKILL_BUNDLE_DIR.iterdir())
        else None
    )


def list_bundled_skills() -> list[Path]:
    """Return a sorted list of bundled ``difycult-*`` skill directories."""
    bundled_dir = get_bundled_skills_dir()
    if bundled_dir is None:
        return []
    return sorted((entry for entry in bundled_dir.iterdir() if is_skill_dir(entry)), key=lambda p: p.name)
