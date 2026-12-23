"""`difycult setup` command — install CLI and bundled difycult skills."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Annotated, List, Optional

import typer

from difycult._cli_helpers import run_guarded
from difycult.setup._antigravity import link_skills_for_antigravity
from difycult.skills._bundle import get_bundled_skills_dir, is_skill_dir

PYPI_PACKAGE = "difycult"
DEFAULT_SKILLS_SOURCE = "ikudev/difycult"


def _skills_store_dir(*, workspace: bool, cwd: Optional[Path] = None, home: Optional[Path] = None) -> Path:
    base = (cwd or Path.cwd()) if workspace else (home or Path.home())
    return base / ".agents" / "skills"


def _build_skills_args(source: str, *, workspace: bool, agent: list[str]) -> list[str]:
    args = ["--yes", "skills", "add", source, "-y"]
    if "all" in agent:
        args.append("--all")
    else:
        for a in agent:
            args.extend(["--agent", a])
    if not workspace:
        args.append("-g")
    return args


def _copy_bundled_skills(bundled_dir: Path, dest_root: Path) -> int:
    dest_root.mkdir(parents=True, exist_ok=True)
    count = 0
    for skill in sorted(bundled_dir.iterdir(), key=lambda p: p.name):
        if not is_skill_dir(skill):
            continue
        target = dest_root / skill.name
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(skill, target)
        count += 1
    return count


def _run_captured(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    # npx and uv print UTF-8, which the default Windows code page cannot always decode.
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)


def _run_npx(args: list[str]) -> subprocess.CompletedProcess[str]:
    npx_bin = shutil.which("npx")
    if not npx_bin:
        raise FileNotFoundError("npx executable not found on PATH")
    return _run_captured([npx_bin, *args])


def _install_cli(*, dev: bool) -> bool:
    uv_bin = shutil.which("uv")
    if not uv_bin:
        typer.echo("  [WARN] 'uv' not found; install manually with: uv tool install " + PYPI_PACKAGE)
        return False

    if dev:
        cmd = [uv_bin, "tool", "install", "--upgrade", "--editable", str(Path.cwd())]
    else:
        cmd = [uv_bin, "tool", "install", "--upgrade", PYPI_PACKAGE]

    res = _run_captured(cmd)
    if res.returncode != 0:
        typer.echo("  [WARN] Could not install difycult CLI automatically.")
        if res.stderr.strip():
            for line in res.stderr.strip().splitlines():
                typer.echo(f"    {line}")
        typer.echo(f"  Install manually: uv tool install {PYPI_PACKAGE}")
        return False

    for line in res.stdout.strip().splitlines():
        typer.echo(f"  {line}")
    return True


def _install_skills(
    remote_source: str,
    *,
    workspace: bool,
    agent: list[str],
    allow_fallback: bool,
    cwd: Optional[Path] = None,
    home: Optional[Path] = None,
) -> tuple[bool, str]:
    """Install skills via npx skills, falling back to bundled dir and direct copy."""
    args = _build_skills_args(remote_source, workspace=workspace, agent=agent)
    try:
        res = _run_npx(args)
        if res.returncode == 0:
            if res.stdout.strip():
                for line in res.stdout.strip().splitlines():
                    typer.echo(f"  {line}")
            return True, f"npx skills add {remote_source}"
    except FileNotFoundError:
        pass

    if not allow_fallback:
        raise RuntimeError(f"Failed to install skills from '{remote_source}' via npx skills.")

    bundled_dir = get_bundled_skills_dir()
    if bundled_dir is None:
        raise RuntimeError("Bundled difycult skills directory is missing; cannot fall back.")

    # Fallback 1: npx skills add <bundled_dir>
    bundled_args = _build_skills_args(str(bundled_dir), workspace=workspace, agent=agent)
    try:
        res_bundled = _run_npx(bundled_args)
        if res_bundled.returncode == 0:
            if res_bundled.stdout.strip():
                for line in res_bundled.stdout.strip().splitlines():
                    typer.echo(f"  {line}")
            return True, "npx skills (bundled)"
    except FileNotFoundError:
        pass

    # Fallback 2: direct copy into canonical .agents/skills store
    dest_root = _skills_store_dir(workspace=workspace, cwd=cwd, home=home)
    count = _copy_bundled_skills(bundled_dir, dest_root)
    typer.echo(f"  [WARN] 'npx' unavailable or failed; copied {count} bundled skill(s) directly to {dest_root}")
    return count > 0, f"bundled copy ({dest_root})"


def run_setup(
    *,
    workspace: bool = False,
    agent: Optional[List[str]] = None,
    skills_only: bool = False,
    cli_only: bool = False,
    skills_source: Optional[str] = None,
    dev: bool = False,
    cwd: Optional[Path] = None,
    home: Optional[Path] = None,
) -> int:
    """Execute difycult setup (CLI installation + skill installation + Antigravity links)."""
    if cli_only and skills_only:
        raise ValueError("--cli-only and --skills-only cannot be used together.")

    agent_list = list(agent or [])
    scope = "workspace" if workspace else "global"
    step = 1

    cli_status = "Skipped (--skills-only)"
    if not skills_only:
        typer.echo(f"\n {step}. CLI Installation")
        typer.echo(" ───────────────────")
        ok_cli = _install_cli(dev=dev)
        cli_status = (
            "Installed (editable)" if (ok_cli and dev) else ("Installed" if ok_cli else "Not installed (see warning)")
        )
        step += 1

    skills_status = "Skipped (--cli-only)"
    if not cli_only:
        typer.echo(f"\n {step}. Skills Installation")
        typer.echo(" ──────────────────────")
        source = skills_source or DEFAULT_SKILLS_SOURCE
        _, method = _install_skills(
            source,
            workspace=workspace,
            agent=agent_list,
            allow_fallback=(skills_source is None),
            cwd=cwd,
            home=home,
        )
        skills_status = f"Installed via {method}"
        if not workspace:
            for line in link_skills_for_antigravity(home=home):
                typer.echo(f"  {line}")
        step += 1

    typer.echo(f"\n {step}. Summary")
    typer.echo(" ──────────")
    typer.echo(f"  CLI:    {cli_status}")
    typer.echo(f"  Skills: {skills_status}")
    typer.echo(f"  Scope:  {scope}")

    if not cli_only:
        workflow_skill = _skills_store_dir(workspace=workspace, cwd=cwd, home=home) / "difycult-workflow" / "SKILL.md"
        typer.echo(f"\n  Coding agent? Read {workflow_skill} now.")

    typer.secho("\n[SUCCESS] difycult setup complete.", fg=typer.colors.GREEN)
    return 0


def register_setup_command(app: typer.Typer) -> None:
    """Register `setup` command on the root Typer app."""

    @app.command("setup")
    def cmd_setup(
        workspace: Annotated[
            bool,
            typer.Option("--workspace", help="Install skills into ./.agents/skills instead of global ~/.agents/skills."),
        ] = False,
        agent: Annotated[
            Optional[List[str]],
            typer.Option("--agent", help="Target coding agent(s) passed to `npx skills add --agent` (repeatable)."),
        ] = None,
        skills_only: Annotated[
            bool,
            typer.Option("--skills-only", help="Install only agent skills (skip uv tool install)."),
        ] = False,
        cli_only: Annotated[
            bool,
            typer.Option("--cli-only", help="Install only the difycult CLI (skip skills)."),
        ] = False,
        skills_source: Annotated[
            Optional[str],
            typer.Option("--skills-source", help="Override source passed to `npx skills add`."),
        ] = None,
        dev: Annotated[
            bool,
            typer.Option("--dev", help="Install CLI in editable mode from the current directory."),
        ] = False,
    ) -> None:
        """Install the difycult CLI and bundled agent skills to detected coding agents."""
        run_guarded(
            lambda: run_setup(
                workspace=workspace,
                agent=agent,
                skills_only=skills_only,
                cli_only=cli_only,
                skills_source=skills_source,
                dev=dev,
            )
        )
