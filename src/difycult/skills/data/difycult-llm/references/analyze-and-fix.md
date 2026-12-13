# Analyzing and fixing LLM node evaluations

## 1. Run `difycult eval llm analyze`

```bash
difycult eval llm analyze -C <dir>
difycult eval llm analyze -C <dir> --json
```

`llm_evals/output/run_<timestamp>/report.json` stores every case's inputs, raw model output, deterministic assertions, `LLMJudge` pass/fail + rationale, and any task/evaluator errors.

## 2. Failure triage matrix

| Cluster category | Meaning | How to fix |
|---|---|---|
| `prompt_render_error` | Missing `@file:prompts/...`, invalid Dotprompt syntax, or missing case input for a `dify.inputs` / `input.schema` variable | Fix `prompts/<slug>.prompt` (frontmatter `dify.inputs`, `input.schema`, Handlebars syntax) or add the missing key in `llm_evals/eval_<slug>.yaml`; verify with `difycult eval llm run --dry-run`. |
| `model_api_error` | Missing provider SDK (`openai`/`google`/`anthropic`), missing API key in `.env`, or invalid model config | Install extra (`difycult[all-llm]`), set provider API key in `.env`, check `.prompt` `model:` / `config:`, or pass `--model` / `--judge-model`. |
| `schema_validation_error` | JSON parsing or `jsonschema` validation failed against `output.schema` | Tighten `{{role "system"}}` instructions (exact keys, no markdown fences) and check `output.schema` (Picoschema or JSON Schema) in `prompts/<slug>.prompt`. |
| `deterministic_assertion_failed` | `Contains`, `EqualsExpected`, `MaxDuration`, etc. returned False | Update prompt instructions/constraints in `prompts/<slug>.prompt`, or tune `config.max_tokens` / `config.temperature`. |
| `llm_judge_failed` | `LLMJudge` rejected output against rubric | Read `sample_reason` carefully; add explicit rules, negative constraints, or few-shot examples in `prompts/<slug>.prompt`. |

## 3. Iterative prompt-fix loop

1. Edit `prompts/<slug>.prompt` (body messages, `config`, `model`, or `output.schema` — never weaken `LLMJudge` rubrics or delete failing cases to fake green).
2. Run `difycult lint -C <dir> --strict` to verify Dotprompt parsing, Handlebars blocks, and `dify.inputs` / `{{@env.NAME}}` references remain valid.
3. Rerun targeted cases:
   ```bash
   difycult eval llm run -C <dir> --node <slug> --case <failing_case>
   ```
4. Once targeted cases pass, rerun the node's full `llm_evals/eval_<slug>.yaml` and compare against baseline:
   ```bash
   difycult eval llm compare llm_evals/output/run_<before>/report.json llm_evals/output/run_<after>/report.json
   ```
5. Run `difycult check -C <dir> --strict` to compile frontmatter & prompt changes into `dist/<name>.yml`, then hand off to `difycult-deploy` + `difycult-eval` for end-to-end verification in Dify.
