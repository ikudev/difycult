---
name: difycult-eval
description: >
  Design test specifications (e2e/test_spec.md), write and validate E2E test
  cases (e2e/testcases.json), run evaluations against the live Dify Workflow
  API (difycult eval run), compare run reports (difycult eval compare), debug
  node executions, and compile test reports.
metadata:
  author: difycult
  license: MIT
  version: "0.1.0"
  requires:
    bins:
      - difycult
    install: "uv tool install git+https://github.com/ikudev/difycult.git"
---

# Evaluate a Dify workflow (`difycult eval`)

E2E tests run the **published** version of the workflow via `POST /v1/workflows/run`. Each live run spends LLM and API quota, so validate offline first, target individual `--case` IDs while iterating, and ask the user before running a large suite.

## 1. Analyze workflow contract & design `e2e/test_spec.md`

Inspect `template.yml` and `nodes/*.py` end-to-end:

1. **Start inputs (`type: start`)**: variable names, types (`text-input`, `paragraph`, `number`, `select`, `file`, `file-list`), `required`, `max_length`, `options`, `allowed_file_types`, and `sys.*` references.
2. **End outputs (`type: end`)**: inspect every `end` node (including error branches) and trace each `value_selector`.
3. **Branches & error paths**: inspect `if-else`, `question-classifier`, `error_strategy`, `iteration`/`loop`, and early returns in `nodes/*.py`.
4. **Side effects & env vars**: identify HTTP Request / external tool calls so test data avoids mutating production systems.

Write `e2e/test_spec.md` using `references/test-spec-template.md`, assigning 1-to-1 `case_id` prefixes:
- `N-`: Normal / happy paths
- `B-`: Boundary values
- `E-`: Error & branch paths
- `F-`: File inputs

Present `e2e/test_spec.md`, required binary fixtures, and quota/side-effect risks to the user before generating large suites or calling the live API.

## 2. Generate `e2e/testcases.json` & validate offline

Read `references/dataset-schema.md` and `references/testcases.example.json` for the JSON schema, `local_file` uploads from `e2e/input/`, `expect_nodes` / `expect_nodes_absent`, and matcher operators.

- **Deterministic outputs** (Code, Template, HTTP status): assert exact values, `in`, `type`, or strict bounds.
- **Nondeterministic LLM outputs**: assert structure, `exists`, `type`, numeric/length bounds, and key phrases — never exact prose.
- **Always list changed/added node titles in `expect_nodes`**: this proves the published app in Dify includes your latest changes.

Validate locally (zero API calls, no key needed):

```bash
difycult eval validate -C <dir>
```

## 3. Run, debug, and compare

Check `difycult info -C <dir>` to verify `Workflow API: ready` (`DIFY_BASE_URL` and `DIFY_WORKFLOW_API_KEY` in `.env`). Ask the user before running live E2E cases:

```bash
difycult eval run -C <dir> --case N-01
difycult eval run -C <dir>               # full suite (ask first if large)
```

Options forwarded to the runner: `--case <id>` (repeatable), `--timeout <s>` (default 600), `--testcases <path>`, `--user <id>`, `--dry-run`. Exit codes: `0` all passed, `1` failed case, `2` setup error.

Results are written to `e2e/output/run_<timestamp>/report.json` and `<case_id>.json`:

1. Read `failures` first, then inspect `node_executions` in `<case_id>.json` for the first non-succeeded or wrong-output node.
2. Copy that node's `inputs` into a unit test fixture in `tests/` (`difycult-test`), fix, run `difycult test run -C <dir> --node <module>`, and rerun the single E2E case.
3. If an `expect_nodes` entry "did not run", the published app is stale — hand off to `difycult-deploy` to upload and remind the user to **Publish** in Studio.
4. Compare two runs for regressions or fixes:

```bash
difycult eval compare e2e/output/run_<a>/report.json e2e/output/run_<b>/report.json
```

## 4. Write `report.md`

Compile `e2e/output/run_<timestamp>/report.md` from `difycult check` output, `report.json`, and `<case_id>.json` using `references/test-report-template.md`. Redact any tokens or sensitive values.

## References

| File | Read when |
|---|---|
| `references/dataset-schema.md` | Writing `e2e/testcases.json` cases, `local_file` inputs, `expect_nodes`, or output matchers |
| `references/testcases.example.json` | Starting a new `e2e/testcases.json` |
| `references/test-spec-template.md` | Authoring `e2e/test_spec.md` |
| `references/test-report-template.md` | Compiling `e2e/output/run_<timestamp>/report.md` |
