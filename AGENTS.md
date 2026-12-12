# AGENTS.md

Guide for coding agents working in the `difycult` CLI repository.

## What this repo is

`difycult` is a standalone Python CLI package (built with **Typer** + **PyYAML**, managed with **`uv`** and `uv_build`) for developing, testing, linting, and syncing Dify workflows as code, along with reusable agent skills (`skills/`) distributable via `npx skills` / npm (`package.json`).

All paths (`template.yml`, `nodes/`, `tests/`, `e2e/`, `dist/`, `.env`) are resolved dynamically relative to a single workflow directory (default: `.`, or `-C`/`--dir` / `--dist-dir` / `DIFYCULT_DIR` / `DIFYCULT_DIST_DIR`), never relative to the installed package location.

## Repository layout

```text
src/difycult/
  __init__.py               Package metadata and __version__
  __main__.py               `python -m difycult` entry point
  cli.py                    Typer CLI application and subcommands
  core/
    __init__.py
    config.py               Workflow-dir path resolution, .env loader, BlockDumper
    dify_api.py             Dify Console API client (export / import)
    e2e_runner.py           Built-in E2E Workflow API runner
    package.py              Dify DSL (.yml/.yaml) and App Package (.ifpkg) loader
    template_builder.py     Python DSL builder (`Graph`, factories, layout helpers)
  commands/
    __init__.py
    init.py                 `difycult init` blank or `--from` workflow scaffolding
    test.py                 `difycult test` unit test runner
    lint.py                 `difycult lint` static template & AST checks
    build.py                `difycult build` AST validation & DSL compilation
    check.py                `difycult check` (`test` -> `lint` -> `build`)
    e2e.py                  `difycult e2e` (custom `e2e/run_e2e.py` or built-in runner)
    unpack.py               `difycult unpack` DSL & `.ifpkg` scaffolding
    download.py             `difycult download` Console API export
    upload.py               `difycult upload` Console API import
    pull.py                 `difycult pull` (`download` -> `unpack`)
    deploy.py               `difycult deploy` / `push` (`test` -> `lint` -> `build` -> `upload`)
skills/                     Agent skills (`npx skills` / npm package `files`)
  dify-code-node/
  dify-dsl-edit/
  dify-e2e/
  dify-release/
  dify-test-design/
  dify-workflow-import/
tests/                      CLI & library unittest suite
.python-version             Pinned Python version for uv
pyproject.toml              Python package config (`src` layout, `uv_build`, console script `difycult`)
uv.lock                     Locked dependency graph managed by uv
package.json                npm / `npx skills` metadata for distributing `skills/`
```

## Setup & local verification

```bash
uv sync
uv run difycult --version
uv run python -m unittest discover -s tests -v
uv build --out-dir /tmp/difycult-dist
```

Runtime dependencies are `pyyaml>=6.0` and `typer>=0.12.0`. Keep `src/difycult/core/` free of Typer/Rich imports (stdlib + PyYAML only) so core modules and optional `make_template.py` generator scripts remain lightweight. Generated workflow directories themselves have no runtime dependency on `difycult`.

## Conventions

- **Use `uv` (`uv sync`, `uv run`, `uv add`, `uv build`) to manage Python projects, virtual environments, and dependencies** instead of raw `pip` or `python -m venv`.
- **Never commit user workflows, `.env`, or `dist/*.yml` to this repo.** Keep `main` and framework branches clean of client/project workflows.
- **Test CLI behavior in isolated temp directories** (via `tempfile.TemporaryDirectory`) so tests never rely on or pollute the repository root.
- **Validate both `uv run` (editable) and built wheel installs** when changing packaging, path resolution, or CLI commands.
- **Preserve `.env` precedence**: existing shell environment > `<workflow_dir>/.env` > CWD `.env`.
- **Ask the user before running** live Dify operations (`upload`, `deploy`, `push`, `pull`, `download`, or non-dry-run `e2e`) against real instances.
