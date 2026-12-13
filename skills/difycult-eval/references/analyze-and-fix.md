# Analyzing E2E failures and running the fix loop

## 1. Run `difycult eval workflow analyze`

After any failed `difycult eval workflow run`, inspect clustered failures before editing anything:

```bash
difycult eval workflow analyze -C <dir>
difycult eval workflow analyze -C <dir> --json
```

`eval workflow analyze` reads `report.json` and every `<case_id>.json` in the run directory, extracts `first_failing_node` (`title`, `node_id`, `node_type`, `status`, `error`, `inputs`, `outputs`), and clusters cases by root cause.

## 2. Root-cause triage matrix

| Cluster category | Meaning | Fix & handoff |
|---|---|---|
| `stale_published_app` | An `expect_nodes` node did not run — Dify is still executing an older published graph | Do **not** debug local code. Hand off to `difycult-deploy` to upload/import and **Publish** in Studio, then rerun `--case`. |
| `node_error` (Code) | A Python Code node raised an exception or omitted a declared output key | Copy `first_failing_node.inputs` into `tests/test_<module>.py` (`difycult-test`), reproduce locally with `difycult test run --node <module>`, fix `nodes/<module>.py` (`difycult-develop`). |
| `node_error` (LLM / HTTP / Tool) | Upstream API error, invalid JSON/schema, bad template variable, or wrong URL/header | For LLM nodes, edit `prompts/<slug>.prompt` and evaluate in isolation with `difycult-llm` (`difycult eval llm run` / `analyze`). For HTTP/Tool nodes, check `first_failing_node.error` and `.env` (`difycult-develop`). |
| `branch_mismatch` | `expect_nodes_absent` node executed | Inspect `if-else` / `question-classifier` conditions and edge `sourceHandle` in `template.yml` (`difycult-develop`). |
| `output_assertion_mismatch` | Nodes succeeded, but End output failed assertions | Check End `value_selector` wiring or Code/LLM logic. Rerun once to distinguish deterministic bugs from LLM flakiness. |
| `runner_or_api_error` | HTTP 401/403/404/5xx, missing Start variable, or upload failure | Check `.env` (`DIFY_BASE_URL`, `DIFY_WORKFLOW_API_KEY`) and Start input types. |

## 3. Iterative fix -> verify -> compare loop

1. **Reproduce locally first** (for Code node or DSL issues):
   - Add a regression test in `tests/test_<module>.py` (`difycult-test`) using the real `inputs` from `<case_id>.json`.
   - Fix `nodes/<module>.py` or `template.yml` (`difycult-develop`).
   - Run `difycult check -C <dir> --strict` until unit tests, lint, and build all pass.
2. **Ship updated DSL to Dify** (`difycult-deploy`):
   - If `Console API: ready`, upload with user confirmation and remind the user to click **Publish**.
   - If Console API is **not configured**, follow `difycult-deploy`'s `references/manual-studio-handoff.md` to guide the user through manual **Import DSL** and **Publish** in Studio, and wait for confirmation.
3. **Rerun targeted failing cases first**:
   ```bash
   difycult eval workflow run -C <dir> --case <failing_id>
   ```
4. **Verify no regressions across runs**:
   ```bash
   difycult eval workflow compare e2e/output/run_<before>/report.json e2e/output/run_<after>/report.json
   ```

## 4. Flakiness & bar discipline

- Never loosen or delete an assertion just to turn a failing case green.
- If a case fails once and passes on an immediate rerun with identical code/prompts, record it explicitly as **flaky** in `report.md` citing both `e2e/output/run_*` directories, and tighten prompt structure or rubric matchers if needed.
