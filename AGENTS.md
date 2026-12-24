# AGENTS.md

Guide for coding agents working in the `difycult` CLI repository.

## What this repo is

`difycult` is the Agent CLI for Dify workflows — a standalone Python CLI package (built with **Typer** + **PyYAML**, managed with **`uv`** and `uv_build`) for scaffolding, developing, testing, linting, evaluating, and syncing Dify workflows as code, along with bundled lifecycle agent skills (`src/difycult/skills/data/`, mirrored to `skills/`) distributable via `difycult setup`, `npx skills` / npm (`package.json`), and agent plugin manifests (`plugin.json`, `.claude-plugin/plugin.json`, `gemini-extension.json`).

All workflow paths (`template.yml`, `nodes/`, `tests/`, `e2e/`, `dist/`, `.env`) are resolved dynamically relative to a single workflow directory (default: `.`, or `-C`/`--dir` / `--dist-dir` / `DIFYCULT_DIR` / `DIFYCULT_DIST_DIR`), never relative to the installed package location.

## Repository layout

```text
src/difycult/
  __init__.py               Package metadata and __version__
  __main__.py               `python -m difycult` entry point
  cli.py                    Typer root CLI application and subcommand/group registration
  _cli_helpers.py           Shared Typer options (-C/--dir, --dist-dir), directory resolution, run_guarded
  _skills_check.py          Local difycult-* skill discovery and version-drift warning
  core/
    __init__.py
    config.py               Workflow-dir path resolution, .env loader, BlockDumper
    dify_api.py             Dify Console API client (export / import)
    e2e_runner.py           Built-in E2E Workflow API runner
    package.py              Dify DSL (.yml/.yaml) and App/Roster Agent Package (.ifpkg) loader & builder
    skill_package.py        Dify Agent Skill (`SKILL.md` + `.zip`) parser, validator, packer, & unpacker
    template_builder.py     Python DSL builder (`Graph`, factories, layout helpers)
  setup/
    __init__.py
    _antigravity.py         Mirror global canonical skills into ~/.gemini/{config,antigravity-cli}/skills
    cmd_setup.py            `difycult setup` (CLI + skills install with bundled fallback)
    cmd_update.py           `difycult update` (refresh skills + upgrade CLI)
  info/
    __init__.py
    cmd_info.py             `difycult info` (CLI, project, authoring mode, env readiness, skills)
  scaffold/
    __init__.py
    create.py               `create_workflow` blank or `--from` workflow scaffolding
    unpack.py               `unpack_dsl` DSL & `.ifpkg` extraction
    cmd_scaffold.py         `difycult create` and `difycult scaffold` (`create`, `import`, `unpack`)
  dev/
    __init__.py
    lint.py                 `difycult lint` static template & AST checks
    secrets.py              Hard-coded key and un-ignored `.env` file detection (used by `lint`, `create`, `unpack`)
    build.py                `difycult build` AST validation & DSL compilation
    check.py                `difycult check` (`test` -> `lint` -> `build`)
    cmd_dev.py              Typer command registration for `lint`, `build`, `check`
  test/
    __init__.py
    runner.py               Code node inspection, `test status`, and `test run`
    generator.py            Zero-dependency Code node `unittest` generator (`test generate`)
    evaluator.py            Unit test execution, quality/sandbox audit, and failure triage (`test evaluate`)
    cmd_test.py             `difycult test` (`run`, `generate`, `status`, `evaluate`)
  llm/
    __init__.py
    dotprompt.py            Google Dotprompt (.prompt) parser, extractor & Dify compiler (`dotpromptz`)
    prompts.py              LLM & Agent node inspection, `prompts/<slug>.prompt` extraction & rendering
    agent_eval.py           Agent node evals: tool definitions, tool mocks / live MCP, `ToolCalls` evaluators
    generator.py            Native `pydantic-evals` YAML dataset generator (`eval generate`)
    runner.py               `pydantic-evals` runner, `ValidJsonSchemaEvaluator`, and `eval compare`
    analyzer.py             LLM eval failure clustering and triage (`eval analyze`)
    cmd_llm.py              `difycult eval` (`status`, `extract`, `generate`, `run`, `analyze`, `compare`)
  agent_skills/
    __init__.py
    manager.py              Dify Agent Skill discovery, scaffolding (`skill create`), validation & packing
    evaluators.py           `SkillActivated` evaluator for progressive-disclosure activation & ref reads
    runtime.py              Progressive-disclosure skill catalog & `activate_skill` / `read_skill_file` tools
    generator.py            Skill eval dataset generator (`skill eval generate`)
    runner.py               Skill eval runner (`skill eval run`, `--without-skill`) & `compare`
    analyzer.py             Skill failure clustering (`skill eval analyze`)
    cmd_skill.py            `difycult skill` (`status`, `list`, `create`, `validate`, `pack`, `eval`)
  eval/
    __init__.py
    runner.py               `run_e2e_tests` and `compare_reports`
    local_runner.py         In-process graphon backend with mocked LLM replies (`e2e run --local`)
    generator.py            Starter E2E case and fixture generator (`e2e generate`)
    analyzer.py             E2E failure clustering and root-cause triage (`e2e analyze`)
    cmd_eval.py             `difycult e2e` (`generate`, `validate`, `run`, `analyze`, `compare`)
  sync/
    __init__.py
    download.py             Console API export
    upload.py               Console API import
    pull.py                 `download` -> `unpack`
    cmd_sync.py             `difycult sync` (`pull`, `download`, `upload`, `unpack`)
  deploy/
    __init__.py
    deploy.py               `deploy_workflow` (`test` -> `lint` -> `build` -> `upload` / `--dry-run`)
    cmd_deploy.py           `difycult deploy`
  skills/
    __init__.py
    _bundle.py              Bundled skill locator (`SKILL_BUNDLE_DIR`)
    data/                   Canonical bundled `difycult-*` skills (mirrored to top-level `skills/`)
      difycult-workflow/
      difycult-scaffold/
      difycult-develop/
      difycult-test/
      difycult-prompt/
      difycult-skill/
      difycult-eval-llm/
      difycult-eval-workflow/
      difycult-deploy/
      difycult-local-env/
skills/                     Top-level mirror of `src/difycult/skills/data/` for `npx skills` / npm
tests/                      CLI & library unittest suite
plugin.json                 Agent Plugin manifest
.claude-plugin/plugin.json  Claude Code plugin manifest
gemini-extension.json       Gemini CLI extension manifest
.github/workflows/publish.yml  PyPI release workflow (runs when a GitHub Release is published)
.github/workflows/test.yml  Test suite on Linux, Windows, and macOS (runs on every pull request)
.python-version             Pinned Python version for uv
pyproject.toml              Python package config (`src` layout, `uv_build`, console script `difycult`)
uv.lock                     Locked dependency graph managed by uv
package.json                npm / `npx skills` metadata for distributing `skills/`
```

## Setup & local verification

```bash
uv sync
uv run difycult --version
uv run python -m unittest discover -s tests -v   # add `uv sync --extra graphon` first to include the `--local` tests
uv build --out-dir /tmp/difycult-dist
```

Runtime dependencies are `pyyaml>=6.0`, `typer>=0.12.0`, `dotpromptz>=1.0.1`, and `pydantic-evals>=1.0.0` (with optional provider extras `openai`, `google`, `anthropic`, `all-llm`, and `graphon` for `e2e run --local`). Import graphon only in `src/difycult/eval/local_runner.py`, and import that module only for a local run. Keep `src/difycult/core/` free of Typer/Rich/dotpromptz/pydantic-evals imports (stdlib + PyYAML only) so core modules and optional `make_template.py` generator scripts remain lightweight. Generated workflow directories themselves have no runtime dependency on `difycult`.

## Releasing

Publishing a GitHub Release runs `.github/workflows/publish.yml`, which tests, builds, and uploads the package to PyPI through Trusted Publishing (no API token).

1. Bump every synchronized version (see Conventions), run `uv lock`, and merge to `main`.
2. Create a GitHub Release from `main` tagged `v<version>`. The workflow fails before uploading if the tag and package version differ.

PyPI never accepts the same version twice, so fix a bad release with a new version.

## Conventions

- **Use `uv` (`uv sync`, `uv run`, `uv add`, `uv build`) to manage Python projects, virtual environments, and dependencies** instead of raw `pip` or `python -m venv`.
- **Keep `src/difycult/skills/data/` and `skills/` identical** whenever editing skills (enforced by `tests/test_setup_and_skills.py`).
- **Keep version numbers synchronized** across `src/difycult/__init__.py`, `pyproject.toml`, `package.json`, `plugin.json`, `.claude-plugin/plugin.json`, `gemini-extension.json`, and every `SKILL.md` `metadata.version`.
- **Never commit user workflows, `.env`, or `dist/*.yml` to this repo.** Keep `main` and framework branches clean of client/project workflows.
- **Test CLI behavior in isolated temp directories** (via `tempfile.TemporaryDirectory`) so tests never rely on or pollute the repository root.
- **Validate both `uv run` (editable) and built wheel installs** when changing packaging, path resolution, bundled skills, or CLI commands.
- **Preserve `.env` precedence**: existing shell environment > `<workflow_dir>/.env` > CWD `.env`.
- **Ask the user before running** live Dify or LLM quota operations (`deploy` without `--dry-run`, `sync upload`, `sync pull`, `sync download`, live `e2e run` without `--local`, or live `eval run`).
