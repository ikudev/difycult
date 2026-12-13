---
name: difycult-llm
description: >
  Extract and manage Dify LLM node prompts as Google Dotprompt files
  (prompts/<slug>.prompt with YAML frontmatter schemas, model config, and
  Handlebars messages), generate per-node pydantic-evals YAML datasets
  (llm_evals/eval_<slug>.yaml), run isolated LLM prompt evaluations, analyze
  failures, and iterate on prompts. Use when editing LLM prompts, auditing or
  evaluating individual LLM nodes, or fixing LLM node failures.
metadata:
  author: difycult
  license: MIT
  version: "0.1.0"
  requires:
    bins:
      - difycult
    install: "uv tool install git+https://github.com/ikudev/difycult.git"
---

# Manage and evaluate Dify LLM node prompts (`difycult llm` + `difycult eval llm`)

LLM node prompts follow Google's **Dotprompt** specification (`prompts/<slug>.prompt`) parsed via `dotpromptz` and referenced via `prompt_template: "@file:prompts/<slug>.prompt"` in `template.yml`. Each `.prompt` file captures YAML frontmatter (`model`, `config`, `input.schema`, `output.format`/`output.schema`, `dify.*`) plus Handlebars messages (`{{role "system"}}`, `{{role "user"}}`, `{{query}}`, `{{@env.LOCALE}}`), and is evaluated in isolation using **`pydantic-evals`** (`llm_evals/eval_<slug>.yaml`) before full-workflow E2E runs.

## 1. Extract & inspect prompts (`status` -> `extract`)

`difycult scaffold import`, `difycult scaffold unpack`, and `difycult sync pull` extract LLM prompts into `prompts/<slug>.prompt` automatically. For workflows with inline or legacy per-role prompts:

```bash
difycult llm status -C <dir>              # prompt, schema, & eval readiness per LLM node
difycult llm extract -C <dir>             # extract inline prompts -> prompts/<slug>.prompt
difycult lint -C <dir> --strict           # validates Dotprompt syntax, schemas, & dify.inputs refs
difycult build -C <dir>                   # compiles .prompt frontmatter + roles -> dist/<name>.yml
```

Read `references/prompt-management.md` for Dotprompt frontmatter (`model`, `config`, `input.schema`, `output.schema`, `dify.inputs`), `{{role ...}}` segmentation, and renaming `.prompt` files safely.

## 2. Generate `pydantic-evals` datasets (`difycult eval llm generate`)

```bash
difycult eval llm generate -C <dir>                    # creates llm_evals/eval_<slug>.yaml
difycult eval llm generate -C <dir> --node <slug>      # target one LLM node (slug, id, or title)
```

`eval llm generate` reads the `.prompt` frontmatter `input.schema` and `input.default` to pre-populate typed sample inputs. Read `references/pydantic-evals-guide.md` to add realistic domain cases (happy path, edge/adversarial, schema cases) and configure deterministic evaluators (`Contains`, `IsInstance`, `EqualsExpected`, `MaxDuration`) plus `LLMJudge` rubrics.

## 3. Run evaluations (`difycult eval llm run`)

Validate Dotprompt parsing, Handlebars rendering, and required inputs offline first (zero LLM calls):

```bash
difycult eval llm run -C <dir> --dry-run
```

Then run live per-node evaluations (ask the user before spending model/judge API quota; install provider extras if needed, e.g. `difycult[openai]`, `difycult[google]`, `difycult[anthropic]`, or `difycult[all-llm]`):

```bash
difycult eval llm run -C <dir> --node <slug> --case N-01_happy_path
difycult eval llm run -C <dir> --model openai:gpt-4o-mini --judge-model openai:gpt-4o-mini
```

If the `.prompt` frontmatter defines `output.format: json` with `output.schema` (Picoschema or JSON Schema) or Dify enables `structured_output_enabled: true`, `difycult eval llm run` automatically runs `ValidJsonSchemaEvaluator` (backed by `jsonschema`) on every output.

## 4. Analyze, fix, & compare (`eval llm analyze` -> edit `.prompt` -> `eval llm compare`)

```bash
difycult eval llm analyze -C <dir>             # cluster latest llm_evals/output/run_* failures
difycult eval llm analyze -C <dir> --json
```

Read `references/analyze-and-fix.md` to triage failure clusters (`prompt_render_error`, `schema_validation_error`, `llm_judge_failed`, `deterministic_assertion_failed`, `model_api_error`), edit `prompts/<slug>.prompt`, verify `difycult check -C <dir> --strict`, rerun `difycult eval llm run`, and confirm improvement with zero regressions:

```bash
difycult eval llm compare llm_evals/output/run_<a>/report.json llm_evals/output/run_<b>/report.json
```

## References

| File | Read when |
|---|---|
| `references/prompt-management.md` | Managing `prompts/<slug>.prompt` Dotprompt frontmatter, Picoschema, `dify.inputs`, `{{role}}`, and `make_template.py` |
| `references/pydantic-evals-guide.md` | Authoring `llm_evals/eval_<slug>.yaml`, typed `Case` inputs, `LLMJudge`, and `ValidJsonSchemaEvaluator` |
| `references/analyze-and-fix.md` | Diagnosing `difycult eval llm analyze` clusters, editing `.prompt` frontmatter/body, and comparing runs |
