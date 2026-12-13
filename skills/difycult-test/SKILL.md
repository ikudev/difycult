---
name: difycult-test
description: >
  Audit unit test coverage, generate zero-dependency unittest suites from
  template.yml, write behavior/boundary/error-path tests for Dify Code nodes,
  and run targeted or full unit test suites. Use when creating unit tests for
  new or unpacked Code nodes, replacing test_callable stubs, turning E2E
  failures into local regression tests, or running difycult test.
metadata:
  author: difycult
  license: MIT
  version: "0.1.0"
  requires:
    bins:
      - difycult
    install: "uv tool install git+https://github.com/ikudev/difycult.git"
---

# Unit test Dify Code nodes (`difycult test`)

Generated workflow directories have **zero dependency** on `difycult` — every `tests/test_<module>.py` uses Python's built-in `unittest` module and imports only `from nodes.<module> import main`.

## 1. Audit coverage (`difycult test status`)

```bash
difycult test status -C <dir>           # or --json
```

Each `@file:` Code node in `template.yml` is reported as:
- `missing`: no `tests/test_<module>.py` file exists yet.
- `stub`: only the minimal `test_callable` stub emitted by `unpack` exists.
- `tested`: real `test_*` methods exist beyond `test_callable`.

## 2. Generate contract-aware suites (`difycult test generate`)

Generate tests directly from `template.yml` (`variables` + `outputs`) and `nodes/*.py`:

```bash
difycult test generate -C <dir>                    # create missing test files only
difycult test generate -C <dir> --replace-stubs    # also upgrade unpack's test_callable stubs
difycult test generate -C <dir> --node n1_main     # target one node (module, id, or title)
difycult test generate -C <dir> --dry-run          # preview without writing
```

Generated files assert:
- `callable(main)`
- `set(out) == DECLARED_OUTPUTS` and Dify output types (`OUTPUT_TYPES`) on `SAMPLE_INPUTS`
- `set(out) == DECLARED_OUTPUTS` on `EMPTY_INPUTS` (catching missing keys on empty/early paths)

Existing non-stub test files are never overwritten unless `--force` is passed.

## 3. Expand with real behavior & error-path tests

Generated contract tests are a starting baseline. Expand every `tests/test_<module>.py` to cover:

1. **Happy path** with realistic values matching downstream expectations.
2. **Every early return / error path**, asserting `set(out) == DECLARED_OUTPUTS` and the expected error message.
3. **Upstream input-shape variants**:
   - LLM `text` wrapped in ` ```json ... ``` ` fences or extra prose;
   - `object` inputs arriving either as `dict` or JSON `str`;
   - `file` inputs as metadata dicts copied from `e2e/output/run_*/<case>.json` (`node_executions`).
4. **Boundary cases**: empty lists, zero, `None`, missing optional keys.
5. **Keyword calls**: always call `main(**...)` or `main(arg=...)` so reordered YAML `variables` fail loudly.

Read `references/unit-test-patterns.md` for copy-ready patterns and fixture conventions (`tests/fixtures/`).

## 4. Run unit tests (`difycult test run`)

```bash
difycult test run -C <dir>                    # full discovery across tests/test_*.py
difycult test run -C <dir> --node n1_main -v  # run one Code node's test module verbosely
difycult check -C <dir> --strict              # run unit tests + static lint + DSL build
```

Verify standalone execution (no `difycult` on `PYTHONPATH`):

```bash
python3 -m unittest discover -s tests -p "test_*.py" -t .
```

## References

| File | Read when |
|---|---|
| `references/unit-test-patterns.md` | Writing behavior, fenced-JSON, error-path, fixture, or E2E regression tests for Code nodes |
