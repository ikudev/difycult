---
name: dify-e2e
description: Set up, write and run E2E tests for a difycult workflow against the live Dify Workflow API (e2e/testcases.json), and read the results to debug node behaviour. Use when adding test cases, verifying a deployed change, or investigating what a node actually received/returned in Dify.
---

# E2E tests against the live Workflow API

E2E runs the **published** version of the app through `POST /v1/workflows/run`. Each run spends real LLM and API quota on a shared instance, so run targeted cases (`--case`) while iterating, and ask the user before running a large suite.

## Set up (once per workflow)

`difycult e2e` includes a built-in E2E runner, so you only need `e2e/testcases.json` (which `difycult init` and `difycult unpack` create automatically). Only add a custom `e2e/run_e2e.py` if a workflow genuinely needs custom reporting or execution behavior; when present, `difycult e2e` runs that script instead of the built-in runner.

The built-in runner uses only the standard library and:

- streams the run, so there is no gateway timeout on long runs;
- uploads `local_file` inputs first;
- retries 502/503/504 responses;
- records every node's inputs and outputs.

`.env` needs two keys; ask the user for both:

- `DIFY_BASE_URL`: the Service API base, including `/v1`, e.g. `https://api.dify.ai/v1` or `https://<host>/v1`.
- `DIFY_WORKFLOW_API_KEY`: the app's key (`app-...`) from its API Access page. It differs per app.

## testcases.json

See `templates/testcases.example.json` in this skill folder for a complete starter file. To design a Markdown, HTML, or Excel test specification (`e2e/test_spec.{md,html,xlsx}`), derive cases from `template.yml`, or write a Markdown, HTML, or Excel test report, use the `dify-test-design` skill.

```json
{"workflow": "<wf>", "cases": [
  {"case_id": "N-01", "description": "...",
   "inputs": {"query": "text", "doc": {"type": "document", "transfer_method": "local_file", "local_path": "a.pdf"}},
   "expected": {"status": "succeeded", "outputs": {"result.items": {"len_gte": 1}, "score": {"gte": 0.5}}},
   "expect_nodes": ["Parse response"], "expect_nodes_absent": ["Fallback"]}
]}
```

- **`inputs`** use the Start node's variable names. For a `local_file` input, give a `local_path` relative to `e2e/input/` and the runner uploads it. A list of such dicts becomes an `array[file]` input. `type` is `document`, `image`, `audio`, `video` or `custom`.
- **`expected.status`** defaults to `succeeded`. Use `failed` for cases that should fail.
- **`expected.outputs`** maps a dotted path into the End outputs to a matcher:
  - Indexes such as `items.0.name` work.
  - String outputs that hold JSON are parsed automatically on the way down.
  - A plain value means equality.
  - A dict matcher can combine `eq`, `ne`, `in`, `contains`, `not_contains`, `regex`, `gt`, `gte`, `lt`, `lte`, `len`, `len_gte`, `len_lte`, `type` and `exists`.
- **`expect_nodes`** lists node titles that must have run and succeeded. **Always name the node you just added or changed.** It is the only proof that the published app is the new version.
- **`expect_nodes_absent`** lists node titles that must *not* run (branch coverage).
- **Case ids:** use a prefix per category, e.g. `N-` for normal, `E-` for error or edge cases, `F-` for files. Put the human intent in `description`.

**LLM output is nondeterministic.** Assert structure, types, ranges, enumerations and key phrases, not exact prose. If a case fails once and passes on a rerun, report it as flaky with both run directories; don't loosen the assertion silently.

## Run

```bash
difycult e2e --dry-run          # checks cases + input files; no API calls, no key needed
difycult e2e --case N-01        # repeat --case to run several
difycult e2e                    # whole suite (ask first if large)
```

Options: `--timeout <s>` (default 600) and `--testcases <path>`.

**Exit codes:**

- `0`: all cases passed;
- `1`: some failed;
- `2`: a setup error (no key, unknown case id, empty suite).

**Results** go to `e2e/output/run_<timestamp>/`:

- `report.json`: the summary.
- `<case_id>.json`: `failures`, `outputs`, `workflow_run_id`, and `node_executions` (each node's title, status, error, elapsed time, and inputs/outputs trimmed to 4,000 characters).

## Debug with the results

1. Read `failures` first. Then, in `node_executions`, find the first node whose status isn't `succeeded` or whose outputs look wrong.
2. That node's `inputs` are exactly what Dify passed it. Turn them into a unit-test fixture, reproduce with `difycult test`, fix, and rerun the single case.
3. If a node in `expect_nodes` "did not run", the published app is stale. Ask the user to import the latest `dist/<name>.yml` and **Publish**; don't debug the code.
4. A `workflow_run_id` is useful to the user: they can open that run in Studio's logs.

## Hygiene

- `e2e/output/` is gitignored.
- Inputs in `e2e/input/` are committed, so use fictional or scrubbed data only, and keep files small.
- Never put API keys in `testcases.json`.
