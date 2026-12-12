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

Requires Python 3.10+ and [`uv`](https://docs.astral.sh/uv/) (plus Node.js/`npx` if installing agent skills).

### Quick Install (CLI + Agent Skills)

**macOS / Linux:**

```bash
curl -fsSL https://raw.githubusercontent.com/ikudev/difycult/main/install.sh | sh
```

Pass flags after `-s --` to customize what is installed:

```bash
# Install only the CLI (skip skills), or install non-interactively for Claude Code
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

# Or run without a global install
uvx --from git+https://github.com/ikudev/difycult.git difycult --help

# Install all agent skills (or target a specific skill/agent)
npx skills add ikudev/difycult
npx skills add ikudev/difycult --skill dify-code-node --agent claude-code
```

Generated workflow directories have **zero dependency** on `difycult` or `uv`—unit tests run with Python's built-in `unittest` (`difycult test` or `python3 -m unittest discover -s tests`).

### Local Development Install (from this repository)

```bash
uv sync
uv run difycult --version
uv run difycult --help
```

---

## 3. Workflow Structure

`difycult` operates directly on a single workflow directory (default: `.`, overridable via `-C`/`--dir <path>` or `$DIFYCULT_DIR`):

```text
my-dify-workflow/
├── .gitignore                             # Ignores .env, dist/*.yml|yaml|ifpkg, e2e/output/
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
└── e2e/                                   # E2E tests against the Dify Workflow API
    ├── testcases.json                     # E2E test case definitions
    ├── input/                             # Local input files (PDFs, images, etc.)
    ├── output/                            # Execution logs and report.json output
    └── run_e2e.py                         # Optional custom runner (uses built-in runner if omitted)
```

---

## 4. CLI Command Reference

Run commands with `difycult <command> [arguments] [options]`.

### Global & Common Options

- `-V, --version`: Show the installed `difycult` version and exit.
- `-C, --dir <path>`: Target workflow directory (default: `$DIFYCULT_DIR` or current directory `.`).
- `--dist-dir <path>`: Output directory for compiled/downloaded files (default: `$DIFYCULT_DIST_DIR` or `<dir>/dist`).

### Commands

| Command | Category | Usage & Key Options | Description |
|---|---|---|---|
| **`init`** | Setup | `difycult init [<dir>] [--from <file>] [--include-tools] [--dsl-version <ver>]` | Initialize a blank `Start -> Code -> End` workflow directory (or import from `.yml`/`.yaml`/`.ifpkg`). |
| **`import`** | Import | `difycult import <file> [<dir>] [--include-tools]` | Import a Dify DSL (`.yml`/`.yaml`) or App Package (`.ifpkg`) into `<dir>` (or `./<derived_name>`). |
| **`test`** | Develop | `difycult test [unittest args...]` | Run unit tests (`tests/`) for the workflow. |
| **`lint`** | Validate | `difycult lint [--strict]` | Statically check `template.yml` and `nodes/*.py` references, signatures, return keys, and secrets. |
| **`build`** | Compile | `difycult build [--inject-env \| --no-inject-env] [--out <path>]` | Validate AST signatures and inline `nodes/*.py` into a compiled DSL `.yml`. |
| **`check`** | CI / QA | `difycult check [--strict] [--skip-lint] [--no-inject-env] [--out <path>]` | Run **`test` → `lint` → `build`** in sequence. |
| **`e2e`** | E2E | `difycult e2e [--case <id>] [--dry-run] [--timeout <s>]` | Run E2E test cases against the Dify Workflow API and write results to `e2e/output/`. |
| **`unpack`** | Import | `difycult unpack [--file <path>] [--include-tools]` | Extract Code nodes from an exported `.yml`/`.yaml` or `.ifpkg` into `template.yml`, `nodes/*.py`, and test stubs. |
| **`download`** | Sync | `difycult download [--app-id <id>] [--format yaml\|ifpkg] [--out <path>]` | Export workflow DSL or `.ifpkg` package from the Dify Console API. |
| **`upload`** | Sync | `difycult upload [--file <path>] [--app-id <id>]` | Import compiled DSL (`.yml`/`.yaml`) or `.ifpkg` package into Dify via the Console API. |
| **`pull`** | Sync | `difycult pull [--app-id <id>] [--format yaml\|ifpkg] [--file <path>] [--include-tools]` | Run **`download` → `unpack`** in sequence. |
| **`deploy`** / **`push`** | Release | `difycult deploy [--no-inject-env] [--skip-lint] [--file <path>] [--app-id <id>]` | Run **`test` → `lint` → `build` → `upload`** in sequence. |

---

## 5. Basic Development Workflows

### Scenario A: Create a Blank Workflow or Import a DSL / `.ifpkg`

```bash
# 1a. Initialize a blank Start -> Code -> End workflow in ./my-wf (or `.`)
difycult init ./my-wf

# 1b. Or initialize directly from an exported Dify Studio DSL (.yml/.yaml) or App Package (.ifpkg)
difycult init ./my-wf --from path/to/export.ifpkg
# (or shorthand: `difycult import path/to/export.ifpkg [./my-wf]`)

# 2. Fill in API keys and workflow environment variables in .env
cd my-wf
```

### Scenario B: Local Code Editing & Verification

```bash
# 1. Edit nodes/*.py, tests/test_*.py, or template.yml
# 2. Run unit tests, static lint, and DSL compilation together
difycult check
```

### Scenario C: E2E Testing & Deployment

```bash
# 1. Validate E2E test cases and local input files without calling Dify
difycult e2e --dry-run

# 2. Run targeted E2E cases against the published Dify app
difycult e2e --case N-01

# 3. Run test -> lint -> build -> upload to Dify
difycult deploy
```
