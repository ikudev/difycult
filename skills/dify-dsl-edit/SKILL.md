---
name: dify-dsl-edit
description: Edit a difycult workflow's template.yml (Dify DSL) - add, remove or rewire nodes, change a node's inputs/outputs, prompts, branches, End outputs or environment variables - and lint it. Use whenever a change touches template.yml rather than only node Python code.
---

# Edit template.yml

## First: is template.yml generated?

If `make_template.py` exists in the workflow directory, `template.yml` is **generated**. Don't edit it, because the next run overwrites it. Instead:

1. Edit `make_template.py` (and any prompt or schema files it reads). It uses `difycult.core.template_builder`:
   - `g.code(num, title, file, [(arg, selector, type)], {output: type})`;
   - `g.llm(...)`, `g.tool(...)`, `g.if_else(...)`, `g.document_extractor(...)`;
   - `g.add(num, data, x, y)` for any other node type, with `data` copied from a Studio export;
   - `g.connect(src, dst, handle)`;
   - `ref(id, var)` and `env(NAME)` for `{{#...#}}` text.
2. Give a new node an unused `num`, and never renumber existing nodes: the id is `<id_prefix><num:09d>`.
3. Run `uv run python make_template.py` twice; the second run must change nothing. Then lint and build as below.
4. The rules in the rest of this skill (anatomy, references, edge handles) describe what the script must produce.

If someone changed the canvas layout in Studio, export it (`.yml`/`.yaml` or `.ifpkg`) and run `make_template.py --layout-from <export.yml|export.ifpkg>`. Graph changes made in Studio must be ported into the script by hand; `difycult unpack` must not be used on a generated workflow.

## Studio-authored workflows

`template.yml` holds the Dify graph. `nodes/*.py` holds only the Code node bodies. You can edit the YAML directly; `difycult build` re-emits it with the code inlined.

## Edit here or in Studio?

- **Edit the YAML** for:
  - Code nodes and their variables or outputs;
  - wiring and value selectors;
  - LLM prompt text and model parameters;
  - if-else conditions;
  - End outputs;
  - environment variables;
  - HTTP Request URL, headers and body.
- **Ask the user to do it in Studio, then re-sync** (`dify-workflow-import` skill) for:
  - new tool or plugin nodes;
  - knowledge retrieval (dataset ids);
  - new LLM providers or models (plugin `dependencies`);
  - iteration or loop containers;
  - anything whose field layout you can't copy from an existing node in this file.

Guessed fields fail at import time, or worse, import fine and break at runtime.

## Anatomy

```yaml
workflow:
  environment_variables:   # [{name, value: '', value_type: secret|string|number, selector: [env, NAME], id, description}]
  graph:
    nodes:                 # [{id, type: custom, data: {type, title, ...}, position, width, height, ...}]
    edges:                 # [{id, source, sourceHandle, target, targetHandle: target, type: custom, data: {sourceType, targetType, ...}}]
```

- **Node `id`**: a unique string, conventionally a 13-digit millisecond timestamp such as `'1733040000001'`. **Never change an existing id.** References point at ids, and `difycult unpack` maps node files by id.
- **Edges**: `id` is `<source>-<sourceHandle>-<target>-target`. `sourceHandle` is `source` for ordinary nodes. An if-else node uses the case's `case_id` (often `'true'`) for each case and `'false'` for the else branch; a question classifier uses the class id. Set `data.sourceType` and `data.targetType` to the two nodes' `data.type`.
- **References**: in structured fields, `value_selector: [<node id>, <output>]`. Inside text (prompts, templates, HTTP bodies), `{{#<node id>.<output>#}}`. System values use `sys` (`[sys, files]`, `{{#sys.user_id#}}`), and environment variables use `env` (`[env, NAME]`, `{{#env.NAME#}}`).
- **Outputs you can reference**:
  - Start: its `variables`.
  - Code: its `outputs` keys.
  - HTTP Request: `body`, `status_code`, `headers`, `files`.
  - Template: `output`.
  - LLM: `text` (plus `structured_output` when enabled).
  - Other node types: copy from an existing reference in this file, or ask.
- **Position**: give a new node a `position` and `positionAbsolute` that don't overlap other nodes (roughly +300 x per step). The layout is cosmetic but makes the user's Studio view readable.

## Recipes

**Add a Code node between A and B**

1. Copy an existing Code node block and give it a new `id`, `title` and position.
2. Set `code: "@file:nodes/<module>.py"`, its `variables` (selectors into A's outputs) and its `outputs`.
3. Replace edge A→B with A→new and new→B. Update both edge ids and `sourceType`/`targetType`.
4. Repoint any of B's selectors that should now read the new node.
5. Create `nodes/<module>.py` and `tests/test_<module>.py` (`dify-code-node` skill).

**Rename or remove a Code node output**

1. Search the file for the node id; every `value_selector` and `{{#id.output#}}` that uses the old name must change.
2. Check the End node's `outputs` too. Renaming an End output changes the API response, so update `e2e/testcases.json` as well.

**Add an environment variable**

1. Append an entry to `environment_variables` with `value: ''`, `selector: [env, NAME]` and a fresh uuid `id`. Use `value_type: secret` for keys.
2. Add `NAME=` to `.env.example`, and ask the user for the real value for `.env`. `difycult build` injects it into `dist/` only.

**Delete a node**

1. Remove the node, every edge touching it, and every reference to it.
2. Delete its `nodes/` and `tests/` files.

## Formatting

Don't reformat the whole file or reorder keys: small diffs are reviewable. Ids and selector elements that look numeric must stay quoted strings. If a hand edit leaves the file messy, `difycult unpack` from a fresh `difycult build --no-inject-env` output re-emits it in canonical form, but only on a committed tree, because it rewrites `nodes/` too.

## Lint, then build

```bash
difycult lint              # --strict: warnings fail too
difycult check             # runs test + lint + build
```

**The linter reports errors for:**

- duplicate node ids;
- edges to missing nodes;
- references to missing nodes, or to outputs that a Code, Start, HTTP or Template node doesn't declare;
- `env.X` references not in `environment_variables`;
- a missing `@file` target;
- `main()` arguments that differ from the YAML variables;
- `return {...}` literals missing declared outputs;
- environment variable values committed in the template.

**It warns about:**

- undeclared returned keys;
- nodes with no incoming edge.

It can't check LLM, tool or other node outputs, dynamically built return dicts, or anything Dify validates only at import time. A clean lint is necessary but not sufficient: E2E is the real check.
