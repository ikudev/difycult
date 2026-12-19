---
name: difycult-eval-llm
description: >
  Generate realistic per-LLM-node and per-Agent-node evaluation datasets
  (llm_evals/eval_<slug>.yaml for pydantic-evals), validate prompts offline
  (--dry-run), run isolated evaluations (Agent nodes with mocked or live tools and
  tool-call checks), cluster and analyze failures (eval analyze), iteratively fix
  prompts/<slug>.prompt, and compare runs for regressions (eval compare).
  Use when designing LLM node test cases, generating LLM eval data, debugging
  structured output or judge failures, or verifying prompt improvements.
metadata:
  author: difycult
  license: MIT
  version: "0.3.0"
  requires:
    bins:
      - difycult
    install: "uv tool install git+https://github.com/ikudev/difycult.git"
---

# Evaluate & fix individual LLM nodes (`difycult eval`)

Evaluate each LLM node and Agent node (`prompts/<slug>.prompt`) in isolation with **`pydantic-evals`** (`llm_evals/eval_<slug>.yaml`) before shipping or running full-workflow E2E tests.

> **Agent nodes** (`type: agent`, including Roster Agents `app.mode: agent` and Agent V2 nodes `agent_node_kind: dify_agent`) run as a tool-calling agent whose tools return **mocks** from `llm_evals/tools_<slug>.yaml` (or a case's `_tool_mocks`), so cases are deterministic and need no live backend. If the agent has `@dir:` skills, `eval run` automatically loads progressive-disclosure skill tools (`activate_skill`, `read_skill_file`) and records `activated_skills` (evaluated by `SkillActivated`). Judge the final text with the usual evaluators and the tool-call sequence with `ToolCalls`. For dedicated skill trigger/disambiguation/A/B evaluations, invoke **`difycult-skill`**. `--live-tools` calls real MCP servers instead. Read `references/agent-nodes.md`.

## 1. Generate evaluation datasets (`difycult eval generate`)

```bash
difycult eval generate -C <dir>                    # creates llm_evals/eval_<slug>.yaml
difycult eval generate -C <dir> --node <slug>      # target one LLM/Agent node (slug, id, or title)
```

For Agent nodes with tools, `eval generate` also writes `llm_evals/tools_<slug>.yaml` with a placeholder mock per tool and a starter `ToolCalls` check on the happy-path case. Replace the placeholders with realistic recorded results. Each file is created or skipped on its own, so rerunning `eval generate` adds a missing `tools_<slug>.yaml` without `--force` touching an existing dataset.

`eval generate` reads the node's `.prompt` frontmatter (`input.schema`, `input.default`) to scaffold typed starter inputs (`string`, `integer`, `number`, `boolean`, `array`, `object`). Starter cases are only a skeleton — read `references/generate-eval-data.md` to build a realistic suite covering normal, boundary, empty/noisy, adversarial/injection, and schema-stress cases with deterministic evaluators and clear `LLMJudge` rubrics.

> If an LLM node's `.prompt` merely forwards a `{{prompt}}` or `{{system_prompt}}` string assembled by an upstream Code node, refactor the actual prompt wording into `prompts/<slug>.prompt` (`difycult-prompt`) first so `eval` evaluates real prompt instructions and only takes data parameters as inputs.

## 2. Validate offline & run evaluations (`difycult eval run`)

Always validate Dotprompt parsing, Handlebars rendering, and required input coverage offline first (zero API calls):

```bash
difycult eval run -C <dir> --dry-run
```

Then ask the user before spending model or judge API quota, and run targeted cases before full node suites:

```bash
difycult eval run -C <dir> --node <slug> --case N-01_happy_path
difycult eval run -C <dir> --model openai:gpt-4o-mini --judge-model openai:gpt-4o-mini
```

When the `.prompt` frontmatter specifies `output.format: json` with `output.schema` (or `template.yml` sets `structured_output_enabled: true`), `difycult eval run` automatically checks every output with `ValidJsonSchemaEvaluator` (backed by `jsonschema`).

For Agent nodes with mocked tools, `eval run` also adds `ToolMocksCovered`, which fails a case when the agent calls a tool with arguments no mock covers. `report.json` records each case's `tool_calls` (`name`, `args`, `result`). `--live-tools` (Agent nodes only) connects to the `mcp_servers` in `llm_evals/tools_<slug>.yaml`; it spends real tool and model quota, so ask the user first.

## 3. Analyze failures, fix prompts, & compare (`analyze` -> fix -> `compare`)

```bash
difycult eval analyze -C <dir>             # cluster latest llm_evals/output/run_* failures
difycult eval analyze -C <dir> --json    # inspect per-case output, assertions, & rationale
```

Read `references/analyze-and-fix.md` to:
1. Triage each cluster (`prompt_render_error`, `schema_validation_error`, `llm_judge_failed`, `deterministic_assertion_failed`, `model_api_error`, and for Agent nodes `tool_call_mismatch`, `tool_mock_missing`, `agent_iteration_limit`).
2. Fix the root cause in `prompts/<slug>.prompt` (instructions, examples, `config`, `output.schema`, or `dify.inputs` — invoke `difycult-prompt` for structural prompt rewrites). Never weaken rubrics or delete failing cases to fake green.
3. Verify locally with `difycult lint -C <dir> --strict` and `difycult eval run --dry-run`.
4. Rerun failing cases, rerun the full node suite, and prove improvement with zero regressions:

```bash
difycult eval compare llm_evals/output/run_<a>/report.json llm_evals/output/run_<b>/report.json
```

5. Run `difycult check -C <dir> --strict` to compile `.prompt` changes into `dist/<name>.yml`, then hand off to `difycult-eval-workflow` / `difycult-deploy`.

## References

| File | Read when |
|---|---|
| `references/generate-eval-data.md` | Designing & generating `llm_evals/eval_<slug>.yaml` datasets, synthetic fixtures, `LLMJudge` rubrics, & provider setup |
| `references/analyze-and-fix.md` | Reading `eval analyze` clusters & `report.json`, diagnosing root causes, fixing `.prompt` files, & comparing runs |
| `references/agent-nodes.md` | Evaluating Agent nodes: tool mocks (`tools_<slug>.yaml`, `_tool_mocks`), `ToolCalls` / `ToolMocksCovered`, and `--live-tools` (MCP) |
