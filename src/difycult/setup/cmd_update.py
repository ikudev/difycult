"""`difycult update` command — refresh installed skills and upgrade CLI."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Annotated, Optional

import typer

from difycult._cli_helpers import run_guarded
from difycult.setup._antigravity import link_skills_for_antigravity
from difycult.setup.cmd_setup import _copy_bundled_skills, _run_npx, _skills_store_dir
from difycult.skills._bundle import get_bundled_skills_dir


def run_update(
    *,
    workspace: bool = False,
    yes: bool = False,
    cwd: Optional[Path] = None,
    home: Optional[Path] = None,
) -> int:
    """Update installed difycult skills and best-effort upgrade the CLI package."""
    if not yes:
        confirmed = typer.confirm(
            "This will reinstall/update difycult skills across detected coding agents. Continue?",
            default=True,
        )
        if not confirmed:
            typer.echo("Aborted.")
            return 1

    args = ["--yes", "skills", "update"]
    if not workspace:
        args.append("-g")

    updated_via_npx = False
    try:
        res = _run_npx(args)
        if res.returncode == 0:
            updated_via_npx = True
            if res.stdout.strip():
                for line in res.stdout.strip().splitlines():
                    typer.echo(f"  {line}")
    except FileNotFoundError:
        pass

    if not updated_via_npx:
        bundled_dir = get_bundled_skills_dir()
        if bundled_dir is None:
            raise RuntimeError("Neither npx skills nor bundled skills directory is available.")
        dest_root = _skills_store_dir(workspace=workspace, cwd=cwd, home=home)
        count = _copy_bundled_skills(bundled_dir, dest_root)
        typer.echo(f"  [WARN] 'npx' unavailable or failed; synced {count} bundled skill(s) to {dest_root}")

    if not workspace:
        for line in link_skills_for_antigravity(home=home):
            typer.echo(f"  {line}")

    typer.secho("[SUCCESS] Skills updated.", fg=typer.colors.GREEN)

    uv_bin = shutil.which("uv")
    if uv_bin:
        subprocess.run([uv_bin, "tool", "upgrade", "difycult"], check=False)
    return 0


def register_update_command(app: typer.Typer) -> None:
    """Register `update` command on the root Typer app."""

    @app.command("update")
    def cmd_update(
        workspace: Annotated[
            bool,
            typer.Option("--workspace", help="Update workspace-level skills instead of global."),
        ] = False,
        yes: Annotated[
            bool,
            typer.Option("--yes", "-y", help="Skip confirmation prompt."),
        ] = False,
    ) -> None:
        """Force-reinstall difycult skills to all detected coding agents and upgrade CLI."""
        run_guarded(lambda: run_update(workspace=workspace, yes=yes))
