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
| **Bundled `difycult-*` skills** | Ten lifecycle skills (`workflow`, `scaffold`, `develop`, `test`, `prompt`, `skill`, `eval-llm`, `eval-workflow`, `deploy`, `local-env`) bundled in the CLI wheel and installable via `difycult setup` or `npx skills`. |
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
uvx difycult setup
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
# Install the CLI globally from PyPI (isolated via uv; `pipx install difycult` also works)
uv tool install difycult

# Add an LLM provider for `difycult eval run` (openai, google, anthropic, or all-llm)
uv tool install "difycult[openai]"

# Add the graphon engine for `difycult e2e run --local` (Python 3.12 or 3.13, about 600 MB)
uv tool install --python 3.13 "difycult[graphon]"

# Or install the unreleased version from GitHub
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
| `difycult-prompt`        | Generate, author, extract (`eval extract`), and refine Google Dotprompt files (`prompts/<slug>.prompt`) for LLM and Agent nodes |
| `difycult-skill`         | Author, validate (`skill validate`), pack (`skill pack`), and run progressive-disclosure evals (`skill eval`) for Dify Agent Skills (`SKILL.md`) |
| `difycult-eval-llm`      | Generate per-LLM/Agent-node `pydantic-evals` datasets (`eval generate`), run (`eval run`, with tool mocks for Agent nodes), analyze & fix failures, and compare runs |
| `difycult-eval-workflow` | Design `e2e/test_spec.md`, generate workflow cases/fixtures (`e2e generate`), validate, run, analyze & fix failures, and write `report.md` |
| `difycult-deploy`        | Run preflight (`deploy --dry-run`), upload via Console API or cooperate manually in Studio (Import DSL + Publish), and verify |
| `difycult-local-env`     | Provision and bootstrap a localhost-only Dify Community Docker stack with local LLM/mock and headless `.env` wiring |

---

## 4. Workflow Structure

`difycult` operates directly on a single workflow directory (default: `.`, overridable via `-C`/`--dir <path>` or `$DIFYCULT_DIR`):

```text
my-dify-workflow/
├── .gitignore                             # Ignores .env*, dist/*.yml|yaml|ifpkg, e2e/output/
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
├── prompts/                               # Extracted LLM/Agent node Dotprompts (@file:prompts/<slug>.prompt)
│   ├── l1_summarize.prompt
│   └── a1_support_agent.prompt            # Agent node instruction + query
├── skills/                                # Extracted or authored Dify Agent Skills (@dir:skills/...)
│   └── sample-skill/
│       ├── SKILL.md
│       └── references/
├── skill_evals/                           # Progressive-disclosure behavioral eval suites for Agent Skills
│   ├── eval_sample_skill.yaml
│   └── output/
├── llm_evals/                             # Per-LLM/Agent-node pydantic-evals YAML suites & output/
│   ├── eval_l1_summarize.yaml
│   ├── eval_a1_support_agent.yaml
│   ├── tools_a1_support_agent.yaml        # Agent node tool mocks (and optional MCP servers)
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
| **`create`**          | Scaffold    | `difycult create [<dir>] [--mode workflow\|chatflow\|chatbot\|agent\|agent-v2\|completion] [--from <file>]` | Initialize a blank Workflow, Chatflow, Chatbot, Agent, Roster Agent (V2), or Completion app, or scaffold from DSL/ifpkg. |
| **`scaffold create`** | Scaffold    | `difycult scaffold create [<dir>] [--mode workflow\|chatflow\|chatbot\|agent\|agent-v2\|completion]` | Alias for `difycult create`.                                                                               |
| **`scaffold import`** | Scaffold    | `difycult scaffold import <file> [<dir>] [--include-tools]`                                   | Import an exported Dify DSL or `.ifpkg` archive into a workflow directory.                                 |
| **`scaffold unpack`** | Scaffold    | `difycult scaffold unpack [--file <path>] [--include-tools]`                                  | Extract Code nodes from `.yml`/`.yaml`/`.ifpkg` into `template.yml`, `nodes/*.py`, and test stubs. |
| **`test status`**     | Test        | `difycult test status [--json]`                                                               | Inspect Code nodes in `template.yml` and report unit test status (`tested`/`stub`/`missing`).        |
| **`test generate`**   | Test        | `difycult test generate [--node <name>] [--replace-stubs] [--force] [--dry-run]`              | Generate zero-dependency `unittest` files from `template.yml` contracts.                                 |
| **`test run`**        | Test        | `difycult test run [--node <name>] [unittest args...]`                                        | Run unit tests (`tests/`) for all or selected Code nodes.                                                  |
| **`test evaluate`**   | Test        | `difycult test evaluate [--node <name>] [--strict] [--json]`                                  | Run unit tests, audit test quality & Dify sandbox rules, and cluster failures for fixing.                  |
| **`eval status`**             | Eval (LLM)  | `difycult eval status [--json]`                                                                      | Inspect LLM and Agent nodes, Dotprompt extraction status, and `pydantic-evals` dataset readiness.    |
| **`eval extract`**            | Eval (LLM)  | `difycult eval extract [--node <name>] [--dry-run]`                                                  | Extract inline LLM prompts and Agent instructions into Dotprompt files (`prompts/<slug>.prompt`).  |
| **`eval generate`**           | Eval (LLM)  | `difycult eval generate [--node <name>] [--force] [--dry-run]`                                       | Generate starter `pydantic-evals` YAML datasets (`llm_evals/eval_<slug>.yaml`, plus Agent tool mocks). |
| **`eval run`**                | Eval (LLM)  | `difycult eval run [--node <name>] [--model <m>] [--judge-model <m>] [--dry-run] [--live-tools]`     | Run `pydantic-evals` for individual LLM/Agent nodes (Agent tools mocked unless `--live-tools`).      |
| **`eval analyze`**            | Eval (LLM)  | `difycult eval analyze [<report_or_run_dir>] [--json]`                                               | Analyze an LLM eval run report and cluster failures for prompt fixing.                               |
| **`eval compare`**            | Eval (LLM)  | `difycult eval compare <baseline.json> <candidate.json> [--json]`                                    | Compare two LLM eval `report.json` files for regressions and fixes.                                  |
| **`skill status`**            | Skill       | `difycult skill status [--json]` (alias: `skill list`)                                               | List Dify Agent Skills, validation status, and eval readiness.                                       |
| **`skill create`**            | Skill       | `difycult skill create <name> [--agent <a>] [--description <d>] [--with-references\|--with-scripts]` | Scaffold a Dify-compliant Agent Skill (`SKILL.md`) and wire it into `template.yml`.                  |
| **`skill validate`**          | Skill       | `difycult skill validate [--path <dir>] [--strict] [--json]`                                         | Check Dify `SkillPackageService` compliance, references, scripts, and sibling overlap.               |
| **`skill pack`**              | Skill       | `difycult skill pack [<name>] [--path <dir>] [--out <path.zip>]`                                     | Pack a skill directory into a Dify-normalized `.zip` archive.                                        |
| **`skill eval generate`**     | Eval (Skill)| `difycult skill eval generate [--skill <s>] [--agent <a>] [--force]`                                 | Generate trigger, negative-trigger, execution/ref, and disambiguation skill eval suites.             |
| **`skill eval run`**          | Eval (Skill)| `difycult skill eval run [--skill <s>] [--without-skill] [--dry-run] [--model <m>]`                  | Run progressive-disclosure behavioral evals for Agent Skills (with `--without-skill` A/B baseline). |
| **`skill eval analyze`**      | Eval (Skill)| `difycult skill eval analyze [<report_or_run_dir>] [--json]`                                         | Cluster skill eval failures (under/over-trigger, routing, unread refs, procedure).                   |
| **`skill eval compare`**      | Eval (Skill)| `difycult skill eval compare <baseline.json> <candidate.json> [--json]`                              | Compare two skill eval `report.json` files (pass rate, trigger Precision & Recall deltas).           |
| **`lint`**                    | Develop     | `difycult lint [--strict]`                                                                           | Statically check `template.yml`, `nodes/*.py`, `prompts/*.prompt`, and `skills/*` refs & schemas, and warn about likely hard-coded keys and `.env` files Git doesn't ignore. |
| **`build`**                   | Develop     | `difycult build [--format auto\|yaml\|ifpkg] [--inject-env \| --no-inject-env] [--out <path>]`       | Compile template, Code nodes, Dotprompts, and Agent skills into `dist/<name>.yml` or `.ifpkg`.      |
| **`check`**                   | Develop     | `difycult check [--strict] [--skip-lint] [--no-inject-env] [--out <path>]`                           | Run **`test` -> `lint` -> `build`** in sequence.                                                     |
| **`e2e generate`**            | E2E (WF)    | `difycult e2e generate [--out <path>] [--merge] [--force] [--dry-run]`                              | Generate starter `e2e/testcases.json` cases and `e2e/input/` fixtures from `template.yml`.           |
| **`e2e validate`**            | E2E (WF)    | `difycult e2e validate [--testcases <path>] [--case <id>]`                                          | Validate `e2e/testcases.json` and local input files offline without calling Dify.                    |
| **`e2e run`**                 | E2E (WF)    | `difycult e2e run [--local] [--case <id>] [--dry-run] [--timeout <s>]`                              | Run end-to-end workflow test cases against the Dify Workflow API, or in-process with `--local`, and write to `e2e/output/`. |
| **`e2e analyze`**             | E2E (WF)    | `difycult e2e analyze [<report_or_run_dir>] [--json]`                                               | Analyze a workflow E2E run report, cluster failures by root cause, and surface failing nodes.        |
| **`e2e compare`**             | E2E (WF)    | `difycult e2e compare <baseline.json> <candidate.json> [--json]`                                    | Compare two workflow E2E `report.json` files for regressions, fixes, and pass-rate delta.            |
| **`sync pull`**       | Sync        | `difycult sync pull [--app-id <id>] [--format yaml\|ifpkg] [--file <path>] [--include-tools]`  | Download DSL or `.ifpkg` from Dify Console API and unpack into the workflow directory.                     |
| **`sync download`**   | Sync        | `difycult sync download [--app-id <id>] [--format yaml\|ifpkg] [--out <path>]`                 | Export workflow DSL or `.ifpkg` package from the Dify Console API.                                         |
| **`sync upload`**     | Sync        | `difycult sync upload [--file <path>] [--app-id <id>] [--allow-empty <NAME>]`                                        | Import compiled DSL (`.yml`/`.yaml`) or `.ifpkg` package into Dify via the Console API.                |
| **`sync unpack`**     | Sync        | `difycult sync unpack [--file <path>] [--include-tools]`                                      | Unpack an exported DSL or `.ifpkg` into the workflow directory.                                            |
| **`deploy`**          | Deploy      | `difycult deploy [--dry-run] [--no-inject-env] [--allow-empty <NAME>] [--skip-lint] [--file <path>] [--app-id <id>]` | Run **`test` -> `lint` -> `build` -> `upload`** (or stop before upload with `--dry-run`). Stops if an environment variable has no value, unless `--allow-empty` names it. |

---

## 6. Basic Development Workflows

### Scenario A: Create a Blank Workflow or Import a Studio Export

```bash
# 1a. Initialize a blank Workflow (or --mode chatflow | chatbot | agent | completion)
difycult create ./my-wf
difycult create ./my-chat --mode chatflow
difycult create ./my-bot --mode chatbot
difycult create ./my-agent --mode agent
difycult create ./my-comp --mode completion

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
difycult e2e generate
difycult e2e validate

# 2. Check wiring, branching, and Code nodes without Dify (mocked LLM replies, needs difycult[graphon])
difycult e2e run --local

# 3. Run targeted E2E cases against the published Dify app and analyze any failures
difycult e2e run --case N-01
difycult e2e analyze

# 4. Compare two E2E runs
difycult e2e compare e2e/output/run_a/report.json e2e/output/run_b/report.json

# 5. Run preflight locally, then deploy to Dify
difycult deploy --dry-run
difycult deploy
```
