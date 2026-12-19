---
name: difycult-develop
description: >
  Develop, test, lint, and compile Dify Code nodes (nodes/*.py), unit tests
  (tests/test_*.py), and workflow graphs (template.yml or make_template.py).
  Use for any code change, node input/output change, prompt/branch/wiring edit,
  or build/lint error.
metadata:
  author: difycult
  license: MIT
  version: "0.3.0"
  requires:
    bins:
      - difycult
    install: "uv tool install git+https://github.com/ikudev/difycult.git"
---

# Develop Code nodes, tests, and template.yml

Before editing, run `difycult info -C <dir>` to check `authoring_mode` (`studio` vs `generated`) and workflow variables.

## 1. Studio-authored vs Generated

- **Generated (`make_template.py` exists):** Never hand-edit `template.yml` — the next script run overwrites it. Edit `make_template.py` (using `difycult.core.template_builder`) and run `uv run python make_template.py` twice (second run must be a no-op). Read `references/template-builder.md`.
- **Studio-authored (default):** Edit `template.yml`, `nodes/*.py`, and `prompts/<slug>.prompt` directly; `difycult build` compiles them into `dist/<name>.yml`.

## 2. Edit here or in Studio?

- **Edit locally (`template.yml` + `nodes/*.py`)** for:
  - Code node implementations, `variables`, and `outputs`;
  - graph wiring, `value_selector` / `variable_selector`, and `{{#...#}}` references;
  - LLM prompt text and model parameters;
  - `if-else` conditions, End `outputs`, `environment_variables` declarations;
  - HTTP Request URL, headers, and body.
- **Ask the user to edit in Studio, then re-sync (`difycult-scaffold`)** for:
  - new plugin/tool nodes or Knowledge Retrieval dataset IDs;
  - new LLM providers or models (plugin `dependencies`);
  - `iteration` or `loop` containers;
  - any node type whose field layout cannot be copied from an existing node in `template.yml`.

## 3. Code node contract (summary)

Every Code node (`nodes/<module>.py`) referenced via `code: "@file:nodes/<module>.py"` runs standalone in Dify's sandbox:

1. `def main(...) -> dict:` positional parameters must match YAML `variables` in the exact order (trailing optional args with defaults may be omitted in YAML).
2. Every `return {...}` path — **especially early error returns** — must include every key declared in YAML `outputs`.
3. Self-contained stdlib only: no imports from sibling `nodes/`, `difycult`, `os.environ`, file I/O, threads, or network calls.
4. Pair every Code node with real `unittest` cases in `tests/test_<module>.py` (`difycult test generate` + `difycult-test` skill) calling `main(**...)` with keyword arguments and asserting `set(out) == DECLARED` on error paths.
5. **No prompt generation in Code nodes:** Never build or return LLM prompt strings (`system_prompt`, `user_prompt`, instructions, etc.) as Code node outputs. Return clean data parameters only (e.g. `clean_text`, `item_count`), and write all prompt wording in `prompts/<slug>.prompt` (`difycult-prompt`). `difycult lint` rejects Code-generated prompts passed to LLM nodes.

Read `references/code-node.md` for sandbox rules, defensive parsing patterns, and test examples. Read `references/dsl-anatomy.md` for node IDs, edge handles, selectors, and editing recipes.

## 4. Inner development loop

```bash
difycult test run -C <dir>      # run tests/test_*.py (pass --node <name> to focus)
difycult lint -C <dir> --strict # static graph, selector, AST signature & return-key checks
difycult build -C <dir>         # compile template.yml + nodes/*.py -> dist/<name>.yml
```

Or run the full local gate in one command:

```bash
difycult check -C <dir> --strict
```

Done when `difycult check` passes with 0 errors and all unit tests pass. Hand off to `difycult-test` to generate or expand Code node unit tests, `difycult-prompt` to generate/edit `.prompt` files, `difycult-skill` to author/validate/evaluate Dify Agent Skills, `difycult-eval-llm` to evaluate/fix individual LLM/Agent nodes, `difycult-eval-workflow` for workflow E2E verification, or `difycult-deploy` to ship.

## References

| File | Read when |
|---|---|
| `references/code-node.md` | Writing or fixing `nodes/*.py` or `tests/test_*.py`: sandbox constraints, defensive input handling, error dict pattern, unit test conventions |
| `references/dsl-anatomy.md` | Editing `template.yml`: node IDs, edge handles, selectors, `{{#...#}}` refs, known node outputs, recipes, and linter rules |
| `references/template-builder.md` | Working in a generated workflow (`make_template.py`): `Graph`, node factories, `ref()`/`env()`, and `--layout-from` |
