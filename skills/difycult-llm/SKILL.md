---
name: difycult-llm
description: >
  Extract and manage Dify LLM node prompts as standalone files
  (prompts/<slug>/<role>.md), generate per-node pydantic-evals YAML datasets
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

# Manage and evaluate Dify LLM node prompts (`difycult llm`)

LLM node prompts live in `prompts/<slug>/<role>.md` referenced via `@file:prompts/<slug>/<role>.md` in `template.yml`, and are evaluated in isolation using **`pydantic-evals`** (`llm_evals/eval_<slug>.yaml`) before full-workflow E2E runs.

## 1. Extract & inspect prompts (`status` -> `extract`)

`difycult scaffold import`, `difycult scaffold unpack`, and `difycult sync pull` extract LLM prompts into `prompts/<slug>/<role>.md` automatically. For existing workflows with inline prompts:

```bash
difycult llm status -C <dir>              # prompt & eval readiness per LLM node
difycult llm extract -C <dir>             # extract inline prompts -> prompts/<slug>/<role>.md
difycult lint -C <dir> --strict           # validates @file:prompts/... and {{#...#}} refs inside .md files
difycult build -C <dir>                   # inlines prompts back into dist/<name>.yml
```

Read `references/prompt-management.md` for placeholder rules, `structured_output`, and renaming prompt files safely.

## 2. Generate `pydantic-evals` datasets (`difycult llm generate`)

```bash
difycult llm generate -C <dir>                    # creates llm_evals/eval_<slug>.yaml
difycult llm generate -C <dir> --node <slug>      # target one LLM node (slug, id, or title)
```

Then read `references/pydantic-evals-guide.md` to replace starter inputs with realistic node inputs, add domain cases (happy path, edge/adversarial, schema cases), and configure deterministic evaluators (`Contains`, `IsInstance`, `EqualsExpected`, `MaxDuration`) plus `LLMJudge` rubrics.

## 3. Run evaluations (`difycult llm run`)

Validate prompt rendering and case placeholders offline first (zero LLM calls):

```bash
difycult llm run -C <dir> --dry-run
```

Then run live per-node evaluations (ask the user before spending model/judge API quota; install provider extras if needed, e.g. `difycult[openai]`, `difycult[google]`, `difycult[anthropic]`, or `difycult[all-llm]`):

```bash
difycult llm run -C <dir> --node <slug> --case N-01_happy_path
difycult llm run -C <dir> --model openai:gpt-4o-mini --judge-model openai:gpt-4o-mini
```

If the LLM node has `structured_output_enabled: true`, `difycult llm run` automatically checks JSON validity and `structured_output.schema` required fields/types on every output.

## 4. Analyze, fix, & compare (`analyze` -> edit prompt -> `compare`)

```bash
difycult llm analyze -C <dir>             # cluster latest llm_evals/output/run_* failures
difycult llm analyze -C <dir> --json
```

Read `references/analyze-and-fix.md` to triage failure clusters (`prompt_render_error`, `schema_validation_error`, `llm_judge_failed`, `deterministic_assertion_failed`, `model_api_error`), edit `prompts/<slug>/*.md`, verify `difycult check -C <dir> --strict`, rerun `difycult llm run`, and verify improvement with zero regressions:

```bash
difycult llm compare llm_evals/output/run_<a>/report.json llm_evals/output/run_<b>/report.json
```

## References

| File | Read when |
|---|---|
| `references/prompt-management.md` | Managing `prompts/<slug>/<role>.md`, `@file:` links, `{{#...#}}` placeholders, `structured_output`, and `make_template.py` |
| `references/pydantic-evals-guide.md` | Authoring `llm_evals/eval_<slug>.yaml`, `Case` inputs, `LLMJudge`, deterministic evaluators, and provider setup |
| `references/analyze-and-fix.md` | Diagnosing `difycult llm analyze` clusters, fixing prompts, and comparing runs with `difycult llm compare` |
