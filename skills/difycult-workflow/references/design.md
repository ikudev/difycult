# Designing a Dify workflow (`.difycult-spec.md`)

Use this guide when creating a new workflow or planning a major graph change before scaffolding or editing nodes.

## Interview rounds

Ask questions in focused rounds, numbered, with a **recommended** option for each decision. Wait for the user's reply before writing `.difycult-spec.md`.

### Round 1: Inputs, outputs, and nodes

1. **Workflow trigger & Start inputs**: What fields does Start accept (`text-input`, `paragraph`, `number`, `select`, `file`, `file-list`)? Which are required?
2. **Core steps & external dependencies**: Which steps are pure Python (`code` nodes) vs Dify Studio nodes (`llm`, `http-request`, `tool`, `knowledge-retrieval`, `if-else`, `iteration`)?
   - *Rule of thumb*: Create nodes requiring Studio plugin metadata (new LLM models/providers, Knowledge Retrieval datasets, third-party tools) in Studio first, export `.yml`/`.ifpkg`, and import with `difycult scaffold import`.
3. **End outputs**: What exact output keys and types (`string`, `number`, `object`, `array[...]`) should the API return?

### Round 2: Authoring mode, secrets, and success criteria

1. **Authoring mode**:
   - **Studio-authored (`template.yml`)** *(Recommended for most workflows)*: Edit `template.yml` and `nodes/*.py` directly; supports Studio round-trips via `difycult sync pull` / `difycult scaffold unpack`.
   - **Generated (`make_template.py`)**: Build the graph programmatically with `difycult.core.template_builder.Graph`; best for large repetitive graphs maintained strictly in Python (never run `unpack` on these).
2. **Environment secrets**: Which keys belong in `environment_variables` (`[env, NAME]`, injected from `.env` on `difycult build`)?
3. **Evaluation bar**: What deterministic checks (`tests/test_*.py`) and E2E assertions (`e2e/testcases.json`) define "done"?

## `.difycult-spec.md` template

Write `.difycult-spec.md` in the workflow directory root and ask the user to approve it:

```markdown
# Workflow Spec: <workflow_name>

## Overview
- Goal: <one-sentence summary>
- Authoring mode: studio | generated

## Start Inputs
- `<var>` (`<type>`, required=<true|false>): <description>

## Graph & Nodes
1. `Start` -> ... -> `End`
- Code nodes:
  - `nodes/<module>.py` (`<Title>`): inputs `[...]`, outputs `{...}`
- Studio-managed nodes (if any): `<llm/tool/knowledge nodes>`

## End Outputs
- `<var>` (`<value_type>`): sourced from `<node>.<output>`

## Environment Variables
- `<ENV_NAME>` (`secret` | `string`): <purpose>

## Success Criteria
- Unit tests (`difycult test run`): <key behaviors & error paths>
- E2E (`difycult eval workflow run`): <core N-*, E-*, F-* cases>
```
