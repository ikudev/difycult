---
name: difycult-deploy
description: >
  Run preflight checks, deploy a difycult workflow to Dify (Console API upload
  or guided manual Studio cooperation when Console API keys are absent), remind
  the user to Publish, and verify the published version. Run when the user asks
  to deploy, release, sync changes to Studio, or push a workflow.
metadata:
  author: difycult
  license: MIT
  version: "0.5.0"
  requires:
    bins:
      - difycult
    install: "uv tool install difycult"
---

# Deploy a workflow to Dify

Deploying overwrites the app's draft on a shared Dify instance. **Never run `difycult deploy` (without `--dry-run`) or `difycult sync upload` without the user's explicit confirmation** naming the target app.

## 1. Preflight (offline, safe)

```bash
git status --short
git rev-parse --short HEAD
difycult info -C <dir>
difycult deploy -C <dir> --dry-run
```

`difycult deploy --dry-run` runs `test` -> `lint` -> `build` (`dist/<name>.yml`) without calling the Console API. Stop on any failure.

**Env injection:** `build` injects workflow `environment_variables` values from `.env` (keys starting with `DIFY_` are skipped) into `dist/<name>.yml`. An import replaces **every** environment variable in the app's draft, so a variable with no value in the file erases the value stored in Dify, even if it was already set in Studio.

- `deploy` and `sync upload` stop and name any variable with no value; `deploy --dry-run` only warns. Ask the user to fill in `.env`. Pass `--allow-empty <NAME>` only for a variable the user confirms should be empty.
- **Never use `--no-inject-env` to update an app because its secrets are already set in Studio.** Use it only for a file that goes to someone else (`difycult build -C <dir> --no-inject-env`), and tell them to enter every variable after importing and before publishing.

## 2. Check API readiness & choose route

Check `difycult info -C <dir>` (`Console API: ready | not configured` and `Workflow API: ready | not configured`):

> **Local-env guard:** If `.env` currently points `DIFY_BASE_URL` / `DIFY_CONSOLE_API_URL` to `127.0.0.1` (from `difycult-local-env`) and the user wants to deploy to a remote/production Dify instance, restore `.env.remote.bak` (or switch URLs/keys) and confirm the target app before uploading.

**Route A — Console API** (only when `Console API: ready` and user confirms):

```bash
difycult deploy -C <dir> --app-id <id>
# or upload an already-built .yml/.ifpkg directly:
difycult sync upload -C <dir> --app-id <id>
```

Check the printed status:
- `completed`: the draft was replaced.
- `completed-with-warnings`: relay every warning to the user.
- `pending`: **nothing was applied** (usually a DSL version mismatch waiting for confirmation). Switch to Route B.
- HTTP / connection error: the instance likely does not expose the Console API. Switch to Route B without retrying.

**Route B — Manual Studio Cooperation** (whenever Console API is **not configured**, unreachable, or `pending`):

Read `references/manual-studio-handoff.md` and cooperate step-by-step with the user:
1. Tell the user clearly that Console API access is not configured/available, so you need their help to import and publish in Dify Studio.
2. Give them the exact **absolute path** to the compiled DSL file (`dist/<name>.yml`) and whether secrets were injected or omitted (`--no-inject-env`).
3. Give clear instructions to open the **existing** app in Dify Studio → **Import DSL** over it (not "Create from DSL"), confirm any DSL version prompt, verify Environment Variables if needed, and click **Publish**.
4. **Stop and wait** for the user to confirm it is imported and published before running verification.

## 3. Post-deploy verification

After the user confirms the app is published:

- **If `Workflow API: ready`** (in `difycult info`): hand off to `difycult-eval-workflow` and run targeted E2E cases covering the change (with `expect_nodes` naming added/modified nodes):
  ```bash
  difycult e2e run -C <dir> --case <id>
  ```
  If an expected node "did not run", the published version in Studio is still stale — return to the **Publish** reminder instead of debugging local code.
- **If `Workflow API` is also not configured**: ask the user to run a quick test in Studio's **Run / Preview** panel using inputs from `e2e/testcases.json` and paste any run outputs or error trace back so you can analyze and fix if needed.

## 4. Report

Report clearly:
- workflow name and commit hash released;
- route used (`Console API` or `Manual Studio cooperation`) and upload/import status;
- E2E (or Studio Run) verification results (`passed/total` + run directory);
- any skipped steps or warnings.

Never print or paste the contents of `dist/<name>.yml`.

## References

| File | Read when |
|---|---|
| `references/manual-studio-handoff.md` | `Console API` is not configured or fails: step-by-step user instructions for Studio Import DSL, env variables, Publish, and manual verification |
