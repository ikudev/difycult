# difycult

**difycult** is a standalone CLI toolkit for developing, statically validating, unit testing, E2E testing, compiling, and syncing Dify workflows as code.

---

## 1. Problems Solved & Key Features

While Dify's Web UI makes visual workflow authoring intuitive, maintaining workflows with complex Code nodes introduces several challenges:
- **Browser editor limitations**: Reviewing and maintaining Python code inside small browser editors or monolithic YAML exports is error-prone.
- **Lack of automated unit testing**: Validating Code node logic without local tests forces slow manual runs in Dify Studio.
- **Variable & signature drift**: Mismatches between YAML `variables`/`outputs` and Python `def main(...)` parameters or return keys cause runtime failures.
- **Poor Git & CI/CD ergonomics**: Large single-file DSL exports produce noisy diffs and are hard to gate with automated checks.

`difycult` brings a code-first workflow to any project directory:

| Feature | Description |
|---|---|
| **Code & DSL separation** | Extract Code node implementations into standalone `.py` files referenced via `@file:` in `template.yml`. |
| **Static AST & lint checks** | `lint` and `build` verify YAML `variables`/`outputs`, node/edge references, env vars, and `def main(...)` signatures/return keys. |
| **Local unit testing** | Test each Code node as a pure Python function (`def main(...) -> dict`) without calling external APIs or Dify infrastructure. |
| **Built-in E2E runner** | Execute `e2e/testcases.json` against the Dify Workflow API (`streaming` mode, file uploads, retries) with JSON reports. |
| **Bidirectional sync** | Unpack exported DSL files into local workspaces (`unpack`) and upload/deploy compiled DSLs back to Dify (`upload` / `deploy`). |

---

## 2. Installation

Requires Python 3.10+ and [`uv`](https://docs.astral.sh/uv/).

### Global / Project Install (Recommended: `uv`)

```bash
# Install globally so `difycult` is available across all projects
uv tool install difycult

# Or run without a global install
uvx difycult --help

# Or add as a dev dependency inside a uv-managed workflow project
uv add --dev difycult
uv run difycult --help
```

*(Alternative installers: `pipx install difycult` or `pip install difycult`.)*

### Local Development Install (from this repository)

```bash
uv sync
uv run difycult --version
uv run difycult --help
```

### Agent Skills Installation (`npx skills`)

This repository ships reusable coding-agent skills under `skills/` (with `package.json` metadata for npm / `npx skills` distribution):

```bash
# Install all skills from GitHub
npx skills add ikudev/difycult

# Install a specific skill for a specific agent
npx skills add ikudev/difycult --skill dify-code-node --agent claude-code
```

---

## 3. Workspace Structure

`difycult` resolves `./workflows` and `./dist` dynamically relative to your **current working directory** (configurable via `-w`/`--dist-dir` or environment variables):

```text
my-dify-project/
├── .env                                   # Shared project environment variables (optional, gitignored)
├── dist/                                  # Compiled and downloaded DSL files (*.yml, gitignored)
└── workflows/                             # Workflows root directory (default: ./workflows)
    └── <workflow_name>/                   # Per-workflow package
        ├── template.yml                   # Template DSL (Code nodes reference @file:nodes/...)
        ├── .env                           # Workflow-specific secrets & API keys (gitignored)
        ├── .env.example                   # Environment variable template
        ├── nodes/                         # Standalone Code node implementations
        │   ├── <node_a>.py                # Exposes def main(...) -> dict
        │   └── <node_b>.py
        ├── tests/                         # Unit tests for each Code node
        │   ├── run_unit_tests.py          # Optional test runner (falls back to unittest discover)
        │   └── test_<node_a>.py
        └── e2e/                           # E2E tests against the Dify Workflow API
            ├── testcases.json             # E2E test case definitions
            ├── input/                     # Local input files (PDFs, images, etc.)
            ├── output/                    # Execution logs and report.json output
            └── run_e2e.py                 # Optional custom runner (uses built-in runner if omitted)
```

---

## 4. CLI Command Reference

Run commands with `difycult <command> [arguments] [options]`.

### Global & Common Options

- `-V, --version`: Show the installed `difycult` version and exit.
- `-w, --workflows-dir <path>`: Workflows root directory (default: `$DIFYCULT_WORKFLOWS_DIR` or `./workflows`).
- `--dist-dir <path>`: Output directory for compiled/downloaded DSL files (default: `$DIFYCULT_DIST_DIR` or `./dist`).

### Commands

| Command | Category | Usage & Key Options | Description |
|---|---|---|---|
| **`init`** | Setup | `difycult init [<workflow>]` | Initialize `workflows/`, `dist/`, and `.gitignore` (and scaffold `<workflow>` if provided). |
| **`list`** / **`ls`** | Inspect | `difycult list` | Display discovered workflows, authoring mode (`studio`/`generated`), Code node count, and E2E status. |
| **`test`** | Develop | `difycult test <workflow> [unittest args...]` | Run unit tests (`tests/`) for the target workflow. |
| **`lint`** | Validate | `difycult lint <workflow> [--strict]` | Statically check `template.yml` and `nodes/*.py` references, signatures, return keys, and secrets. |
| **`build`** | Compile | `difycult build <workflow> [--inject-env \| --no-inject-env] [--out <path>]` | Validate AST signatures and inline `nodes/*.py` into a compiled DSL `.yml`. |
| **`check`** | CI / QA | `difycult check <workflow> [--strict] [--skip-lint] [--no-inject-env] [--out <path>]` | Run **`test` → `lint` → `build`** in sequence. |
| **`e2e`** | E2E | `difycult e2e <workflow> [--case <id>] [--dry-run] [--timeout <s>]` | Run E2E test cases against the Dify Workflow API and write results to `e2e/output/`. |
| **`unpack`** | Import | `difycult unpack <workflow> [--file <path>]` | Extract Code nodes from an exported `.yml` into `template.yml`, `nodes/*.py`, and test stubs. |
| **`download`** | Sync | `difycult download <workflow> [--app-id <id>] [--out <path>]` | Export workflow DSL from the Dify Console API. |
| **`upload`** | Sync | `difycult upload <workflow> [--file <path>] [--app-id <id>]` | Import compiled DSL into Dify via the Console API. |
| **`pull`** | Sync | `difycult pull <workflow> [--app-id <id>] [--file <path>]` | Run **`download` → `unpack`** in sequence. |
| **`deploy`** / **`push`** | Release | `difycult deploy <workflow> [--no-inject-env] [--skip-lint] [--file <path>] [--app-id <id>]` | Run **`test` → `lint` → `build` → `upload`** in sequence. |

---

## 5. Basic Development Workflows

### Scenario A: Initialize a Workspace & Import an Existing DSL

```bash
# 1. Initialize workspace directories (workflows/, dist/, .gitignore)
difycult init

# 2. Unpack an exported Dify Studio DSL (or use `difycult pull`)
difycult unpack <workflow_name> --file path/to/export.yml

# 3. Fill in API keys and workflow environment variables in:
#    workflows/<workflow_name>/.env
```

### Scenario B: Local Code Editing & Verification

```bash
# 1. Edit nodes/*.py, tests/test_*.py, or template.yml
# 2. Run unit tests, static lint, and DSL compilation together
difycult check <workflow_name>
```

### Scenario C: E2E Testing & Deployment

```bash
# 1. Validate E2E test cases and local input files without calling Dify
difycult e2e <workflow_name> --dry-run

# 2. Run targeted E2E cases against the published Dify app
difycult e2e <workflow_name> --case N-01

# 3. Run test -> lint -> build -> upload to Dify
difycult deploy <workflow_name>
```
