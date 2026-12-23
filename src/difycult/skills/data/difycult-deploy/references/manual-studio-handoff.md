# Manual Dify Studio Cooperation (No Console API Key)

Use this playbook whenever `difycult info` shows `Console API: not configured` (no `DIFY_CONSOLE_TOKEN` / `DIFY_APP_ID`), when a self-hosted Dify instance does not expose the Console API to scripts, or when `difycult sync upload` returns `pending`.

Your goal is to make the manual step effortless and error-free for the user, then wait for their confirmation before verifying.

## 1. Prepare the right compiled DSL file

Choose `--inject-env` vs `--no-inject-env` deliberately:

- **Default (`difycult deploy --dry-run` / `difycult build`)**: injects workflow `environment_variables` from `.env` into `dist/<name>.yml`. Use this to update the user's own app. If `deploy --dry-run` warns about variables with no value, have the user fill them in in `.env` and build again: importing the file replaces the values stored in Studio with empty ones.
- **Shared file (`difycult build --no-inject-env`)**: leaves `environment_variables` values blank so the file holds no secrets. Use it only for a file that goes to someone else. Importing it over an existing app erases the values already set there, so every variable must be entered again under **Environment Variables** before publishing.

Always tell the user the **exact absolute path** of `dist/<name>.yml`.

## 2. Hand-off checklist to send the user

Send a concise checklist like this (adapt app name, file path, and env note):

> Console API credentials aren't configured, so please import and publish the compiled DSL in Dify Studio:
>
> 1. **Open your existing app** in Dify Studio (do **not** use "Create from DSL" on the home screen — creating a new app changes the app ID and `DIFY_WORKFLOW_API_KEY`).
> 2. Open the app's top menu (`...` / app dropdown) → **Import DSL** → upload `<absolute_path_to_dist/<name>.yml>`.
> 3. If Studio shows a **DSL version mismatch / confirmation** dialog, review the warning and confirm **Import**.
> 4. Check **Environment Variables** (top-right in Orchestrate) to ensure required keys are populated (`<list env names if any>`).
> 5. Click **Publish** → **Update** (E2E and the Workflow API run the *published* version, not the draft).
>
> Let me know once it's published and I'll run the verification tests!

## 3. Resume after the user confirms

- **If `Workflow API: ready`** (`DIFY_BASE_URL` + `DIFY_WORKFLOW_API_KEY` set):
  Run targeted E2E cases (`difycult e2e run -C <dir> --case ...`).
  If `difycult e2e analyze` reports `stale_published_app` (`node '...' did not run`), ask the user to confirm they clicked **Publish → Update** after importing (not just Save/Import).
- **If `Workflow API` is also not configured**:
  Give the user concrete test inputs from `e2e/testcases.json` (`N-01`, `E-01`, etc.) to paste into Dify Studio's **Run** panel, and ask them to share the output or any failing node's error/inputs so you can inspect and fix locally.
