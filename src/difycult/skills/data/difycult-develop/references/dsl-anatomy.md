# Dify DSL anatomy (`template.yml`)

## Structure

```yaml
# Graph apps (`workflow`, `advanced-chat`)
app:
  mode: workflow           # or 'advanced-chat' for Chatflows
workflow:
  conversation_variables:  # Chatflow only: [{id, name, value, value_type, selector: [conversation, NAME], description}]
  environment_variables:   # [{name, value: '', value_type: secret|string|number, selector: [env, NAME], id, description}]
  graph:
    nodes:                 # [{id, type: custom, data: {type, title, ...}, position, width, height, ...}]
    edges:                 # [{id, source, sourceHandle, target, targetHandle: target, type: custom, data: {sourceType, targetType, ...}}]

# Single-model apps (`chat`, `agent-chat`, `completion`)
app:
  mode: agent-chat         # 'chat' | 'agent-chat' | 'completion'
model_config:
  model: {provider: openai, name: gpt-4o-mini, mode: chat, completion_params: {}}
  pre_prompt: "@file:prompts/pre_prompt.prompt"
  user_input_form: [{text-input: {variable: topic, label: topic, required: false, default: ""}}]
  agent_mode: {enabled: true, strategy: function_call, max_iteration: 5, tools: []}

# Roster Agent apps (`agent`, `format: dify.roster-agent`)
app:
  mode: agent
agent:
  package_ref: agent_1
agent_packages:
  agent_1:
    soul:
      prompt: {system_prompt: "@file:prompts/agent.prompt"}
      config_skills: [{name: sample-skill, file_kind: tool_file, file_id: "@dir:skills/sample-skill", is_missing: false}]
    workspace_skills: []
```

- **Node `id`**: a unique string, conventionally a 13-digit millisecond timestamp such as `'1733040000001'`. **Never change an existing id.** References point at ids, and `difycult scaffold unpack` maps node files by id.
- **Edges**: `id` is `<source>-<sourceHandle>-<target>-target`. `sourceHandle` is `source` for ordinary nodes. An `if-else` node uses the case's `case_id` (often `'true'`) for each case and `'false'` for the else branch; a `question-classifier` uses the class id. Set `data.sourceType` and `data.targetType` to the two nodes' `data.type`.
- **References**: in structured fields, `value_selector: [<node id>, <output>]`. Inside text (prompts, templates, Answer text, HTTP bodies), `{{#<node id>.<output>#}}`. System values use `sys` (`[sys, query]`, `[sys, files]`, `{{#sys.user_id#}}`), environment variables use `env` (`[env, NAME]`, `{{#env.NAME#}}`), and Chatflow session state uses `conversation` (`[conversation, NAME]`, `{{#conversation.NAME#}}`).
- **Outputs you can reference**:
  - `start`: its `variables`.
  - `code`: its `outputs` keys.
  - `http-request`: `body`, `status_code`, `headers`, `files`.
  - `template-transform`: `output`.
  - `llm`: `text` (plus `structured_output` when enabled).
  - Other node types: copy from an existing reference in `template.yml`, or ask the user to wire in Studio.
- **Position**: give a new node a `position` and `positionAbsolute` that don't overlap other nodes (roughly `+300` x per step).

## Recipes

### Add a Code node between A and B

1. Copy an existing Code node block and give it a new `id`, `title`, and position.
2. Set `code: "@file:nodes/<module>.py"`, its `variables` (selectors into A's outputs), and its `outputs`.
3. Replace edge `A->B` with `A->new` and `new->B`. Update both edge `id`s and `sourceType`/`targetType`.
4. Repoint any of B's selectors that should now read the new node.
5. Create `nodes/<module>.py` and `tests/test_<module>.py` (`references/code-node.md`).

### Rename or remove a Code node output

1. Search `template.yml` for the node id; every `value_selector` and `{{#id.output#}}` that uses the old name must change.
2. Check the End node's `outputs` too. Renaming an End output changes the API response, so update `e2e/testcases.json` as well.

### Add an environment variable

1. Append an entry to `environment_variables` with `value: ''`, `selector: [env, NAME]`, and a fresh UUID `id`. Use `value_type: secret` for keys.
2. Add `NAME=` to `.env.example`, and ask the user for the real value for `.env`. `difycult build` injects it into `dist/` only.

### Delete a node

1. Remove the node, every edge touching it, and every reference to it.
2. Delete its `nodes/` and `tests/` files.

## Formatting

Don't reformat the whole file or reorder keys: small diffs are reviewable. Ids and selector elements that look numeric must stay quoted strings. If a hand edit leaves the file messy, `difycult scaffold unpack` from a fresh `difycult build --no-inject-env` output re-emits it in canonical form — only on a clean git tree, because it rewrites `nodes/` too.

## What `difycult lint` checks

**Errors:**

- duplicate node ids;
- edges to missing nodes;
- references to missing nodes, or to outputs that a Code, Start, HTTP, or Template node doesn't declare;
- `env.X` references not in `environment_variables`;
- `conversation.X` references missing from `workflow.conversation_variables` or used in non-chatflow `workflow` mode;
- Chatflow/Workflow mode mismatches (`end` node or missing `answer` node in `advanced-chat`, or `answer` node in `workflow`);
- `model_config` (`chat`, `agent-chat`, `completion`) mismatches: top-level `workflow` section alongside `model_config`, missing `model.provider`/`name`, duplicate/invalid `user_input_form` entries, `agent_mode.enabled` mismatch with `agent-chat` vs `chat`/`completion`, invalid `agent_mode.strategy` (`function_call`/`react`), incomplete `agent_mode.tools` entries, or `pre_prompt` variables not declared in `user_input_form` / `input.default` / `dify.inputs`;
- missing `@file` target (`nodes/*.py`, `prompts/*.prompt`, or `config_files`);
- invalid `@dir:` Agent Skill (`SKILL.md` frontmatter `name`/`description`, missing referenced files, invalid `scripts/*.py`, or `template.yml` name mismatch);
- invalid Dotprompt frontmatter/Handlebars, raw `{{#...#}}` in `.prompt` body, or unmapped `dify.inputs` / `{{@env.NAME}}` references in `prompts/*.prompt`;
- Code nodes generating/passing prompt outputs (`prompt`, `system_prompt`, `user_prompt`, etc.), generating entire `system` messages, or acting as instructionless pass-throughs into LLM nodes;
- `main()` arguments that differ from YAML `variables`;
- `return {...}` dict literals missing declared `outputs`;
- environment variable values committed in `template.yml`.

**Warnings (become errors with `--strict`):**

- undeclared returned keys;
- nodes with no incoming edge;
- inline `code:` or inline LLM `prompt_template` text instead of `@file:`.

`lint` cannot statically check LLM, tool, or other node outputs, dynamically built return dicts, or anything Dify validates only at import time. Run `difycult e2e run` to verify runtime behavior in Dify.
