# Generating unit tests for Dify Code nodes

## 1. Generate contract-aware scaffolds

`difycult test generate` inspects `template.yml` (`variables` + `outputs`) and `nodes/*.py` (`def main(...)`) to emit standalone `unittest` files:

```bash
difycult test generate -C <dir> --dry-run          # preview files to create/replace
difycult test generate -C <dir>                    # create missing test_*.py only
difycult test generate -C <dir> --replace-stubs    # also upgrade unpack's test_callable stubs
difycult test generate -C <dir> --node <selector>  # match module, filename, node ID, or title
difycult test generate -C <dir> --force            # overwrite existing non-stub tests
```

Each generated file includes:
- `OUTPUT_TYPES` and `DECLARED_OUTPUTS` copied directly from `template.yml`;
- `SAMPLE_INPUTS` and `EMPTY_INPUTS` typed to match `variables`;
- `test_main_is_callable`;
- `test_contract_outputs_and_types` (asserts `set(out) == DECLARED_OUTPUTS` and every output's Dify type);
- `test_empty_inputs_preserve_output_keys` (catches missing keys on empty/early return paths).

## 2. Expand generated tests into high-signal suites

Contract tests prove the node will not crash with `"Output X is missing"` or wrong types, **not** that the business logic is right. Immediately expand each generated `tests/test_<module>.py` using `references/unit-test-patterns.md`:

1. **Realistic happy paths**: replace generic `"sample"` inputs with realistic domain inputs and assert exact parsed values or invariants.
2. **Every early return / branch**: test every `if` / `except` branch and assert both the error/status field AND `set(out) == DECLARED_OUTPUTS`.
3. **Upstream Dify payload quirks**:
   - LLM outputs wrapped in ` ```json ... ``` ` markdown fences or prose;
   - `object` inputs arriving either as Python `dict` or JSON-encoded `str`;
   - `file` inputs structured as Dify metadata dicts (`filename`, `extension`, `mime_type`, `transfer_method`, `url`/`remote_url`).
4. **Always call `main(**...)` with keyword arguments** so reordering `variables` in `template.yml` fails tests loudly.
5. **Store scrubbed fixtures in `tests/fixtures/`**: never commit real customer PII, API keys, or secrets.
