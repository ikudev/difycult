---
name: difycult-prompt
description: >
  Generate, author, extract, and maintain Dify LLM node prompts and Agent node
  instructions as Google Dotprompt files (prompts/<slug>.prompt with YAML frontmatter model/config,
  Picoschema or JSON Schema input/output contracts, dify.* selector bindings,
  and Handlebars role templates). Use when creating new LLM prompts from specs,
  extracting inline prompts via `difycult eval extract`, updating system/user
  instructions or structured outputs, or migrating legacy .md prompt files.
metadata:
  author: difycult
  license: MIT
  version: "0.2.0"
  requires:
    bins:
      - difycult
    install: "uv tool install git+https://github.com/ikudev/difycult.git"
---

# Author & extract Dify LLM Dotprompts (`difycult eval`)

LLM node prompts, Agent node instructions (`type: agent`, `agent_parameters.instruction` + `query`), and `model_config.pre_prompt` in Chatbot (`chat`), Agent (`agent-chat`), and Completion (`completion`) apps all follow Google's **Dotprompt** specification (`prompts/<slug>.prompt` or `prompts/pre_prompt.prompt`) parsed with `dotpromptz` and linked via `@file:...` in `template.yml`. Each `.prompt` file is the single source of truth for `model`, `config`, `input.schema`, `output.format`/`output.schema`, `dify.*` variable bindings, and Handlebars messages.

## 1. Inspect or extract existing prompts (`difycult eval`)

```bash
difycult eval status -C <dir>             # prompt extraction status, schema, & eval readiness
difycult eval status -C <dir> --json
difycult eval extract -C <dir>            # extract inline or legacy .md prompts -> prompts/<slug>.prompt
difycult eval extract -C <dir> --node <id_or_slug>
```

`difycult scaffold import`, `difycult scaffold unpack`, and `difycult sync pull` extract LLM prompts (`prompts/l<N>_<title>.prompt`), Agent node instructions (`prompts/a<N>_<title>.prompt`), and Roster Agent instructions (`prompts/agent.prompt`) automatically. Run `difycult eval extract` whenever adding `.prompt` files to an existing inline or legacy `@file:prompts/<slug>/<role>.md` workflow.

## 2. Generate a new `.prompt` file from scratch

> **Prompt ownership rule:** All prompt instructions, system/user/model roles, few-shot examples, and conditional formatting belong inside `prompts/<slug>.prompt`. Never generate or assemble prompt text as a Code node output passed into an LLM node — LLM nodes may only accept structured data parameters (`dify.inputs`) and environment variables (`{{@env.NAME}}`). If an imported workflow builds prompts in a Code node, move the prompt template into `prompts/<slug>.prompt` (using Handlebars `{{#if ...}}` if needed) and reduce the Code node to returning clean data parameters.

When authoring a new LLM node in `template.yml` or `make_template.py` (or rewriting a bare draft prompt):

1. Inspect `.difycult-spec.md` (if present), upstream node output types (`start`, `code`, `http-request`), and downstream node expectations (`code` inputs, `end` outputs, `if-else` conditions).
2. Read `references/generate-prompts.md` to pick the matching archetype (Structured JSON Extractor, Classifier, Grounded RAG Summarizer, Few-shot Formatter, or Completion prompt) and apply the prompt engineering checklist.
3. Write `prompts/<slug>.prompt` following `references/dotprompt-spec.md`:
   - Frontmatter: `model`, `config`, `input.schema` (Picoschema or JSON Schema), `output.format: json` + `output.schema` when downstream parses JSON, `dify.mode` (`chat` or `completion`), `dify.provider`, and `dify.inputs` (`alias: <node_id>.<var>`).
   - Body: `{{role "system"}}` + `{{role "user"}}` (plus optional few-shot `{{role "model"}}`), clean `{{alias}}` placeholders, `{{@env.NAME}}` env vars, and Handlebars conditionals (`{{#if ...}}`). Never leave raw `{{#...#}}` tokens in a `.prompt` body.
4. Wire into `template.yml` (`prompt_template: "@file:prompts/<slug>.prompt"`) or `make_template.py` (`g.llm(..., prompt_file="<slug>")`).

**Agent nodes** (`type: agent`, e.g. `langgenius/agent` `function_calling`): the `.prompt` file holds the instruction as `{{role "system"}}` and the query (usually `{{query}}` with `dify.inputs.query: sys.query`) as `{{role "user"}}`. Link both `agent_parameters.instruction.value` and `agent_parameters.query.value` to `"@file:prompts/<slug>.prompt"`. Tools, `maximum_iterations`, and the strategy stay in `template.yml`; describe *when and how* to use each tool in the instruction. See `references/dotprompt-spec.md` §5.

**Roster Agents & Agent V2 nodes** (`app.mode: agent` / `agent_node_kind: dify_agent`): `{{role "system"}}` compiles into `agent_packages[ref].soul.prompt.system_prompt`, and `{{role "user"}}` (Agent V2 nodes) compiles into `agent_job.workflow_prompt`. Keep global identity/guardrails in `prompts/*.prompt`, and move domain-specific multi-step procedures into **`difycult-skill`** (`skills/**/SKILL.md`). See `references/dotprompt-spec.md` §6.

## 3. Validate & compile (`lint` -> `build`)

```bash
difycult lint -C <dir> --strict           # validates YAML, Picoschema, Handlebars, dify.inputs, & @env
difycult eval run -C <dir> --dry-run  # validates rendering offline (once eval dataset exists)
difycult build -C <dir>                   # compiles frontmatter + rendered placeholders -> dist/<name>.yml
```

Once `lint --strict` passes, hand off to **`difycult-eval-llm`** to generate `llm_evals/eval_<slug>.yaml`, run isolated LLM node evaluations, and iterate empirically.

## References

| File | Read when |
|---|---|
| `references/generate-prompts.md` | Generating new `.prompt` files from specs/contracts: engineering checklist & production Dotprompt archetypes |
| `references/dotprompt-spec.md` | Exact `.prompt` frontmatter reference, Picoschema syntax, `dify.inputs` mapping, compilation rules, & `make_template.py` |
