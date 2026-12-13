---
name: difycult-eval-llm
description: >
  Generate realistic per-LLM-node evaluation datasets (llm_evals/eval_<slug>.yaml
  for pydantic-evals), validate prompts offline (--dry-run), run isolated LLM
  evaluations, cluster and analyze failures (eval llm analyze), iteratively fix
  prompts/<slug>.prompt, and compare runs for regressions (eval llm compare).
  Use when designing LLM node test cases, generating LLM eval data, debugging
  structured output or judge failures, or verifying prompt improvements.
metadata:
  author: difycult
  license: MIT
  version: "0.1.0"
  requires:
    bins:
      - difycult
    install: "uv tool install git+https://github.com/ikudev/difycult.git"
---

# Evaluate & fix individual LLM nodes (`difycult eval llm`)

Evaluate each LLM node (`prompts/<slug>.prompt`) in isolation with **`pydantic-evals`** (`llm_evals/eval_<slug>.yaml`) before shipping or running full-workflow E2E tests.

## 1. Generate evaluation datasets (`difycult eval llm generate`)

```bash
difycult eval llm generate -C <dir>                    # creates llm_evals/eval_<slug>.yaml
difycult eval llm generate -C <dir> --node <slug>      # target one LLM node (slug, id, or title)
```

`eval llm generate` reads the node's `.prompt` frontmatter (`input.schema`, `input.default`) to scaffold typed starter inputs (`string`, `integer`, `number`, `boolean`, `array`, `object`). Starter cases are only a skeleton — read `references/generate-eval-data.md` to build a realistic suite covering normal, boundary, empty/noisy, adversarial/injection, and schema-stress cases with deterministic evaluators and clear `LLMJudge` rubrics.

> If an LLM node's `.prompt` merely forwards a `{{prompt}}` or `{{system_prompt}}` string assembled by an upstream Code node, refactor the actual prompt wording into `prompts/<slug>.prompt` (`difycult-prompt`) first so `eval llm` evaluates real prompt instructions and only takes data parameters as inputs.

## 2. Validate offline & run evaluations (`difycult eval llm run`)

Always validate Dotprompt parsing, Handlebars rendering, and required input coverage offline first (zero API calls):

```bash
difycult eval llm run -C <dir> --dry-run
```

Then ask the user before spending model or judge API quota, and run targeted cases before full node suites:

```bash
difycult eval llm run -C <dir> --node <slug> --case N-01_happy_path
difycult eval llm run -C <dir> --model openai:gpt-4o-mini --judge-model openai:gpt-4o-mini
```

When the `.prompt` frontmatter specifies `output.format: json` with `output.schema` (or `template.yml` sets `structured_output_enabled: true`), `difycult eval llm run` automatically checks every output with `ValidJsonSchemaEvaluator` (backed by `jsonschema`).

## 3. Analyze failures, fix prompts, & compare (`analyze` -> fix -> `compare`)

```bash
difycult eval llm analyze -C <dir>             # cluster latest llm_evals/output/run_* failures
difycult eval llm analyze -C <dir> --json    # inspect per-case output, assertions, & rationale
```

Read `references/analyze-and-fix.md` to:
1. Triage each cluster (`prompt_render_error`, `schema_validation_error`, `llm_judge_failed`, `deterministic_assertion_failed`, `model_api_error`).
2. Fix the root cause in `prompts/<slug>.prompt` (instructions, examples, `config`, `output.schema`, or `dify.inputs` — invoke `difycult-prompt` for structural prompt rewrites). Never weaken rubrics or delete failing cases to fake green.
3. Verify locally with `difycult lint -C <dir> --strict` and `difycult eval llm run --dry-run`.
4. Rerun failing cases, rerun the full node suite, and prove improvement with zero regressions:

```bash
difycult eval llm compare llm_evals/output/run_<a>/report.json llm_evals/output/run_<b>/report.json
```

5. Run `difycult check -C <dir> --strict` to compile `.prompt` changes into `dist/<name>.yml`, then hand off to `difycult-eval-workflow` / `difycult-deploy`.

## References

| File | Read when |
|---|---|
| `references/generate-eval-data.md` | Designing & generating `llm_evals/eval_<slug>.yaml` datasets, synthetic fixtures, `LLMJudge` rubrics, & provider setup |
| `references/analyze-and-fix.md` | Reading `eval llm analyze` clusters & `report.json`, diagnosing root causes, fixing `.prompt` files, & comparing runs |
