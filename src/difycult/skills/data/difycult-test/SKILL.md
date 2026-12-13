---
name: difycult-test
description: >
  Generate, run, evaluate, and fix unit tests for Dify Code nodes (nodes/*.py).
  Covers coverage auditing (difycult test status), zero-dependency contract test
  generation (difycult test generate), targeted/full execution (difycult test run),
  test quality & Dify sandbox evaluation (difycult test evaluate), and root-cause
  fixing of failing Code nodes or unit tests.
metadata:
  author: difycult
  license: MIT
  version: "0.1.0"
  requires:
    bins:
      - difycult
    install: "uv tool install git+https://github.com/ikudev/difycult.git"
---

# Generate, run, evaluate, and fix Code node unit tests (`difycult test`)

Generated workflow directories have **zero dependency** on `difycult` — every `tests/test_<module>.py` uses Python's built-in `unittest` module and imports only `from nodes.<module> import main`.

## 1. Audit & Generate (`status` -> `generate`)

Check coverage across all `@file:` Code nodes in `template.yml`:

```bash
difycult test status -C <dir>                    # tested / stub / missing
difycult test generate -C <dir> --replace-stubs  # create missing + upgrade unpack stubs
difycult test generate -C <dir> --node n1_main   # target one node (module, id, or title)
```

Then read `references/generate-unit-tests.md` and `references/unit-test-patterns.md` to expand the generated contract baseline (`DECLARED_OUTPUTS`, `OUTPUT_TYPES`, `SAMPLE_INPUTS`, `EMPTY_INPUTS`) with real domain assertions, fenced LLM JSON cases, dict-vs-JSON-string `object` variants, boundary values, and scrubbed `tests/fixtures/` payloads.

## 2. Run (`difycult test run`)

```bash
difycult test run -C <dir>                    # full discovery across tests/test_*.py
difycult test run -C <dir> --node n1_main -v  # run one Code node's test module verbosely
```

Verify standalone execution (no `difycult` on `PYTHONPATH`):

```bash
python3 -m unittest discover -s tests -p "test_*.py" -t .
```

## 3. Evaluate (`difycult test evaluate`)

Evaluate both **test execution** and **test/sandbox quality**:

```bash
difycult test evaluate -C <dir>               # run + audit coverage, assertions & sandbox rules
difycult test evaluate -C <dir> --strict      # fail on any coverage, quality, or sandbox warning
difycult test evaluate -C <dir> --json        # machine-readable verdict, warnings & failure clusters
```

`evaluate` checks:
- **Pass/fail counts** across `tests/test_*.py` and classifies failures into actionable clusters.
- **Coverage status**: flags `missing` or `stub`-only Code nodes.
- **Test quality**: verifies keyword-argument calls (`main(arg=...)` so signature reorders fail loudly), output-key completeness checks (`set(out) == DECLARED_OUTPUTS`), and boundary/error-path coverage (`test_count >= 2`).
- **Dify sandbox rules**: flags disallowed imports (`requests`, `httpx`, `urllib`, `subprocess`, `threading`, `difycult`, sibling `nodes.*`), `os.environ` / `os.getenv`, and file `open()` inside `nodes/*.py`.

## 4. Fix (`references/evaluate-and-fix.md`)

When `difycult test evaluate` reports `FAIL` or `WARN`:

1. Read `references/evaluate-and-fix.md` and inspect `failure_clusters` + `warnings` first.
2. Triage whether the root cause lives in `nodes/<module>.py`, `template.yml` (`difycult-develop`), or outdated test expectations — **never weaken or delete assertions to hide a real bug**.
3. Fix the issue, rerun targeted tests (`difycult test run -C <dir> --node <module> -v`), then confirm the full gate passes cleanly:

```bash
difycult test evaluate -C <dir> --strict
difycult check -C <dir> --strict
```

## References

| File | Read when |
|---|---|
| `references/generate-unit-tests.md` | Generating contract tests with `difycult test generate` and expanding them with real cases & fixtures |
| `references/unit-test-patterns.md` | Writing behavior, fenced-JSON, error-path, fixture, or E2E regression tests for Code nodes |
| `references/evaluate-and-fix.md` | Interpreting `difycult test evaluate` warnings/clusters and running the unit-test fix loop |
