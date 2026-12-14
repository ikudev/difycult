# Generating E2E test cases and input fixtures

## 1. Start with `difycult e2e generate`

Run `difycult e2e generate -C <dir>` (or `--dry-run` to preview, `--merge` to preserve hand-written cases):

- Reads `template.yml` (`app.mode`, `start` variables or `model_config.user_input_form`, `select` options, `max_length`, `allowed_file_types`, `allowed_file_extensions`, `conversation_variables`, `agent_mode.tools`, and `end`/`answer` nodes).
- Creates minimal valid placeholder fixtures in `e2e/input/` for `file` and `file-list` variables.
- Generates baseline cases (`N-01`, `select` variants `N-02`+, `T-01` for tool-equipped Agents, multi-turn `C-01` for conversational apps, `B-01`, `E-01`, and `F-01` when files exist).

Treat generated cases as a **structural starter**, then tailor inputs, matchers, and `expect_nodes` / `expect_nodes_absent` to match `e2e/test_spec.md`.

## 2. Crafting realistic synthetic input fixtures (`e2e/input/`)

All files in `e2e/input/` and `e2e/testcases.json` are committed to Git:

- **Never use real customer PII, production secrets, or API keys.** Use clearly fictional names, IDs, emails (`alice@example.com`), and synthetic payloads.
- **Keep fixtures small** so uploads and git clones stay fast.
- **Text / structured inputs** (`.txt`, `.md`, `.csv`, `.json`): generate small, self-contained fixtures matching the schema your workflow expects (including UTF-8 edge cases, empty rows, or malformed JSON for `E-` cases).
- **Binary inputs** (PDFs with real text/tables, real photos, audio/video clips): `e2e generate` writes minimal empty-page `.pdf` or 1x1 `.png` placeholders only to satisfy upload schema validation. For domain-specific parsing/OCR/vision tests, **ask the user to place or supply scrubbed sample files** under `e2e/input/` rather than fabricating unreadable binaries.

## 3. Designing case categories & assertions

- **`N-` (Normal)**: cover primary happy path plus each meaningful `select` mode. Assert expected deterministic fields and LLM output structure (`type`, `exists`, `len_gte`, `in`, `contains`).
- **`B-` (Boundary)**: omit optional Start variables; test `0`, `1`-char strings, strings near `max_length`, and single-item vs empty lists.
- **`E-` (Error & branch)**: trigger each `if-else`, `question-classifier`, and `fail-branch` path, plus malformed upstream payloads. Use `expect_nodes` and `expect_nodes_absent` to prove the intended branch executed.
- **`F-` (File)**: test each allowed `type` (`document`, `image`, `audio`, `video`, `custom`) and `file-list` arrays.

## 4. Validate offline before spending API quota

```bash
difycult e2e validate -C <dir>
```

Confirm every `local_path` exists under `e2e/input/`, every `case_id` is unique, and `--dry-run` prints `passed` for every case before asking the user to run live cases.
