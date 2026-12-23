# E2E dataset schema (`e2e/testcases.json`)

`difycult e2e validate` and `difycult e2e run` use the built-in runner (`difycult.core.e2e_runner`) unless a custom `e2e/run_e2e.py` exists in the workflow directory. `difycult e2e run --local` always uses the built-in runner.

## Case structure

```json
{
  "workflow": "<wf>",
  "cases": [
    {
      "case_id": "N-01",
      "description": "Happy path",
      "inputs": {
        "query": "text",
        "doc": {
          "type": "document",
          "transfer_method": "local_file",
          "local_path": "sample.pdf"
        }
      },
      "expected": {
        "status": "succeeded",
        "outputs": {
          "result.items": {"len_gte": 1},
          "score": {"gte": 0.5}
        }
      },
      "expect_nodes": ["Parse response"],
      "expect_nodes_absent": ["Fallback"]
    }
  ]
}
```

## Fields

- **`inputs`**: keyed by Start node variable names.
  - For `local_file`, set `local_path` relative to `e2e/input/` (the runner uploads it via `/files/upload`).
  - A list of `local_file` dicts becomes an `array[file]` input.
  - `type` is `document`, `image`, `audio`, `video`, or `custom`.
- **`expected.status`**: defaults to `"succeeded"`. Use `"failed"` for cases expected to fail.
- **`expected.outputs`**: maps a dotted path into End outputs to a matcher:
  - Numeric index segments such as `items.0.name` traverse arrays.
  - String values containing valid JSON are parsed automatically along dotted paths.
  - A plain scalar/list/dict value checks equality; a dict containing matcher keys combines all assertions.
- **Supported matcher operators**:
  - `eq`, `ne`, `in`, `contains`, `not_contains`, `regex`
  - `gt`, `gte`, `lt`, `lte`
  - `len`, `len_gte`, `len_lte`
  - `type` (`string`, `integer`, `number`, `boolean`, `array`, `object`, `null`)
  - `exists` (`true` / `false`)
- **`mocks`** *(used only by `e2e run --local`)*: maps a node title (or ID) to the reply of that LLM, question classifier, or parameter extractor node. Set it on the suite, a case, or a turn; the most specific one wins.
- **`expect_nodes`**: node `title` strings that must have run and succeeded.
- **`expect_nodes_absent`**: node `title` strings that must not have executed.

### Mock replies

```json
{
  "mocks": {"Summarize": "A short summary."},
  "cases": [
    {
      "case_id": "N-01",
      "inputs": {"query": "refund please"},
      "mocks": {
        "Route request": "Billing",
        "Extract order": {"order_id": "A-1"}
      }
    }
  ]
}
```

- **LLM**: the reply text, or a JSON object when the node has structured output enabled.
- **Question classifier**: a class name or class ID.
- **Parameter extractor**: a JSON object of parameter values.

A node inside an iteration or loop gets the same reply every time. A case fails if a model node runs without a mock.

## Conversational (`advanced-chat`, `chat`, `agent-chat`) & Completion (`completion`) schemas

When `app_mode` in `testcases.json` (or `app.mode` in `template.yml`) is `"advanced-chat"`, `"chat"`, or `"agent-chat"`, `e2e_runner` posts to `POST /v1/chat-messages`:

- **Single-turn case:** set top-level `"query": "..."` (and optional `"inputs"`, `"files"`, `"conversation_id"`).
- **Multi-turn case:** set `"turns": [{"query": "Turn 1...", "expected": {"answer": {"contains": "..."}}}, {"query": "Turn 2...", ...}]`. `conversation_id` from turn 1 is automatically passed to turn 2+.
- **`expected.answer`**: asserts against the streamed assistant response text using any matcher operator (`eq`, `contains`, `regex`, `type`, `len_gte`, etc.).
- **`expect_tools` / `expect_tools_absent`** *(Agent `agent-chat`)*: assert which `agent_thought.tool` names must (or must not) be called.

When `app_mode` is `"completion"`, `e2e_runner` posts `"inputs"` (and optional `"files"`) to `POST /v1/completion-messages` and evaluates **`expected.answer`** (or `expected.outputs.answer`).

## Hygiene

- `e2e/output/` is gitignored.
- `e2e/input/` and `e2e/testcases.json` are committed: use fictional or scrubbed data only, keep files small, and never store API keys.
- If a case fails once and passes on rerun, report it as flaky with both `e2e/output/run_*` directories rather than loosening assertions silently.
