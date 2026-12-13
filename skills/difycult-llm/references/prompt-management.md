# Managing LLM prompts as files (`prompts/<slug>/<role>.md`)

## 1. Layout & `template.yml` contract

`difycult scaffold import`, `difycult scaffold unpack`, `difycult sync pull`, and `difycult llm extract` externalize each LLM node's `prompt_template` messages into Markdown files:

```text
my-dify-workflow/
├── template.yml
└── prompts/
    └── l1_summarize/
        ├── system.md
        └── user.md
```

In `template.yml`:

```yaml
data:
  type: llm
  title: Summarize
  prompt_template:
    - id: "..."
      role: system
      text: "@file:prompts/l1_summarize/system.md"
    - id: "..."
      role: user
      text: "@file:prompts/l1_summarize/user.md"
```

Completion-mode LLM nodes using a dict `prompt_template: {text: ...}` extract to `prompts/<slug>/prompt.md`.

- **Re-unpacking preserves paths:** Existing `@file:prompts/...` paths are matched by `(node_id, message_id)` so custom filenames survive `difycult sync unpack` / `difycult sync pull`.
- **Linting:** `difycult lint` verifies every `@file:prompts/...` target exists and validates every `{{#node_id.output#}}` and `{{#env.NAME#}}` placeholder **inside** the `.md` files.
- **Building:** `difycult build` inlines each `@file:prompts/...` file back into `dist/<name>.yml` before uploading or importing into Dify Studio.

## 2. Placeholders inside prompt files

Keep Dify placeholder syntax exact inside `prompts/<slug>/*.md`:
- Upstream node outputs: `{{#1733040000001.text#}}`
- Start variables: `{{#1001.query#}}`
- System variables: `{{#sys.user_id#}}`
- Workflow environment variables: `{{#env.LOCALE#}}`

`difycult llm status` prints the extracted input aliases for each node (for example `query`, `raw_text`, or `n1002_text` when two upstream nodes share a variable name).

## 3. Generated workflows (`make_template.py`)

In a `make_template.py` workflow (`difycult.core.template_builder`), read prompt files when generating `template.yml` or pass `@file:prompts/<slug>/<role>.md` strings to `g.llm(...)` so `difycult build` inlines them and `difycult llm run` evaluates them directly.
