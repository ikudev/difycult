# Test Report: <workflow_name>

| Field | Value |
|---|---|
| Workflow | `<workflow_name>` |
| Commit | `<short_sha>` |
| Executed At | `<YYYY-MM-DDTHH:MM:SS>` |
| API Base | `<DIFY_BASE_URL>` |
| Run Directory | `e2e/output/run_<timestamp>/` |
| Verdict | `PASS` / `FAIL` / `PARTIAL` |

## Local Quality Gate (`difycult check`)

| Check | Result | Details |
|---|---|---|
| Unit Tests (`difycult test run`) | `PASS` / `FAIL` | `<N passed, M failed>` |
| Static Lint (`difycult lint`) | `PASS` / `FAIL` | `<E errors, W warnings>` |
| DSL Build (`difycult build`) | `PASS` / `FAIL` | `<output path or error>` |

## E2E Summary

| Total | Passed | Failed | Not Run | Pass Rate | Total Duration |
|---|---|---|---|---|---|
| `<N>` | `<P>` | `<F>` | `<S>` | `<P/N %>` | `<Xs>` |

## E2E Case Results

| Case ID | Category | Description | Result | Elapsed | Workflow Run ID | Notes |
|---|---|---|---|---|---|---|
| `N-01` | Normal | `<description>` | `PASS` / `FAIL` | `<Xs>` | `<workflow_run_id>` | `<notes>` |

## Failure & Flakiness Analysis

### `<case_id>` — `<description>`

- **Failed Assertions:** `<failures from <case_id>.json>`
- **First Failing Node:** `<title>` (`<node_id>`, `<node_type>`, status=`<status>`)
- **Root Cause:** `<stale published app / code bug / prompt issue / flaky LLM output (cite both run dirs)>`
- **Action:** `<recommended fix or rerun step>`

## Coverage Gaps & Follow-ups

- `<Spec cases not executed, missing fixtures, or remaining risks>`
