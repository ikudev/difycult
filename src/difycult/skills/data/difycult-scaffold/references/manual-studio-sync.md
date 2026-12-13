# Manual Dify Studio Export & Sync (No Console API Key)

Use this playbook when `difycult info` shows `Console API: not configured` (no `DIFY_CONSOLE_TOKEN` / `DIFY_APP_ID`), or when `difycult sync pull` / `sync download` fails with 401/403/404 or a connection error.

## 1. Guide the user to export from Dify Studio

Send concise instructions like:

> Console API access isn't configured, so please export the workflow from Dify Studio and share the file path (or place it inside `dist/`):
>
> 1. Open your workflow app in **Dify Studio**.
> 2. Click the app menu (`...` / app name dropdown at the top-left) → **Export DSL** (saves `<app>.yml`) — or **Export App Package** (`.ifpkg`) if your workflow bundles custom Workflow Tools or icons.
> 3. Tell me the path to the downloaded `.yml` or `.ifpkg` file.

**Wait** for the user to provide the exported file before running `difycult scaffold import` or `difycult sync unpack`.

## 2. Import or re-sync safely

- **New local project:**
  ```bash
  difycult scaffold import <path/to/export.yml|export.ifpkg> <target_dir>
  # Add --include-tools if it's a .ifpkg v2 package bundling sub-workflow tools
  ```
- **Re-syncing an existing `studio`-authored project:**
  1. Verify `git status` is clean first (commit or stash local changes so `unpack` never silently discards unreviewed edits).
  2. Run `difycult sync unpack -C <dir> --file <path/to/export.yml|export.ifpkg>`.
  3. Run `git diff` to review exact Studio changes, delete orphan `nodes/`/`tests/` files for removed nodes, and upgrade any new `test_callable` stubs with `difycult test generate --replace-stubs`.
- **Existing `generated` (`make_template.py`) project:**
  Never run `unpack` on the root. Run `uv run python make_template.py --layout-from <export>` for canvas positions, and port structural changes manually by diffing against `difycult build --no-inject-env`.

## 3. Collaborating on `.env` without Console API

Since you don't need Console API credentials for manual sync, ask the user only for what is actually needed:
- **Local dev & unit tests only (`difycult check`):** only workflow `environment_variables` values (if injecting secrets into `dist/<name>.yml`).
- **Live E2E (`difycult eval workflow run`):** `DIFY_BASE_URL` (e.g. `https://api.dify.ai/v1`) and `DIFY_WORKFLOW_API_KEY` (found in Studio under **API Access** in the left sidebar → **API Key**).
