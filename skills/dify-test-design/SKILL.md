---
name: dify-test-design
description: Analyze a difycult workflow (template.yml and nodes/*.py) to write an E2E test specification (Markdown, HTML, or Excel), generate runnable test cases (e2e/testcases.json) and input fixtures (e2e/input/), and compile a test report (Markdown, HTML, or Excel) from difycult check and difycult e2e results. Use whenever designing tests from workflow inputs/outputs/branches, creating test specifications, generating testcases.json, or writing a test report.
---

# Design workflow tests, test cases, and reports

Design E2E tests directly from the workflow's graph and Code nodes (`template.yml` + `nodes/*.py`), then summarize `difycult check` and `difycult e2e` results in a structured report. Use the `dify-e2e` skill for running and debugging `difycult e2e`.

## Artifacts and formats

| Artifact | Default (Markdown) | HTML | Excel (`.xlsx`) | Git status |
|---|---|---|---|---|
| **Test specification** | `e2e/test_spec.md` | `e2e/test_spec.html` | `e2e/test_spec.xlsx` | Committed |
| **Runnable test cases** | `e2e/testcases.json` + `e2e/input/*` *(JSON only)* | `e2e/testcases.json` + `e2e/input/*` | `e2e/testcases.json` + `e2e/input/*` | Committed |
| **Test report** | `e2e/output/run_<timestamp>/report.md` | `e2e/output/run_<timestamp>/report.html` | `e2e/output/run_<timestamp>/report.xlsx` | Gitignored *(copy out to share/commit)* |

- **Format selection:** Default to **Markdown** unless the user asks for **HTML**, **Excel**, or multiple formats.
- **Test cases stay JSON:** Always write runnable cases to `e2e/testcases.json` regardless of the spec or report format.
- **Language:** Write prose in the user's language (the bundled templates are structural baselines in English).

## 1. Analyze the workflow (`template.yml` + `nodes/*.py`)

Before writing any cases, inspect the workflow contract end to end:

1. **Start inputs (`type: start`)**:
   - Read `data.variables`: `variable`, `type` (`text-input`, `paragraph`, `number`, `select`, `file`, `file-list`, etc.), `required`, `max_length`, `options`, `allowed_file_types`, `allowed_file_extensions`, and defaults.
   - Search `template.yml` for `sys.files` or `{{#sys.` references to see whether system file or context inputs are required.
2. **End outputs (`type: end`)**:
   - Inspect **every** `end` node (workflows can have multiple End nodes for success and error branches).
   - List each output's `variable`, `value_type`, and trace its `value_selector` back to its producer (Code node `outputs`, LLM `text` / `structured_output`, HTTP Request `body` / `status_code`, Template `output`, etc.).
3. **Branches and error paths**:
   - Inspect `if-else` nodes (`cases` / `conditions`), `question-classifier` nodes (`classes`), node `error_strategy` (`fail-branch` / `default-value`), and `iteration` / `loop` containers.
   - Read `nodes/*.py` for early returns, error keys (`error`, `status`), JSON-parsing fallbacks, and boundary handling.
4. **Side effects and environment variables**:
   - Check HTTP Request nodes, external tool nodes, and `environment_variables` (`env.*`) so tests avoid mutating production external systems or exposing secrets.

## 2. Write the test specification (`e2e/test_spec.{md,html,xlsx}`)

Assign every case a unique `case_id` with a category prefix for 1-to-1 traceability across the test specification, `e2e/testcases.json`, and the test report:

- **`N-`** Normal / happy paths: primary workflow flows and each meaningful `select` option or input mode.
- **`B-`** Boundary values: empty optional inputs, `max_length` limits, zero / min / max numbers, empty / single-item / large arrays.
- **`E-`** Error and branch paths: missing or invalid inputs, every `if-else` / `question-classifier` / `fail-branch` path, malformed upstream payloads, and error End nodes.
- **`F-`** File inputs: each supported file type (`document`, `image`, `audio`, `video`, `custom`), `file-list` arrays, and empty or edge files where applicable.

For each case in the matrix, specify:
- inputs and fixture file names (`e2e/input/...`);
- expected End node, run `status` (`succeeded` or `failed`), and output assertions;
- expected node execution (`expect_nodes` / `expect_nodes_absent`) using **exact** node `title` strings from `template.yml`.

### Rendering by format

- **Markdown (`e2e/test_spec.md`)**: Base on `templates/test_spec.md` in this skill folder.
- **HTML (`e2e/test_spec.html`)**: Base on `templates/test_spec.html`. Fill placeholders directly in a single self-contained file (no external CDN/JS) and escape HTML entities (`&`, `<`, `>`, `"`) in dynamic values.
- **Excel (`e2e/test_spec.xlsx`)**: Populate a temporary JSON file matching `templates/test_spec.excel.json`, then render with:

  ```bash
  uv run --with openpyxl python <skill_dir>/scripts/render_excel.py spec --input <spec.json> --out e2e/test_spec.xlsx
  ```

  Remove the temporary intermediate JSON file after generating the workbook (or store it in a scratch directory outside the workflow repo). If the user supplies their own custom `.xlsx` template, fill it via `openpyxl.load_workbook()` preserving its existing sheets and styling instead of replacing its layout.

**Review checkpoint:** Present the test specification, any required input files, and any external side-effect or LLM quota risks to the user before generating large suites or running live E2E tests.

## 3. Generate runnable test cases (`e2e/testcases.json` + `e2e/input/`)

Map every `case_id` from the test specification 1-to-1 into `e2e/testcases.json`. See the `dify-e2e` skill and `dify-e2e/templates/testcases.example.json` for the runner schema and matcher operators (`eq`, `ne`, `in`, `contains`, `not_contains`, `regex`, `gt`, `gte`, `lt`, `lte`, `len`, `len_gte`, `len_lte`, `type`, `exists`, plus dotted paths with automatic JSON-string parsing).

### Matcher guidelines

- **Deterministic outputs** (Code, Template, Start pass-through, HTTP status): assert exact values, `in`, `type`, or strict numeric/length bounds.
- **Nondeterministic LLM outputs**: assert structure, key presence (`exists`), types (`type`), length/numeric bounds (`len_gte`, `len_lte`, `gte`, `lte`), enumerations (`in`), and key phrases (`contains`, `not_contains`, `regex`) — never exact prose.
- **Branch & version coverage**: include `expect_nodes` and `expect_nodes_absent` on branch/error cases (and name newly added or changed nodes) to verify branch routing and catch stale published apps.

### Fixtures and validation

- Create small, fictional, scrubbed sample files under `e2e/input/` when straightforward (e.g., plain text, JSON, CSV, minimal Markdown). Ask the user to supply domain-specific binary files (e.g., PDFs, images, audio) rather than fabricating complex binaries.
- Never commit PII, real customer data, or API keys in `e2e/input/` or `e2e/testcases.json`.
- Validate locally before finishing or running live tests:

```bash
difycult e2e --dry-run
```

Fix any missing input file paths, duplicate `case_id` values, or missing required Start variables reported by `--dry-run`.

## 4. Generate the test report (`e2e/output/run_<timestamp>/report.{md,html,xlsx}`)

Never execute live `difycult e2e` without user confirmation (`dify-e2e` skill).

### Collect evidence

1. **Local quality gate**: run `difycult check` (unit tests, static lint, DSL build) and `git rev-parse --short HEAD`.
2. **Suite summary**: read `e2e/output/run_<timestamp>/report.json` (`workflow`, `base_url`, `executed_at`, `passed`, `total`, `results`).
3. **Per-case details**: read each `e2e/output/run_<timestamp>/<case_id>.json` (`workflow_run_id`, `status`, `elapsed_time`, `failures`, `outputs`, `node_executions`).

### Report contents

Include in every format:
- **Execution metadata & verdict**: workflow name, commit hash, timestamp, `base_url`, run directory, and overall verdict (`PASS`, `FAIL`, or `PARTIAL` when only a subset of spec cases ran).
- **Local quality gate**: `difycult check` summary (unit test count/result, lint errors/warnings, build result).
- **E2E summary & case results**: totals (total, passed, failed, not run, pass rate, total duration) and one row per case linking `case_id`, result, elapsed time, and `workflow_run_id`.
- **Failure & flakiness analysis**: for every failing or flaky case, record failed assertions, the first failing or unexpected node in `node_executions`, likely root cause (e.g., stale published app if `expect_nodes` did not run, Code/prompt bug, or flaky LLM output citing both run directories), and recommended next action.
- **Coverage gaps & follow-ups**: spec cases not executed (`--case` subset or missing fixtures) and open risks.

### Rendering by format

- **Markdown (`report.md`)**: Base on `templates/test_report.md`.
- **HTML (`report.html`)**: Base on `templates/test_report.html`. Fill placeholders directly in a single self-contained file and escape HTML entities in dynamic values.
- **Excel (`report.xlsx`)**: Populate a temporary JSON file matching `templates/test_report.excel.json`, then render with:

  ```bash
  uv run --with openpyxl python <skill_dir>/scripts/render_excel.py report --input <report.json> --out e2e/output/run_<timestamp>/report.xlsx
  ```

  Remove the temporary intermediate JSON file after generating the workbook (or store it in a scratch directory outside the workflow repo). If the user supplies their own custom `.xlsx` template, fill it via `openpyxl.load_workbook()` preserving its existing sheets and styling.

Redact any secrets, tokens, or sensitive values from quoted outputs. If the user asks for a committed or shareable report, copy the generated report file to the path they specify.
