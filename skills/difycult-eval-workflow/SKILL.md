---
name: difycult-eval-workflow
description: >
  Design test specifications (e2e/test_spec.md), generate workflow E2E test cases
  and scrubbed input fixtures (difycult e2e generate), validate offline
  (difycult e2e validate), run locally without Dify using mocked LLM replies
  (difycult e2e run --local), run evaluations against the live Dify
  Workflow API (difycult e2e run), analyze failures and drive the fix
  loop (difycult e2e analyze), compare runs (difycult e2e
  compare), and compile test reports.
metadata:
  author: difycult
  license: MIT
  version: "0.4.0"
  requires:
    bins:
      - difycult
    install: "uv tool install difycult"
---

# Evaluate a Dify app end-to-end (`difycult e2e`)

E2E tests run the **published** app via Dify's Service API:
- **Workflow (`workflow`)**: `POST /v1/workflows/run` (`inputs` -> `outputs` + `node_executions`).
- **Chatflow (`advanced-chat`), Chatbot (`chat`), Agent (`agent-chat`)**: `POST /v1/chat-messages` (single-turn `query` or multi-turn `turns` with automatic `conversation_id` chaining; `expect_tools` / `expect_tools_absent` for Agents).
- **Completion (`completion`)**: `POST /v1/completion-messages` (`inputs` -> `answer`).

Each live run spends LLM and API quota, so generate and validate offline first, target individual `--case` IDs while iterating, and ask the user before running a large suite.

## 1. Analyze app contract & design `e2e/test_spec.md`

Inspect `template.yml` (and `nodes/*.py` / `prompts/*.prompt`):

1. **App mode & inputs**: check `app.mode` (`workflow`, `advanced-chat`, `chat`, `agent-chat`, `completion`), `start` variables or `model_config.user_input_form` (`text-input`, `paragraph`, `number`, `select`, `file`, `file-list`), `required`, `max_length`, `options`, and `sys.query` / `sys.*` references.
2. **Outputs & tools**: inspect `end` outputs (workflows), `answer` nodes and `conversation_variables` / `assigner` nodes (Chatflows), `pre_prompt` / `answer` (Chatbot/Completion), or `model_config.agent_mode` tools & strategy (Agents).
3. **Branches & error paths**: inspect `if-else`, `question-classifier`, `error_strategy`, `iteration`/`loop`, and early returns in `nodes/*.py`.
4. **Side effects & env vars**: identify HTTP Request / external tool calls so test data avoids mutating production systems.

Write `e2e/test_spec.md` using `references/test-spec-template.md`, assigning 1-to-1 `case_id` prefixes (`N-` normal, `B-` boundary, `E-` error/branch, `F-` file). Present `e2e/test_spec.md`, required binary fixtures, and quota/side-effect risks to the user before generating large suites or calling the live API.

## 2. Generate `e2e/testcases.json`, create fixtures, & validate offline

Scaffold starter cases and `e2e/input/` fixtures directly from `template.yml`:

```bash
difycult e2e generate -C <dir>           # starter N-01/B-01/E-01/F-01 + sample fixtures
difycult e2e generate -C <dir> --merge   # append missing generated cases to existing file
```

Then read `references/generate-fixtures.md`, `references/dataset-schema.md`, and `references/testcases.example.json` to refine semantic inputs, branch coverage (`expect_nodes` / `expect_nodes_absent`), scrubbed `e2e/input/` files, and output matchers:

- **Deterministic outputs** (Code, Template, HTTP status): assert exact values, `in`, `type`, or strict bounds.
- **Nondeterministic LLM outputs**: assert structure, `exists`, `type`, numeric/length bounds, and key phrases — never exact prose.
- **Always list changed/added node titles in `expect_nodes`**: proves the published app in Dify includes your latest changes.

Validate locally (zero API calls, no key needed):

```bash
difycult e2e validate -C <dir>
```

### Run locally without Dify (`--local`)

When `difycult[graphon]` is installed, use `--local` after each edit to check wiring, branching, Code nodes, and templates. It runs `template.yml` in-process, so nothing needs to be deployed and no LLM quota is spent:

```bash
difycult e2e run -C <dir> --local
```

- Every LLM, question classifier, and parameter extractor node that runs needs a reply under `"mocks"` (`references/dataset-schema.md`). Mocks are ignored by live runs.
- Agent, tool, knowledge retrieval, document extractor, and human input nodes are not supported: the command stops and names them. Cases with file inputs are skipped.
- HTTP Request nodes send **real** requests. Ask the user first if the workflow has any that change data.
- A local pass does not test prompts or models, and Dify may run a different engine version. Still finish with a live run.
- If the extra is missing, ask the user before installing it (about 600 MB, Python 3.12 or 3.13): `uv tool install --python 3.13 "difycult[graphon]"`.

## 3. Run, analyze, and fix

Check `difycult info -C <dir>` to verify `Workflow API: ready` (`DIFY_BASE_URL` and `DIFY_WORKFLOW_API_KEY` in `.env`). If `Workflow API` is not configured, you can either ask the user for those keys, invoke `difycult-local-env` to spin up a local Docker Dify sandbox (with local LLM/mock and automatic `.env` wiring), or invoke `difycult-deploy` (`manual-studio-handoff.md`) to walk them through manual Studio **Run** tests.

Ask the user before running live E2E cases:

```bash
difycult e2e run -C <dir> --case N-01
difycult e2e run -C <dir>               # full suite (ask first if large)
```

Options forwarded to the runner: `--case <id>` (repeatable), `--timeout <s>` (default 600), `--testcases <path>`, `--user <id>`, `--dry-run`, `--local`. Exit codes: `0` all passed, `1` failed case, `2` setup error.

Analyze the latest (or specified) run automatically, cluster failures, and work the fix loop (`references/analyze-and-fix.md`):

```bash
difycult e2e analyze -C <dir>           # cluster latest e2e/output/run_* failures
difycult e2e analyze -C <dir> --json    # machine-readable clusters + first_failing_node
```

1. Triage each cluster (`mock_reply_error` (local only), `stale_published_app`, `node_error`, `tool_assertion_mismatch`, `branch_mismatch`, `output_assertion_mismatch`, `runner_or_api_error`).
2. For prompt or `tool_assertion_mismatch` failures on LLM/`model_config` apps, refine `prompts/<slug>.prompt` (`prompts/pre_prompt.prompt`) and test via `difycult eval run` (`difycult-eval-llm`). For Code/DSL fixes: add a unit regression test from `first_failing_node.inputs` (`difycult-test`), fix (`difycult-develop`), pass `difycult check --strict`, deploy & Publish (`difycult-deploy` — guiding the user manually if Console API is unconfigured), then rerun `--case`.
3. If `stale_published_app` appears, do not debug local code — hand off to `difycult-deploy` to upload/import and **Publish** in Studio.
4. Compare baseline vs candidate runs for regressions and fixes:

```bash
difycult e2e compare e2e/output/run_<a>/report.json e2e/output/run_<b>/report.json
```

## 4. Write `report.md`

Compile `e2e/output/run_<timestamp>/report.md` from `difycult check` output, `report.json`, `e2e analyze --json`, and `<case_id>.json` using `references/test-report-template.md`. Redact any tokens or sensitive values.

## References

| File | Read when |
|---|---|
| `references/generate-fixtures.md` | Generating `e2e/testcases.json` cases and scrubbed synthetic input data in `e2e/input/` |
| `references/analyze-and-fix.md` | Triaging `difycult e2e analyze` output, diagnosing failing nodes, and running the fix/rerun loop |
| `references/dataset-schema.md` | Writing `e2e/testcases.json` cases, `local_file` inputs, `expect_nodes`, or output matchers |
| `references/testcases.example.json` | Starting a new `e2e/testcases.json` |
| `references/test-spec-template.md` | Authoring `e2e/test_spec.md` |
| `references/test-report-template.md` | Compiling `e2e/output/run_<timestamp>/report.md` |
