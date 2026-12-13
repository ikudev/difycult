# Unit test patterns for Dify Code nodes

## 1. Contract & error-path baseline

Keep `DECLARED_OUTPUTS` synchronized with the node's `outputs` block in `template.yml`, and verify every branch returns the complete key set:

```python
"""Unit tests for Parse response (nodes/parse_response.py)."""
import json
import unittest
from pathlib import Path

from nodes.parse_response import main

DECLARED_OUTPUTS = {"items", "count", "error"}


class Test_parse_response(unittest.TestCase):
    def test_happy_path(self):
        out = main(raw='{"items": [{"id": 1}]}')
        self.assertEqual(set(out), DECLARED_OUTPUTS)
        self.assertEqual(out["count"], 1)
        self.assertEqual(out["error"], "")

    def test_fenced_llm_json(self):
        out = main(raw='Here is the JSON:\n```json\n{"items": [{"id": 2}]}\n```')
        self.assertEqual(set(out), DECLARED_OUTPUTS)
        self.assertEqual(out["count"], 1)
        self.assertEqual(out["error"], "")

    def test_malformed_json_preserves_all_declared_keys(self):
        out = main(raw="not valid json")
        self.assertEqual(set(out), DECLARED_OUTPUTS)
        self.assertTrue(out["error"])
        self.assertEqual(out["items"], [])
        self.assertEqual(out["count"], 0)
```

## 2. Object inputs arriving as dict or JSON string

```python
    def test_object_input_accepts_dict_and_json_string(self):
        payload = {"status": "ok", "score": 0.9}
        for variant in (payload, json.dumps(payload)):
            with self.subTest(variant_type=type(variant).__name__):
                out = main(payload=variant)
                self.assertEqual(set(out), DECLARED_OUTPUTS)
                self.assertEqual(out["error"], "")
```

## 3. Scrubbed fixtures (`tests/fixtures/`)

Save realistic payloads under `tests/fixtures/` (with PII, tokens, and secrets removed) and load them relative to `__file__`:

```python
FIXTURES = Path(__file__).resolve().parent / "fixtures"

    def test_fixture_payload(self):
        raw = (FIXTURES / "sample_llm_response.txt").read_text(encoding="utf-8")
        out = main(raw=raw)
        self.assertEqual(set(out), DECLARED_OUTPUTS)
```

## 4. Turning an E2E failure into a unit regression test

1. Open `e2e/output/run_<timestamp>/<case_id>.json`.
2. Locate the failing node in `node_executions` and copy its `inputs` dict (scrubbing any secrets or PII).
3. Add a `test_regression_<case_id>` method calling `main(**copied_inputs)`.
4. Run `difycult test run -C <dir> --node <module> -v` to reproduce locally, fix `nodes/<module>.py`, then rerun `difycult check -C <dir> --strict`.
