# Generated workflows (`make_template.py` + `template_builder`)

If `make_template.py` exists in the workflow directory, `template.yml` is **generated**. Never edit `template.yml` directly and never run `unpack` / `sync pull` on the root directory.

## Editing `make_template.py`

`make_template.py` imports `difycult.core.template_builder`:

- `Graph(app_name=..., id_prefix=...)`: manages nodes, edges, and layout.
- `g.code(num, title, file, [(arg, selector, type)], {output: type})`: creates a Code node pointing to `@file:nodes/<file>`.
- `g.llm(...)`, `g.tool(...)`, `g.if_else(...)`, `g.document_extractor(...)`: node factories.
- `g.add(num, data, x, y)`: add any other node type with `data` copied from a Studio export (`load_dsl` / `load_tool_shapes`).
- `g.connect(src, dst, handle)`: wire edges (`handle` defaults to `"source"`).
- `ref(id, var)` and `env(NAME)`: emit `{{#<id>.<var>#}}` and `{{#env.NAME#}}` template references.

## Rules

1. Give every new node an unused `num`, and **never renumber existing nodes** (node IDs are `<id_prefix><num:09d>`).
2. Run `uv run python make_template.py` twice; the second run must change nothing (idempotent output).
3. Then run `difycult check -C <dir> --strict`.

## Updating canvas layout from Studio

If someone rearranged nodes on the canvas in Dify Studio:

1. Export the workflow (`.yml`/`.yaml` or `.ifpkg`).
2. Run `uv run python make_template.py --layout-from <export.yml|export.ifpkg>` (or `extract_layout(...)` into `layout.json`).
3. Port any graph structure changes into `make_template.py` by comparing the Studio export against a fresh `difycult build --no-inject-env`.
