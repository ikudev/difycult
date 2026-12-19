---
name: difycult-scaffold
description: >
  Create a blank difycult workflow directory, import an exported Dify DSL
  (.yml/.yaml) or App Package (.ifpkg), pull from the Dify Console API, or
  cooperate with the user to export/re-sync Studio changes manually when Console
  API credentials are absent. Use when initializing a workflow, importing a
  Studio export, or syncing Studio changes.
metadata:
  author: difycult
  license: MIT
  version: "0.3.0"
  requires:
    bins:
      - difycult
    install: "uv tool install git+https://github.com/ikudev/difycult.git"
---

# Scaffold, import, and sync a Dify workflow

Goal: end with a clean workflow directory (`./` or `-C <dir>`) holding `template.yml`, readable `nodes/*.py`, unit tests in `tests/`, `e2e/`, and `.env`, with `difycult check --no-inject-env` passing.

## 1. Choose how to initialize

Check `difycult info` if working in an existing directory (`Console API: ready | not configured`).

**A. Blank app (`workflow`, `chatflow`, `chatbot`, `agent`, `agent-v2`, or `completion`):**

```bash
difycult create my-wf                     # workflow: Start -> Main Code -> End
difycult create my-chatflow --mode chatflow # advanced-chat: Start -> Main Code -> Answer
difycult create my-bot --mode chatbot     # chat (model_config + prompts/pre_prompt.prompt)
difycult create my-agent --mode agent     # agent-chat (model_config + agent_mode + prompt)
difycult create my-agent-v2 --mode agent-v2 # roster agent (app.mode: agent + prompts/agent.prompt + skills/)
difycult create my-comp --mode completion # completion (model_config + prompts/pre_prompt.prompt)
```

**B. From an exported Studio file (`.yml`/`.yaml` DSL or `.ifpkg` App Package):**

If the user has not exported a file yet (and Console API is not configured), guide them through **Manual Studio Export** (`references/manual-studio-sync.md`), wait for the file path, then run:

```bash
difycult scaffold import path/to/export.ifpkg my-wf
# or:
difycult create my-wf --from path/to/export.yml
# or inside an existing directory:
difycult scaffold unpack -C my-wf --file path/to/export.yml
```

If a `.ifpkg` v2 archive bundles dependent Workflow Tools, pass `--include-tools` to unpack them under `tools/`.

**C. From the Dify Console API (only when `Console API: ready` and user confirms):**

Requires `DIFY_CONSOLE_TOKEN` and `DIFY_APP_ID` (or `--app-id`) in `.env` or shell:

```bash
difycult sync pull -C my-wf --app-id <app-id>
```

If this fails with 401/403/404 or a connection error, switch to Route B (`references/manual-studio-sync.md`) instead of retrying.

## 2. Directory layout created

- `template.yml` — app DSL (`workflow` / `advanced-chat` graph, or `chat` / `agent-chat` / `completion` `model_config` with `pre_prompt: "@file:prompts/pre_prompt.prompt"`). In graph apps, Code node bodies use `@file:nodes/n<k>_<slug>.py`, LLM `prompt_template` uses `@file:prompts/l<k>_<slug>.prompt`, and environment variable `value` fields are blanked.
- `nodes/*.py` and `nodes/__init__.py` — standalone sandbox-ready Code nodes (graph apps only).
- `prompts/*.prompt` — standalone Google Dotprompt files (`prompts/pre_prompt.prompt` for `model_config` apps, `prompts/agent.prompt` for Roster Agents, `prompts/l<k>_<slug>.prompt` for graph LLM nodes, `prompts/a<k>_<slug>.prompt` for Agent/Agent V2 nodes).
- `skills/**/SKILL.md` — extracted or authored Dify Agent Skills for Roster Agents (`dify.roster-agent`) and Agent V2 workflow nodes (`agent_node_kind: dify_agent`), wired via `@dir:skills/...` in `template.yml`.
- `assets/` — extracted `config_files` and icons from `.ifpkg` archives.
- `tests/test_<module>.py` — `unittest` files (graph apps only; `unpack` generates minimal `callable(main)` stubs — upgrade with `difycult test generate --replace-stubs`).
- `e2e/testcases.json`, `e2e/input/`, `e2e/output/`.
- `dist/` and `.gitignore` (ignoring `.env`, `dist/*.yml`, `dist/*.yaml`, `dist/*.ifpkg`, and `e2e/output/`).
- `.env.example` (plus `.env` copied from it if none existed).

## 3. Make the imported workflow workable

1. **Rename unreadable node files.** Non-ASCII node titles become `nodes/n<k>_node_<id>.py`. Pick descriptive snake_case names, then:
   - rename `nodes/<old>.py` to `nodes/<new>.py`;
   - update `code: "@file:nodes/<new>.py"` in `template.yml`;
   - rename `tests/test_<old>.py` to `tests/test_<new>.py` and update `from nodes.<old> import main`.
   Re-unpacking preserves renamed paths because nodes are matched by node `id`.
2. **Configure `.env`.** Ask the user for values (never invent keys or commit `.env`):
   - `DIFY_BASE_URL` (Service API base including `/v1`)
   - `DIFY_WORKFLOW_API_KEY` (`app-...` from API Access)
   - `DIFY_CONSOLE_API_URL`, `DIFY_CONSOLE_TOKEN`, `DIFY_APP_ID` (optional — only if using Console API)
   - Workflow `environment_variables` required by nodes.
3. **Verify baseline:**

```bash
difycult test status -C <dir>
difycult test generate -C <dir> --replace-stubs
difycult test run -C <dir>
difycult lint -C <dir>
difycult build -C <dir> --no-inject-env --out /tmp/check.yml
```

Report any lint errors in a freshly imported Studio app to the user before editing — they are real bugs already present in Studio (such as error paths omitting declared outputs).
4. **Hand off:**
   - To generate or expand unit tests for unpacked Code nodes: invoke `difycult-test`.
   - To author or extract Dotprompt files (`prompts/*.prompt`): invoke `difycult-prompt`.
   - To author, validate, or evaluate Dify Agent Skills (`skills/**/SKILL.md`): invoke `difycult-skill`.
   - To generate LLM/Agent evals and tune/fix prompts: invoke `difycult-eval-llm`.
   - To edit nodes or DSL: invoke `difycult-develop`.
   - To generate/validate/run workflow E2E cases: invoke `difycult-eval-workflow`.

## 4. Re-sync after Studio edits

Check `difycult info -C <dir>` first:

- **Generated workflows (`authoring_mode: generated`, `make_template.py` exists):** **Never** run `unpack` or `sync pull` into the root. For layout-only updates, run `uv run python make_template.py --layout-from <export.yml|export.ifpkg>`. Port graph edits into `make_template.py` by comparing the export against a fresh `difycult build --no-inject-env`.
- **Studio-authored workflows (`authoring_mode: studio`):**
  `unpack` overwrites `template.yml` and `nodes/*.py` with the Studio export.
  1. Ensure `git status` is clean (ask whether local changes should win; commit or stash first).
  2. If `Console API: ready`, run `difycult sync pull -C <dir>` with user approval; otherwise ask the user to export the latest `.yml` / `.ifpkg` from Studio (`references/manual-studio-sync.md`) and run `difycult sync unpack -C <dir> --file <export>`.
  3. Inspect `git diff`:
     - Rename any new `n<k>_*.py` files and upgrade stub tests via `difycult test generate --replace-stubs` (`difycult-test`).
     - Remove orphan `nodes/` and `tests/` files for deleted nodes.
     - Restore custom comments in `.env.example` if needed and add any new variable names to `.env`.
  4. Run `difycult check -C <dir>` and commit (`sync workflow from Studio`).

## References

| File | Read when |
|---|---|
| `references/manual-studio-sync.md` | Console API is unconfigured or fails: guiding the user to export `.yml`/`.ifpkg` from Dify Studio and collaborate on `.env` setup |
