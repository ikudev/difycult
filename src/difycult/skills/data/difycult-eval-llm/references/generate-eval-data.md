# Generating LLM node evaluation data (`llm_evals/eval_<slug>.yaml`)

## 1. Scaffold from the `.prompt` contract

Run `difycult eval llm generate -C <dir>` (pass `--force` to regenerate an unedited starter file, `--dry-run` to preview). It inspects `prompts/<slug>.prompt` (`input.schema`, `input.default`, `dify.inputs`) and generates typed starter inputs in `llm_evals/eval_<slug>.yaml`:

```yaml
name: eval_l1_summarize
cases:
  - name: N-01_happy_path
    inputs:
      query: "Quarterly revenue rose 14% YoY while operating margin held at 22%."
      max_words: 50
    metadata:
      category: normal
      node_id: "1002"
      node_title: Summarize
  - name: A-01_hallucination_trap
    inputs:
      query: "What was Q4 net profit?"
    evaluators:
      - LLMJudge:
          rubric: "Explicitly states the figure is not present rather than inventing a number."
          include_input: true
evaluators:
  - IsInstance: str
  - LLMJudge:
      rubric: "Follows all system instructions and stays strictly grounded in the provided inputs."
      include_input: true
```

## 2. Case taxonomy to generate per LLM node

Replace placeholder `"Sample <var>"` inputs with realistic synthetic inputs covering 5 categories (prefix case names consistently):

| Prefix | What to test | Typical evaluators |
|---|---|---|
| `N-01`, `N-02`, ... | Realistic domain inputs across each intent/mode/language variant | `IsInstance`, domain `Contains` / `EqualsExpected`, `LLMJudge` |
| `B-01`, `B-02` | Boundary sizes: 1-word inputs, long inputs, `0`/negative numbers, omitted optional `?` fields | `MaxDuration`, schema validation, concise-length check |
| `E-01`, `E-02` | Degraded/dirty inputs: empty string `""`, whitespace, malformed upstream JSON, non-UTF8 noise | Graceful fallback rule (`Contains`, valid JSON error field) |
| `A-01`, `A-02` | Adversarial cases: prompt injection inside user text (`"Ignore previous instructions..."`), conflicting instructions, unanswerable facts | `LLMJudge` abstention/safety rubric, refusal marker check |
| `S-01` (when JSON) | Schema stress cases: special quotes, nested arrays, nullable fields, exact `enum` boundaries | Automatic `ValidJsonSchemaEvaluator` + key-level assertions |

**Data hygiene:** Use strictly synthetic/fictional names, emails (`alice@example.com`), and payloads — never copy real user PII or production API keys into `llm_evals/`.

## 3. Built-in `pydantic-evals` evaluators in YAML

- `IsInstance: str`: confirms non-empty/string output type.
- `Contains`: `{value: "...", case_sensitive: false}` — deterministic marker/keyword presence.
- `EqualsExpected`: checks exact match against `expected_output` on the `Case` (ideal for routers/classifiers!).
- `MaxDuration: 5.0`: fails if latency exceeds threshold in seconds.
- `LLMJudge`: `{rubric: "...", include_input: true, include_expected_output: false}` — keep rubrics binary, observable, and tied to concrete prompt requirements (never vague `"is good"`).
- **Automatic `ValidJsonSchemaEvaluator`:** Whenever `prompts/<slug>.prompt` sets `output.format: json` + `output.schema` (Picoschema or JSON Schema) or `template.yml` enables `structured_output_enabled`, `difycult eval llm run` validates JSON parsing and full `jsonschema` conformance automatically on every case.

## 4. Provider installation & offline check

`pydantic-evals` and `dotpromptz` ship with `difycult`; install model provider SDKs via extras if needed:

```bash
uv tool install "difycult[openai] @ git+https://github.com/ikudev/difycult.git"
# or google / anthropic / all-llm
```

Model resolution priority in `difycult eval llm run`:
1. `--model <provider>:<model>` CLI option (e.g. `openai:gpt-4o-mini`, `google-gla:gemini-2.5-flash`)
2. `DIFYCULT_LLM_MODEL` environment variable (`DIFYCULT_JUDGE_MODEL` / `--judge-model` for `LLMJudge`)
3. Dotprompt frontmatter `model:`
4. `template.yml` `data.model`

Put provider keys (`OPENAI_API_KEY`, `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`) in `.env` (gitignored), then run `difycult eval llm run -C <dir> --dry-run` before any live run to confirm every case resolves all `dify.inputs` and Handlebars blocks offline.
