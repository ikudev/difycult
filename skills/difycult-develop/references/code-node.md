# Write a Code node and its tests

A Code node is one file, `nodes/<module>.py`, that `difycult build` pastes verbatim into the DSL. It runs in Dify's sandbox, not in this workspace, so everything below follows from that.

## The contract with `template.yml`

The node's entry in `template.yml` looks like this:

```yaml
data:
  type: code
  title: Parse response
  code: "@file:nodes/parse_response.py"
  code_language: python3
  variables:                        # inputs: main()'s arguments, in this order
  - variable: raw
    value_selector: ['1717000000001', body]     # [source node id, its output]
    value_type: string
  - variable: api_key
    value_selector: [env, SERVICE_API_KEY]      # environment variable, passed as an input
  outputs:                          # every key main() must return
    items: {type: 'array[object]', children: null}
    error: {type: string, children: null}
```

```python
def main(raw: str, api_key: str) -> dict:
    ...
    return {"items": items, "error": ""}
```

- **Arguments must equal the YAML `variables`, in the same order.** Trailing arguments with defaults may be left out of the YAML. `difycult build` rejects any other mismatch.
- **Return a dict containing every key in `outputs`, on every path.** Dify fails the node with "Output X is missing" when a key is absent. This is the most common bug, and it usually hides in early error returns.
- **Return types must match the declared types:** `string`, `number`, `boolean`, `object`, `array[string]`, `array[number]`, `array[object]`. Keep an `int` vs `float` change deliberate, and don't return `None` for a string; return `""` instead.
- If you add, remove, or rename an input or output, edit `template.yml` in the same change. In a generated workflow (one with `make_template.py`), edit the node's `g.code(...)` call in the script instead and regenerate. See `references/dsl-anatomy.md` for updating downstream node references.

## Sandbox rules

- **Self-contained.** Don't import from sibling `nodes/`, `difycult`, or any local module, because the file runs alone. If two nodes need the same helper, duplicate it in both.
- **Standard library only**, unless the user confirms that their Dify instance provides a package.
- **No `os.environ`, file I/O, subprocesses, or threads.** Pass configuration in as variables (`[env, NAME]`).
- **No network calls.** Put an HTTP Request node before or after the Code node, and parse its `body` here.
- **Output size limits.** Self-hosted Dify caps output sizes (`CODE_MAX_STRING_LENGTH`, `CODE_MAX_DEPTH`, `CODE_MAX_OBJECT_ARRAY_LENGTH`, `CODE_MAX_STRING_ARRAY_LENGTH`, `CODE_MAX_NUMBER_ARRAY_LENGTH`), and the array defaults are small (tens of items). For large lists, return a JSON string, or ask the user what their instance allows.

## No prompt generation in Code nodes

Code nodes must prepare **data parameters only** — never build, format, or assemble LLM prompts as a Code node output to pass into an LLM node (`difycult lint` rejects this):

```python
# ❌ Forbidden: assembling LLM prompts in Python Code nodes
def main(query: str) -> dict:
    return {"system_prompt": "You are a helper...", "user_prompt": f"Analyze: {query}"}

# ✅ Correct: return data parameters only; put all prompt text in prompts/<slug>.prompt
def main(query: str) -> dict:
    cleaned = " ".join((query or "").split())
    return {"clean_query": cleaned, "word_count": len(cleaned.split())}
```

LLM nodes must own 100% of prompt wording, roles, few-shot examples, and conditionals inside `prompts/<slug>.prompt`, accepting only upstream data parameters via `dify.inputs` (`{{clean_query}}`, `{{word_count}}`).

## Defensive input handling

Upstream values are often not what their type suggests:

- **HTTP `body` and LLM `text` are strings.** LLM output may also be wrapped in a ` ```json ` fence or contain prose. Strip the fences, then `json.loads` inside `try`.
- **An `object` input may arrive as a dict or as a JSON string.** Accept both.
- **File inputs arrive as dicts** (with keys such as `filename`, `extension`, `mime_type`, `url`/`remote_url`, `transfer_method`). Don't guess the shape: copy it from an E2E run, where each node's real `inputs` are in `e2e/output/run_*/<case>.json` under `node_executions`.

Error pattern: declare an `error` output (or a `status` output), and on failure return every declared key with empty values plus the message:

```python
import json


def _strip_fence(raw: str) -> str:
    s = (raw or "").strip()
    if s.startswith("```"):
        lines = s.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return s


def main(raw: str) -> dict:
    empty = {"items": [], "count": 0, "error": ""}
    try:
        data = json.loads(_strip_fence(raw))
    except (json.JSONDecodeError, TypeError) as e:
        return {**empty, "error": f"invalid JSON: {e}"}
    items = data.get("items") or []
    return {"items": items, "count": len(items), "error": ""}
```

## Unit tests

Tests live in `tests/test_<module>.py` and run with `difycult test run` (or `difycult test run -C <dir>`). Use `difycult test generate --replace-stubs` (and the `difycult-test` skill) to scaffold contract tests from `template.yml` and upgrade `unpack`'s `test_callable` stubs. The runner runs `unittest` discovery with the workflow folder as the working directory; `nodes` is importable and `.env` is loaded.

```python
"""Unit tests for Parse response (nodes/parse_response.py)."""
import unittest

from nodes.parse_response import main

DECLARED = {"items", "count", "error"}  # keep in sync with the node's `outputs` in template.yml


class TestParseResponse(unittest.TestCase):
    def test_happy_path(self):
        out = main(raw='{"items": [{"id": 1}]}')
        self.assertEqual(out["count"], 1)
        self.assertEqual(out["error"], "")

    def test_fenced_llm_output(self):
        self.assertEqual(main(raw='```json\n{"items": []}\n```')["count"], 0)

    def test_invalid_json_keeps_all_keys(self):
        out = main(raw="not json")
        self.assertEqual(set(out), DECLARED)
        self.assertIn("invalid JSON", out["error"])


if __name__ == "__main__":
    unittest.main()
```

Cover at least:

- the happy path;
- **every early return, asserting the full key set** (`set(out) == DECLARED`);
- each input-shape variant above;
- boundary values (empty list, zero, missing optional field).

Call `main` with keyword arguments so a reordered signature fails loudly. Real payloads make the best fixtures: save them under `tests/fixtures/` (scrub personal data and keys first).
