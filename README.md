# difycult

**difycult** is the Agent CLI for Dify workflows — giving both developers and coding agents (Antigravity, Claude Code, Codex, Gemini CLI) the commands and lifecycle skills to scaffold, develop, unit test, lint, evaluate, and sync Dify workflows as code.

---

## 1. Problems Solved & Key Features

While Dify's Web UI makes visual workflow authoring intuitive, maintaining workflows with complex Code nodes introduces several challenges:

- **Browser editor limitations**: Reviewing and maintaining Python code inside small browser editors or monolithic YAML exports is error-prone.
- **Lack of automated unit testing**: Validating Code node logic without local tests forces slow manual runs in Dify Studio.
- **Variable & signature drift**: Mismatches between YAML `variables`/`outputs` and Python `def main(...)` parameters or return keys cause runtime failures.
- **Poor Git & CI/CD ergonomics**: Large single-file DSL exports produce noisy diffs and are hard to gate with automated checks.

`difycult` brings a code-first, agent-ready workflow lifecycle to any directory:

| Feature                                 | Description                                                                                                                                                              |
| --------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **Bundled `difycult-*` skills** | Five lifecycle skills (`workflow`, `scaffold`, `develop`, `eval`, `deploy`) bundled in the CLI wheel and installable via `difycult setup` or `npx skills`. |
| **Code & DSL separation**         | Extract Code node implementations into standalone `.py` files referenced via `@file:` in `template.yml`.                                                           |
| **Static AST & lint checks**      | `lint` and `build` verify YAML `variables`/`outputs`, node/edge references, env vars, and `def main(...)` signatures/return keys.                              |
| **Local unit testing**            | Test each Code node as a pure Python function (`def main(...) -> dict`) with zero runtime dependency on `difycult`.                                                  |
| **E2E evaluation suite**          | Validate (`eval validate`), execute (`eval run`), and diff (`eval compare`) `e2e/testcases.json` against the Dify Workflow API.                                  |
| **Bidirectional Studio sync**     | Import/unpack `.yml`/`.yaml`/`.ifpkg` archives (`scaffold import` / `sync unpack`) and pull/upload/deploy via Console API (`sync` / `deploy`).             |

---

## 2. Installation

Requires Python 3.11+ and [`uv`](https://docs.astral.sh/uv/) (plus Node.js/`npx` if installing skills via `npx skills`).

### Quick Start (CLI + Skills)

```bash
# Install CLI and skills globally (falls back to bundled skills if npx is absent)
uvx --from git+https://github.com/ikudev/difycult.git difycult setup
```

Or install via the shell / PowerShell installers:

**macOS / Linux:**

```bash
curl -fsSL https://raw.githubusercontent.com/ikudev/difycult/main/install.sh | sh
```

Pass flags after `-s --` for non-interactive or customized runs:

```bash
curl -fsSL https://raw.githubusercontent.com/ikudev/difycult/main/install.sh | sh -s -- --cli-only
curl -fsSL https://raw.githubusercontent.com/ikudev/difycult/main/install.sh | sh -s -- --agent claude-code -y
```

**Windows (PowerShell):**

```powershell
irm https://raw.githubusercontent.com/ikudev/difycult/main/install.ps1 | iex
```

### Manual Install

```bash
# Install CLI globally from GitHub (isolated via uv)
uv tool install git+https://github.com/ikudev/difycult.git

# Or install only the agent skills
npx skills add ikudev/difycult
npx skills add ikudev/difycult --skill difycult-develop --agent claude-code
```

Generated workflow directories have **zero dependency** on `difycult` or `uv`—unit tests run with Python's built-in `unittest` (`difycult test run` or `python3 -m unittest discover -s tests`).

### Local Development Install (from this repository)

```bash
uv sync
uv run difycult --version
uv run difycult --help
```

---

## 3. Agent Skills

| Skill                 | What your coding agent learns                                                                                                          |
| --------------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| `difycult-workflow`      | Master lifecycle orchestrator: orient with `difycult info`, design `.difycult-spec.md`, coordinate stages, preserve code & secrets |
| `difycult-scaffold`      | Create blank workflows, import `.yml`/`.yaml`/`.ifpkg`, pull via Console API or guide manual Studio export |
| `difycult-develop`       | Author sandbox-safe Code nodes (`nodes/*.py`), `template.yml`, and `make_template.py` |
| `difycult-test`          | Generate (`test generate`), run (`test run`), evaluate quality/sandbox (`test evaluate`), and fix Code node unit tests |
| `difycult-prompt`        | Generate, author, extract (`llm extract`), and refine Google Dotprompt files (`prompts/<slug>.prompt`) |
| `difycult-eval-llm`      | Generate per-LLM-node `pydantic-evals` datasets (`eval llm generate`), run (`eval llm run`), analyze & fix failures, and compare runs |
| `difycult-eval-workflow` | Design `e2e/test_spec.md`, generate workflow cases/fixtures (`eval workflow generate`), validate, run, analyze & fix failures, and write `report.md` |
| `difycult-deploy`        | Run preflight (`deploy --dry-run`), upload via Console API or cooperate manually in Studio (Import DSL + Publish), and verify |

---

## 4. Workflow Structure

`difycult` operates directly on a single workflow directory (default: `.`, overridable via `-C`/`--dir <path>` or `$DIFYCULT_DIR`):

```text
my-dify-workflow/
├── .gitignore                             # Ignores .env, dist/*.yml|yaml|ifpkg, e2e/output/
├── .difycult-spec.md                      # Optional design spec created during workflow design
├── template.yml                           # Template DSL (Code nodes reference @file:nodes/...)
├── .env                                   # Workflow secrets & API keys (gitignored)
├── .env.example                           # Environment variable template
├── dist/                                  # Compiled and downloaded DSL/.ifpkg files (gitignored)
├── nodes/                                 # Standalone Code node implementations
│   ├── __init__.py                        # Plain package marker (no difycult dependency)
│   └── n1_main.py                         # Exposes def main(...) -> dict
├── tests/                                 # Standard Python unittest tests for each Code node
│   ├── __init__.py
│   └── test_n1_main.py
├── prompts/                               # Extracted LLM node Dotprompts (@file:prompts/<slug>.prompt)
│   └── l1_summarize.prompt
├── llm_evals/                             # Per-LLM-node pydantic-evals YAML suites & output/
│   ├── eval_l1_summarize.yaml
│   └── output/
└── e2e/                                   # E2E tests against the Dify Workflow API
    ├── test_spec.md                       # Optional Markdown test specification
    ├── testcases.json                     # E2E test case definitions
    ├── input/                             # Local input files (PDFs, images, etc.)
    ├── output/                            # Execution logs and report.json/report.md output
    └── run_e2e.py                         # Optional custom runner (uses built-in runner if omitted)
```

---

## 5. CLI Command Reference

Run commands with `difycult <command> [arguments] [options]`.

### Global Options

- `-V, --version`: Show the installed `difycult` version and exit.
- `-C, --dir <path>`: Target workflow directory (default: `$DIFYCULT_DIR` or current directory `.`).
- `--dist-dir <path>`: Output directory for compiled/downloaded files (default: `$DIFYCULT_DIST_DIR` or `<dir>/dist`).

### Commands

| Command                       | Category    | Usage & Key Options                                                                             | Description                                                                                                  |
| ----------------------------- | ----------- | ----------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| **`setup`**           | Setup       | `difycult setup [--workspace] [--agent <name>] [--skills-only \| --cli-only] [--dev]`          | Install CLI and bundled `difycult-*` skills to coding agents.                                              |
| **`update`**          | Setup       | `difycult update [--workspace] [-y]`                                                          | Reinstall/update `difycult-*` skills and upgrade CLI.                                                      |
| **`info`**            | Diagnostics | `difycult info [--json]`                                                                      | Show project metadata, authoring mode, API readiness, installed skills, and CLI version.                     |
| **`create`**          | Scaffold    | `difycult create [<dir>] [--from <file>] [--include-tools] [--dsl-version <ver>]`             | Initialize a blank `Start -> Code -> End` workflow (or scaffold from `.yml`/`.yaml`/`.ifpkg`).       |
| **`scaffold create`** | Scaffold    | `difycult scaffold create [<dir>] [--from <file>] [--include-tools] [--dsl-version <ver>]`    | Alias for `difycult create`.                                                                               |
| **`scaffold import`** | Scaffold    | `difycult scaffold import <file> [<dir>] [--include-tools]`                                   | Import an exported Dify DSL or `.ifpkg` archive into a workflow directory.                                 |
| **`scaffold unpack`** | Scaffold    | `difycult scaffold unpack [--file <path>] [--include-tools]`                                  | Extract Code nodes from `.yml`/`.yaml`/`.ifpkg` into `template.yml`, `nodes/*.py`, and test stubs. |
| **`test status`**     | Test        | `difycult test status [--json]`                                                               | Inspect Code nodes in `template.yml` and report unit test status (`tested`/`stub`/`missing`).        |
| **`test generate`**   | Test        | `difycult test generate [--node <name>] [--replace-stubs] [--force] [--dry-run]`              | Generate zero-dependency `unittest` files from `template.yml` contracts.                                 |
| **`test run`**        | Test        | `difycult test run [--node <name>] [unittest args...]`                                        | Run unit tests (`tests/`) for all or selected Code nodes.                                                  |
| **`test evaluate`**   | Test        | `difycult test evaluate [--node <name>] [--strict] [--json]`                                  | Run unit tests, audit test quality & Dify sandbox rules, and cluster failures for fixing.                  |
| **`llm status`**              | Prompt      | `difycult llm status [--json]`                                                                       | Inspect LLM nodes, Dotprompt extraction status, and `pydantic-evals` dataset readiness.              |
| **`llm extract`**             | Prompt      | `difycult llm extract [--node <name>] [--dry-run]`                                                   | Extract inline LLM prompts into Google Dotprompt files (`prompts/<slug>.prompt`).                  |
| **`eval llm generate`**       | Eval (LLM)  | `difycult eval llm generate [--node <name>] [--force] [--dry-run]`                                   | Generate starter `pydantic-evals` YAML datasets (`llm_evals/eval_<slug>.yaml`).                     |
| **`eval llm run`**            | Eval (LLM)  | `difycult eval llm run [--node <name>] [--model <m>] [--judge-model <m>] [--dry-run]`                | Run `pydantic-evals` for individual LLM nodes (with `--dry-run` placeholder validation).             |
| **`eval llm analyze`**        | Eval (LLM)  | `difycult eval llm analyze [<report_or_run_dir>] [--json]`                                           | Analyze an LLM eval run report and cluster failures for prompt fixing.                               |
| **`eval llm compare`**        | Eval (LLM)  | `difycult eval llm compare <baseline.json> <candidate.json> [--json]`                                | Compare two LLM eval `report.json` files for regressions and fixes.                                  |
| **`lint`**                    | Develop     | `difycult lint [--strict]`                                                                           | Statically check `template.yml`, `nodes/*.py`, and `prompts/*.prompt` refs, signatures, & secrets.   |
| **`build`**                   | Develop     | `difycult build [--inject-env \| --no-inject-env] [--out <path>]`                                    | Validate AST signatures/Dotprompts and inline them into a compiled DSL `.yml`.                       |
| **`check`**                   | Develop     | `difycult check [--strict] [--skip-lint] [--no-inject-env] [--out <path>]`                           | Run **`test` -> `lint` -> `build`** in sequence.                                                     |
| **`eval workflow generate`**  | Eval (E2E)  | `difycult eval workflow generate [--out <path>] [--merge] [--force] [--dry-run]`                     | Generate starter `e2e/testcases.json` cases and `e2e/input/` fixtures from `template.yml`.           |
| **`eval workflow validate`**  | Eval (E2E)  | `difycult eval workflow validate [--testcases <path>] [--case <id>]`                                 | Validate `e2e/testcases.json` and local input files offline without calling Dify.                    |
| **`eval workflow run`**       | Eval (E2E)  | `difycult eval workflow run [--case <id>] [--dry-run] [--timeout <s>]`                               | Run end-to-end workflow test cases against the Dify Workflow API and write to `e2e/output/`.         |
| **`eval workflow analyze`**   | Eval (E2E)  | `difycult eval workflow analyze [<report_or_run_dir>] [--json]`                                      | Analyze a workflow E2E run report, cluster failures by root cause, and surface failing nodes.        |
| **`eval workflow compare`**   | Eval (E2E)  | `difycult eval workflow compare <baseline.json> <candidate.json> [--json]`                           | Compare two workflow E2E `report.json` files for regressions, fixes, and pass-rate delta.            |
| **`sync pull`**       | Sync        | `difycult sync pull [--app-id <id>] [--format yaml\|ifpkg] [--file <path>] [--include-tools]`  | Download DSL or `.ifpkg` from Dify Console API and unpack into the workflow directory.                     |
| **`sync download`**   | Sync        | `difycult sync download [--app-id <id>] [--format yaml\|ifpkg] [--out <path>]`                 | Export workflow DSL or `.ifpkg` package from the Dify Console API.                                         |
| **`sync upload`**     | Sync        | `difycult sync upload [--file <path>] [--app-id <id>]`                                        | Import compiled DSL (`.yml`/`.yaml`) or `.ifpkg` package into Dify via the Console API.                |
| **`sync unpack`**     | Sync        | `difycult sync unpack [--file <path>] [--include-tools]`                                      | Unpack an exported DSL or `.ifpkg` into the workflow directory.                                            |
| **`deploy`**          | Deploy      | `difycult deploy [--dry-run] [--no-inject-env] [--skip-lint] [--file <path>] [--app-id <id>]` | Run **`test` -> `lint` -> `build` -> `upload`** (or stop before upload with `--dry-run`).    |

---

## 6. Basic Development Workflows

### Scenario A: Create a Blank Workflow or Import a Studio Export

```bash
# 1a. Initialize a blank Start -> Code -> End workflow in ./my-wf
difycult create ./my-wf

# 1b. Or import directly from an exported Dify Studio DSL (.yml/.yaml) or App Package (.ifpkg)
difycult scaffold import path/to/export.ifpkg ./my-wf

# 2. Inspect project state & API readiness
cd my-wf
difycult info
```

### Scenario B: Local Code Editing, Unit Testing & Verification

```bash
# 1. Inspect Code node test coverage and generate contract tests (upgrading any unpack stubs)
difycult test status
difycult test generate --replace-stubs

# 2. Edit nodes/*.py, tests/test_*.py, or template.yml and run/evaluate unit tests
difycult test run --node n1_main -v
difycult test evaluate --strict

# 3. Run unit tests, static lint, and DSL compilation together
difycult check --strict
```

### Scenario C: E2E Evaluation & Deployment

```bash
# 1. Generate starter E2E test cases & fixtures, then validate offline
difycult eval workflow generate
difycult eval workflow validate

# 2. Run targeted E2E cases against the published Dify app and analyze any failures
difycult eval workflow run --case N-01
difycult eval workflow analyze

# 3. Compare two E2E runs
difycult eval workflow compare e2e/output/run_a/report.json e2e/output/run_b/report.json

# 4. Run preflight locally, then deploy to Dify
difycult deploy --dry-run
difycult deploy
```
