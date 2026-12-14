# Generated workflows (`make_template.py` + `template_builder`)

If `make_template.py` exists in the workflow directory, `template.yml` is **generated**. Never edit `template.yml` directly and never run `unpack` / `sync pull` on the root directory.

## Editing `make_template.py`

`make_template.py` imports `difycult.core.template_builder`:

- `Graph(app_name=..., id_prefix=...)`: manages nodes, edges, and layout.
- `g.code(num, title, file, [(arg, selector, type)], {output: type})`: creates a Code node pointing to `@file:nodes/<file>`.
- `g.llm(..., memory=...)`, `g.answer(num, title, answer)`, `g.assigner(num, title, items)`, `g.tool(...)`, `g.if_else(...)`, `g.document_extractor(...)`: node factories (including Chatflow `answer` / `assigner` nodes).
- `conversation_variables(entries, namespace)` and `conv(name)`: declare `workflow.conversation_variables` and emit `{{#conversation.<name>#}}`.
- **Single-model apps (`chat`, `agent-chat`, `completion`)**: use `build_model_config_dsl(app_name, mode=..., prompt_file="pre_prompt", user_input_form=[user_input_field(...)], agent_tools=[agent_tool(...)])` + `dump_template(dsl, out_path)`.
- `g.add(num, data, x, y)`: add any other node type with `data` copied from a Studio export (`load_dsl` / `load_tool_shapes`).
- `g.connect(src, dst, handle)`: wire edges (`handle` defaults to `"source"`).
- `ref(id, var)`, `env(NAME)`, and `conv(NAME)`: emit `{{#<id>.<var>#}}`, `{{#env.NAME#}}`, and `{{#conversation.NAME#}}` template references.

## Rules

1. Give every new node an unused `num`, and **never renumber existing nodes** (node IDs are `<id_prefix><num:09d>`).
2. Run `uv run python make_template.py` twice; the second run must change nothing (idempotent output).
3. Then run `difycult check -C <dir> --strict`.

## Updating canvas layout from Studio

If someone rearranged nodes on the canvas in Dify Studio:

1. Export the workflow (`.yml`/`.yaml` or `.ifpkg`).
2. Run `uv run python make_template.py --layout-from <export.yml|export.ifpkg>` (or `extract_layout(...)` into `layout.json`).
3. Port any graph structure changes into `make_template.py` by comparing the Studio export against a fresh `difycult build --no-inject-env`.
