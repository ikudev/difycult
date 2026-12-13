# Analyzing and fixing LLM node evaluations

## 1. Run `difycult llm analyze`

```bash
difycult llm analyze -C <dir>
difycult llm analyze -C <dir> --json
```

`llm_evals/output/run_<timestamp>/report.json` stores every case's inputs, raw model output, deterministic assertions, `LLMJudge` pass/fail + rationale, and any task/evaluator errors.

## 2. Failure triage matrix

| Cluster category | Meaning | How to fix |
|---|---|---|
| `prompt_render_error` | Missing `@file:prompts/...` or missing case input matching a `{{#...#}}` placeholder | Fix `prompts/<slug>/*.md` path or add missing key in `llm_evals/eval_<slug>.yaml`, verify with `difycult llm run --dry-run`. |
| `model_api_error` | Missing provider SDK (`openai`/`google`/`anthropic`), missing API key in `.env`, or invalid `--model` / `--judge-model` | Install extra (`difycult[all-llm]`), set provider API key in `.env`, or pass `--model` / `--judge-model`. |
| `schema_validation_error` | `structured_output` JSON failed parsing or missed required fields/types | Tighten `prompts/<slug>/system.md` (explicit JSON schema, no markdown fences/prose) and verify `structured_output.schema` in `template.yml`. |
| `deterministic_assertion_failed` | `Contains`, `EqualsExpected`, `MaxDuration`, etc. returned False | Update prompt instructions/constraints in `prompts/<slug>/*.md`, or trim overly verbose prompts. |
| `llm_judge_failed` | `LLMJudge` rejected output against rubric | Read `sample_reason` carefully; add explicit rules, negative constraints, or few-shot examples to `prompts/<slug>/system.md` or `user.md`. |

## 3. Iterative prompt-fix loop

1. Edit `prompts/<slug>/system.md` or `user.md` (never weaken `LLMJudge` rubrics or delete failing cases to fake green).
2. Run `difycult lint -C <dir> --strict` to verify all `{{#...#}}` references inside the edited Markdown files remain valid.
3. Rerun targeted cases:
   ```bash
   difycult llm run -C <dir> --node <slug> --case <failing_case>
   ```
4. Once targeted cases pass, rerun the node's full `llm_evals/eval_<slug>.yaml` and compare against baseline:
   ```bash
   difycult llm compare llm_evals/output/run_<before>/report.json llm_evals/output/run_<after>/report.json
   ```
5. Run `difycult check -C <dir> --strict` to re-compile `dist/<name>.yml`, then hand off to `difycult-deploy` + `difycult-eval` for end-to-end verification in Dify.
