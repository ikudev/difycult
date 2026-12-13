# Managing LLM prompts with Dotprompt (`prompts/<slug>.prompt`)

## 1. Layout & `template.yml` contract

`difycult scaffold import`, `difycult scaffold unpack`, `difycult sync pull`, and `difycult llm extract` extract each LLM node into a single self-contained Google **Dotprompt** file (`prompts/<slug>.prompt`, powered by `dotpromptz`):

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
- **Backwards compatibility:** Existing per-message `@file:prompts/<slug>/<role>.md` entries still lint and build; run `difycult llm extract` to migrate them into unified `prompts/<slug>.prompt` files.

## 2. Dotprompt anatomy (frontmatter + Handlebars body)

```handlebars
---
model: openai/gpt-4o-mini
config:
  temperature: 0.2
input:
  default:
    style: concise
  schema:
    query: string
    style?: string
output:
  format: json
  schema:
    type: object
    required:
      - summary
    properties:
      summary:
        type: string
dify.mode: chat
dify.provider: openai
dify.inputs:
  query: 1001.query
dify.message_ids:
  - sys-1
  - usr-1
---
{{role "system"}}
You are a helpful summarizer (style: {{style}}). Locale: {{@env.LOCALE}}

{{role "user"}}
Summarize this input: {{query}}
```

### Frontmatter reference

| Field | Purpose | Synced on `difycult build`? |
|---|---|---|
| `model` | `<provider>/<name>` (e.g. `openai/gpt-4o-mini`, `googleai/gemini-2.5-flash`, `anthropic/claude-sonnet-4-5`) | Updates `data.model.name` & `data.model.provider` |
| `config` | Model params (`temperature`, `max_tokens`/`maxOutputTokens`, `top_p`/`topP`, `stopSequences`) | Synced to `data.model.completion_params` |
| `input.schema` | Input schema in **Picoschema** (`query: string`, `count?: integer`) or JSON Schema | Used by `llm generate` & input validation |
| `input.default` | Default input values for optional variables | Applied during `difycult eval llm run` |
| `output.format` + `output.schema` | `json` or `text` + Picoschema or JSON Schema | Synced to `structured_output_enabled` & `structured_output.schema` |
| `dify.mode` | `chat` (`{{role ...}}` list) or `completion` (single prompt dict) | Controls Dify `prompt_template` shape & `model.mode` |
| `dify.provider` | Preserves exact Dify plugin provider ID (e.g. `langgenius/openai/openai`) | Preserved unless provider prefix changes in `model:` |
| `dify.inputs` | Maps clean Handlebars names (`query`) back to Dify selectors (`1001.query`, `sys.user_id`, `context`) | Rendered back into `{{#node.var#}}` on `build` |
| `dify.message_ids` | Preserves original Dify `prompt_template[i].id` strings | Re-attached on `build` for clean round-trip diffs |

### Why Handlebars variables replace `{{#...#}}`

In Handlebars, `{{#...}}` opens a block helper (`{{#if ...}}`), so Dify's `{{#1001.query#}}` syntax cannot live raw in a Dotprompt body. Instead:
- Upstream node / Start / System variables use `{{alias}}` + `dify.inputs.<alias>: <node_id>.<var>`.
- Workflow environment variables (`{{#env.NAME#}}`) use Dotprompt runtime context `{{@env.NAME}}`.
- Multi-message chat nodes use `{{role "system"}}`, `{{role "user"}}`, and `{{role "model"}}` (mapped to/from Dify `assistant`); completion-mode nodes omit `{{role ...}}`.

## 3. Linting & compiling

- **`difycult lint --strict`** parses every `.prompt` with `dotpromptz`, resolves Picoschema, verifies YAML/Handlebars syntax (catching unclosed blocks), rejects accidental raw `{{#...#}}` tokens in the body, checks that every Handlebars variable appears in `dify.inputs` or `input.default`, and validates every `dify.inputs` node/output selector and `{{@env.NAME}}` variable against the workflow graph.
- **`difycult build`** compiles frontmatter metadata and renders `{{alias}}` / `{{@env.NAME}}` back into Dify `{{#node_id.var#}}` / `{{#env.NAME#}}` placeholders inside `dist/<name>.yml`.

## 4. Generated workflows (`make_template.py`)

In a `make_template.py` workflow (`difycult.core.template_builder`), point an LLM node directly at a Dotprompt file via `prompt_file`:

```python
g.llm(2, "Summarize", prompt_file="l1_summarize", x=300, y=0)
# sets prompt_template: "@file:prompts/l1_summarize.prompt"
```
