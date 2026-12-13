---
name: difycult-deploy
description: >
  Run preflight checks, deploy a difycult workflow to Dify (Console API upload
  or manual Studio import), remind the user to Publish, and verify the published
  version with E2E. Run only when the user explicitly asks to deploy or release.
metadata:
  author: difycult
  license: MIT
  version: "0.1.0"
  requires:
    bins:
      - difycult
    install: "uv tool install git+https://github.com/ikudev/difycult.git"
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

**Env injection:** `build` injects workflow `environment_variables` values from `.env` (keys starting with `DIFY_` are skipped) into `dist/<name>.yml`. If handing the file to someone else to import manually, build with `--no-inject-env` (`difycult build -C <dir> --no-inject-env`) so secrets stay out of the YAML.

## 2. Approval gate & ship route

Present the preflight summary (commit hash, target app ID from `.env`, build output path, `Console API: ready | not configured`) and ask the user to confirm before uploading.

**Route A — Console API** (when `Console API: ready` and user confirms):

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

**Route B — Manual Studio import** (when Console API is unconfigured/unavailable or `pending`):

Tell the user:
1. the exact path to `dist/<name>.yml`;
2. to open the **existing** app in Dify Studio and use **Import DSL** over it (do not create a new app, which changes the app ID and API key).

**Both routes:** Remind the user to click **Publish** in Dify Studio. The Workflow API and `difycult eval run` execute the published version, not the draft.

## 3. Post-deploy verification

After the user confirms the app is published, hand off to `difycult-eval` and run targeted E2E cases covering the change (with `expect_nodes` naming added/modified nodes):

```bash
difycult eval run -C <dir> --case <id>
```

If an expected node "did not run", the published version in Studio is still stale — return to the **Publish** reminder instead of debugging local code.

## 4. Report

Report clearly:
- workflow name and commit hash released;
- route used (`Console API` or `Manual Studio import`) and upload status;
- E2E verification results (`passed/total` + run directory);
- any skipped steps or warnings.

Never print or paste the contents of `dist/<name>.yml`.
