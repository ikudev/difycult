# Dotprompt Specification for Dify (`prompts/<slug>.prompt`)

## 1. Layout & `template.yml` contract

`difycult scaffold import`, `difycult scaffold unpack`, `difycult sync pull`, and `difycult llm extract` store each LLM node in a standalone Google **Dotprompt** file (`prompts/<slug>.prompt`, parsed by `dotpromptz`):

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
- **Legacy migration:** Existing per-message `@file:prompts/<slug>/<role>.md` entries still lint and build; run `difycult llm extract` to migrate them into unified `prompts/<slug>.prompt` files.

## 2. Frontmatter reference

| Field | Purpose | Synced on `difycult build`? |
|---|---|---|
| `model` | `<provider>/<name>` (`openai/gpt-4o-mini`, `googleai/gemini-2.5-flash`, `anthropic/claude-sonnet-4-5`) | Updates `data.model.name` & `data.model.provider` |
| `config` | Model params (`temperature`, `max_tokens`/`maxOutputTokens`, `top_p`/`topP`, `topK`, `stopSequences`) | Synced to `data.model.completion_params` |
| `input.schema` | Expected input schema in **Picoschema** or JSON Schema | Used by `eval llm generate` & runtime validation |
| `input.default` | Default values for optional input variables | Applied during `difycult eval llm run` & fallback rendering |
| `output.format` + `output.schema` | `json` or `text` + Picoschema or JSON Schema | Synced to `structured_output_enabled` & `structured_output.schema` |
| `dify.mode` | `chat` (`{{role ...}}` list) or `completion` (single prompt dict) | Controls Dify `prompt_template` shape & `model.mode` |
| `dify.provider` | Preserves original Dify plugin provider ID (e.g. `langgenius/openai/openai`) | Preserved unless provider prefix changes in `model:` |
| `dify.inputs` | Maps clean Handlebars names (`query`) back to Dify selectors (`1001.query`, `sys.user_id`, `context`) | Rendered back into `{{#node.var#}}` on `build` |
| `dify.message_ids` | Preserves original Dify `prompt_template[i].id` strings | Re-attached on `build` for clean round-trip diffs |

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
