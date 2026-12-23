# Analyzing workflow E2E failures and running the fix loop

## 1. Run `difycult e2e analyze`

After any failed `difycult e2e run`, inspect clustered failures before editing anything:

```bash
difycult e2e analyze -C <dir>
difycult e2e analyze -C <dir> --json
```

`e2e analyze` reads `report.json` and every `<case_id>.json` trace in the run directory, extracts `first_failing_node` (`title`, `node_id`, `node_type`, `status`, `error`, `inputs`, `outputs`), and clusters cases by root cause.

## 2. Root-cause triage & cross-skill routing

| Cluster category | Meaning | Fix & handoff |
|---|---|---|
| `mock_reply_error` | `--local` only: a model node ran without a usable reply | Add or correct the node's entry under `mocks` in `e2e/testcases.json` (`dataset-schema.md`), then rerun with `--local`. |
| `stale_published_app` | An `expect_nodes` node did not run — Dify is still executing an older published graph | Do **not** debug local code or prompts. Hand off to `difycult-deploy` to upload/import and **Publish** in Studio, then rerun `--case`. |
| `node_error` (Code) | A Python Code node raised an exception or omitted a declared output key | Copy `first_failing_node.inputs` into a new regression test in `tests/test_<module>.py` (`difycult-test`), reproduce locally with `difycult test run --node <module>`, fix `nodes/<module>.py` (`difycult-develop`). |
| `node_error` (LLM) | LLM upstream/provider error, invalid JSON schema, or bad variable selector | Copy `first_failing_node.inputs` into `llm_evals/eval_<slug>.yaml`, refine `prompts/<slug>.prompt` (`difycult-prompt`), and iterate offline/in isolation with `difycult-eval-llm` before redeploying. |
| `node_error` (HTTP / Tool) | Upstream API error, wrong URL/header, or missing secret | Inspect `first_failing_node.error`, URL template `{{#...#}}` refs, and `.env` (`difycult-develop`). |
| `branch_mismatch` | `expect_nodes_absent` node executed instead of intended branch | Inspect `first_failing_node` or upstream outputs in `<case_id>.json`, then fix `if-else` / `question-classifier` conditions and edge `sourceHandle` in `template.yml` (`difycult-develop`). |
| `output_assertion_mismatch` | Nodes succeeded, but End output failed assertions | Check End `value_selector` wiring or upstream Code formatting; if LLM output drifted semantically, add a regression case to `llm_evals/eval_<slug>.yaml` (`difycult-eval-llm`). Rerun once to confirm determinism vs flakiness. |
| `runner_or_api_error` | HTTP 401/403/404/5xx, missing Start variable, or file upload failure | Check `.env` (`DIFY_BASE_URL`, `DIFY_WORKFLOW_API_KEY`), file fixture paths in `e2e/input/`, and Start variable types. |

## 3. Iterative fix -> verify -> redeploy -> compare loop

1. **Reproduce & lock down locally first:**
   - **Code / graph bug:** Add a unit regression test in `tests/test_<module>.py` (`difycult-test`) using the real failing `inputs` from `<case_id>.json`, fix `nodes/<module>.py` or `template.yml` (`difycult-develop`), and run `difycult check -C <dir> --strict`.
   - **LLM node bug:** Add a regression case to `llm_evals/eval_<slug>.yaml` (`difycult-eval-llm`), refine `prompts/<slug>.prompt` (`difycult-prompt`), verify `difycult eval run` passes, then run `difycult check -C <dir> --strict`.
2. **Ship updated DSL to Dify (`difycult-deploy`):**
   - If `Console API: ready`, deploy with user confirmation and remind the user to click **Publish**.
   - If Console API is **not configured**, follow `difycult-deploy`'s `manual-studio-handoff.md` to guide the user through manual **Import DSL** and **Publish** in Studio, and wait for confirmation.
3. **Rerun targeted failing cases first:**
   ```bash
   difycult e2e run -C <dir> --case <failing_id>
   ```
4. **Confirm full-suite improvement with zero regressions:**
   ```bash
   difycult e2e run -C <dir>
   difycult e2e compare e2e/output/run_<before>/report.json e2e/output/run_<after>/report.json
   ```

## 4. Flakiness & bar discipline

- Never loosen or delete an E2E assertion just to turn a failing case green; only adjust assertions if the workflow spec itself intentionally changed.
