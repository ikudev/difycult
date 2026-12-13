# Evaluating and fixing Code node unit tests

## 1. Run `difycult test evaluate`

```bash
difycult test evaluate -C <dir>
difycult test evaluate -C <dir> --strict
difycult test evaluate -C <dir> --json
```

Use `--strict` before finishing any Code node task: it fails (`exit 1`) on **both** failing assertions and audit warnings (missing tests, `stub`-only tests, sandbox violations, positional-only `main()` calls, missing output-key completeness checks, or single-test files).

## 2. Fixing audit warnings

| Audit warning | How to fix |
|---|---|
| `Missing unit test file` | Run `difycult test generate -C <dir> --node <module>` and expand with behavior tests. |
| `Test file ... is only a stub` | Run `difycult test generate -C <dir> --replace-stubs --node <module>` and expand with behavior tests. |
| `Disallowed sandbox import` / `os.environ` / `open()` | Move network/HTTP calls into an HTTP Request node (`difycult-develop`), pass secrets via `[env, NAME]` inputs, and keep `nodes/<module>.py` stdlib-only and self-contained. |
| `calls main() positionally only` | Update `main(arg)` calls in `tests/test_<module>.py` to keyword form `main(arg=...)` or `main(**inputs)`. |
| `does not assert output key completeness` | Define `DECLARED_OUTPUTS = {...}` matching `template.yml` `outputs` and assert `self.assertEqual(set(out), DECLARED_OUTPUTS)` on every path. |
| `has only 1 test method` | Add at least one boundary or malformed/error-input test (`references/unit-test-patterns.md`). |

## 3. Triage matrix for test failures

| Cluster category | Likely root cause | Fix workflow |
|---|---|---|
| `import_or_syntax_error` | Syntax typo, missing import, or bad module name in `nodes/*.py` or `tests/test_*.py` | Fix syntax/import; ensure `nodes/*.py` only imports Python stdlib (`difycult-develop`). |
| `signature_mismatch` | `def main(...)` arguments out of sync with `template.yml` `variables` or test keyword args | Compare `nodes/<module>.py` `def main(...)` with `template.yml` `variables` (`difycult lint` checks this too); align both, then update test `SAMPLE_INPUTS`. |
| `contract_missing_output_key` | An early return or `except` block in `nodes/<module>.py` forgot one or more `outputs` keys | Define an `empty = {...}` base dict in `main()` and return `{**empty, ...}` on every error/early path. |
| `contract_type_mismatch` | Node returned `None` instead of `""`, `str` instead of `list`/`dict`, or `bool` for `number` | Fix return type in `nodes/<module>.py` or update `outputs.<key>.type` in `template.yml` (`difycult-develop`). |
| `runtime_exception` | Unhandled `JSONDecodeError`, `KeyError`, `IndexError`, `TypeError`, or `ValueError` on edge/empty inputs | Add defensive parsing (`_strip_fence`, `isinstance(..., dict)`, `.get(...)`, `try/except`) in `nodes/<module>.py`, returning all declared keys with an `error` message. |
| `assertion_failure` | Logic bug in `nodes/<module>.py` OR intentionally changed spec/contract | Fix logic in `nodes/<module>.py`. Only update a test assertion if the workflow specification (`template.yml` / `.difycult-spec.md`) intentionally changed — never weaken assertions to force green. |

## 4. Verification after fixing

```bash
difycult test run -C <dir> --node <module> -v
difycult test evaluate -C <dir> --strict
difycult check -C <dir> --strict
```

Both `test evaluate --strict` and `check --strict` must pass with `Verdict: PASS` and `0` errors before moving to `difycult-eval-workflow` or `difycult-deploy`.
