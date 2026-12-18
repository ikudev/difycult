# Dotprompt Specification for Dify (`prompts/<slug>.prompt`)

## 1. Layout & `template.yml` contract

`difycult scaffold import`, `difycult scaffold unpack`, `difycult sync pull`, and `difycult eval extract` store each LLM node in a standalone Google **Dotprompt** file (`prompts/<slug>.prompt`, parsed by `dotpromptz`):

```text
my-dify-workflow/
├── template.yml
└── prompts/
    └── l1_summarize.prompt
```

In `template.yml`:

```yaml
data:
  type: llm
  title: Summarize
  prompt_template: "@file:prompts/l1_summarize.prompt"
```

- **Re-unpacking preserves paths:** Existing `prompt_template: "@file:..."` paths are matched by `node_id` so custom `.prompt` filenames survive `difycult sync unpack` / `difycult sync pull`.
- **Legacy migration:** Existing per-message `@file:prompts/<slug>/<role>.md` entries still lint and build; run `difycult eval extract` to migrate them into unified `prompts/<slug>.prompt` files.

## 2. Frontmatter reference

| Field | Purpose | Synced on `difycult build`? |
|---|---|---|
| `model` | `<provider>/<name>` (`openai/gpt-4o-mini`, `googleai/gemini-2.5-flash`, `anthropic/claude-sonnet-4-5`) | Updates `data.model.name` & `data.model.provider` |
| `config` | Model params (`temperature`, `max_tokens`/`maxOutputTokens`, `top_p`/`topP`, `topK`, `stopSequences`) | Synced to `data.model.completion_params` |
| `input.schema` | Expected input schema in **Picoschema** or JSON Schema | Used by `eval generate` & runtime validation |
| `input.default` | Default values for optional input variables | Applied during `difycult eval run` & fallback rendering |
| `output.format` + `output.schema` | `json` or `text` + Picoschema or JSON Schema | Synced to `structured_output_enabled` & `structured_output.schema` |
| `dify.mode` | `chat` (`{{role ...}}` list) or `completion` (single prompt dict) | Controls Dify `prompt_template` shape & `model.mode` |
| `dify.provider` | Preserves original Dify plugin provider ID (e.g. `langgenius/openai/openai`) | Preserved unless provider prefix changes in `model:` |
| `dify.inputs` | Maps clean Handlebars names (`query`) back to Dify selectors (`1001.query`, `sys.user_id`, `context`) | Rendered back into `{{#node.var#}}` on `build` |
| `dify.message_ids` | Preserves original Dify `prompt_template[i].id` strings | Re-attached on `build` for clean round-trip diffs |
| `dify.node_type` | `agent` marks an Agent node prompt (informational) | — |
| `dify.instruction_trailing_newlines` | Agent nodes: trailing newlines of the original instruction | Re-appended on `build` so the instruction round-trips byte-for-byte |

### Picoschema quick reference (for `input.schema` & `output.schema`)

```yaml
schema:
  query: string, required user question
  max_words?: integer, optional upper word bound
  tags(array): string
  sentiment(enum): [positive, neutral, negative]
  meta(object):
    source: string
```

- Suffix `?` makes a field optional (`["string", "null"]` in resolved JSON Schema).
- Both Picoschema and standard JSON Schema (`type`, `properties`, `required`) are accepted natively by `dotpromptz`.

### Why Handlebars variables replace `{{#...#}}`

In Handlebars, `{{#...}}` opens a block helper (`{{#if ...}}`), so Dify's `{{#1001.query#}}` syntax cannot live raw in a `.prompt` body:
- Node / Start / System variables use `{{alias}}` + `dify.inputs.<alias>: <node_id>.<var>`.
- Environment variables (`{{#env.NAME#}}`) use Dotprompt runtime context `{{@env.NAME}}`.
- Multi-message chat nodes use `{{role "system"}}`, `{{role "user"}}`, and `{{role "model"}}` (mapped to/from Dify `assistant`); completion-mode nodes omit `{{role ...}}`.

## 3. Linting & compiling

- **`difycult lint --strict`** parses every `.prompt` with `dotpromptz`, resolves Picoschema, verifies YAML/Handlebars syntax (catching unclosed blocks), rejects accidental raw `{{#...#}}` tokens in the body, checks that every Handlebars variable appears in `dify.inputs` or `input.default`, and validates every `dify.inputs` node/output selector and `{{@env.NAME}}` variable against the workflow graph.
- **`difycult build`** compiles frontmatter metadata (`model`, `config`, resolved JSON Schema `output.schema`) and renders `{{alias}}` / `{{@env.NAME}}` back into Dify `{{#node_id.var#}}` / `{{#env.NAME#}}` placeholders inside `dist/<name>.yml`.

## 4. Generated workflows (`make_template.py`)

In a `make_template.py` workflow (`difycult.core.template_builder`), point an LLM node directly at a Dotprompt file via `prompt_file`:

```python
g.llm(2, "Summarize", prompt_file="l1_summarize", x=300, y=0)
# sets prompt_template: "@file:prompts/l1_summarize.prompt"
```

## 5. Agent nodes (`type: agent`)

An Agent node's prompt lives in `agent_parameters`. Extraction moves the `instruction` (and a string `query`) into `prompts/a<N>_<title>.prompt`; everything else stays in `template.yml`:

```yaml
data:
  type: agent
  agent_strategy_provider_name: langgenius/agent/agent
  agent_strategy_name: function_calling
  agent_parameters:
    model: { type: constant, value: { provider: langgenius/openai/openai, model: gpt-4o, mode: chat } }
    tools: { type: constant, value: [ ... ] }          # stays here
    instruction: { type: mixed, value: "@file:prompts/a1_support_agent.prompt" }
    query: { type: mixed, value: "@file:prompts/a1_support_agent.prompt" }
    maximum_iterations: { type: constant, value: 40 }   # stays here
```

```handlebars
---
model: openai/gpt-4o
input:
  schema:
    topic: string
    query: string
dify.node_type: agent
dify.mode: chat
dify.provider: langgenius/openai/openai
dify.inputs:
  topic: 1001.topic
  query: sys.query
dify.instruction_trailing_newlines: 1
---
{{role "system"}}
You are a support agent. Topic: {{topic}}. Always call `search_docs` before answering.

{{role "user"}}
{{query}}
```

- `{{role "system"}}` blocks compile to `instruction.value`; `{{role "user"}}` blocks compile to `query.value`. Other roles are rejected. Without role tags, the whole body is the instruction.
- Link rules, enforced by `lint` and `build`: `query.value` may only link to the same file as `instruction.value`. A file with a `{{role "user"}}` block must be linked from `query`; a file without one leaves `query` inline in `template.yml` (e.g. a variable selector), and `eval run` renders that inline query as the user turn.
- `model` / `config` / `dify.provider` / `dify.mode` sync into `agent_parameters.model.value` (`provider`, `model`, `mode`, `completion_params`); other model keys (`model_type`, `type`) are kept.
- `dify.inputs` selectors must be `<node_id>.<var>` (`sys.*`, `env`, and `conversation.*` included); `context` is valid only for LLM nodes.
- `lint` applies the same checks as for LLM node prompts and warns about inline Agent instructions.

## 6. Roster Agents (`app.mode: agent`) & Agent V2 nodes (`agent_node_kind: dify_agent`)

- **Roster Agent (`app.mode: agent`)**: `soul.prompt.system_prompt` links to `"@file:prompts/agent.prompt"` (`dify.node_type: roster_agent`, `dify.package_ref: <ref>`). `{{role "system"}}` compiles back into `soul.prompt.system_prompt` and syncs `soul.model` / `model_settings`.
- **Agent V2 workflow node (`version: "2"`, `agent_node_kind: dify_agent`)**:
  - When a `package_ref` is used by one node, a single `prompts/a<N>_<title>.prompt` holds both `{{role "system"}}` (`soul.prompt.system_prompt`) and `{{role "user"}}` (`agent_job.workflow_prompt`).
  - When a `package_ref` is shared across multiple nodes, `soul.prompt.system_prompt` links to `prompts/agent_<ref>.prompt` and each node's `agent_job.workflow_prompt` links to its own `prompts/a<N>_<title>.prompt`.
- Reusable domain procedures belong in `skills/**/SKILL.md` (`difycult-skill`), not crammed into `system_prompt`.
