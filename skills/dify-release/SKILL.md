---
name: dify-release
description: Build a difycult workflow and ship it to the Dify app (Console API upload, or a manual Studio import), then verify the published version with E2E. Run only when the user asks to deploy/release/push a workflow.
disable-model-invocation: true
argument-hint: [workflow_dir]
---

# Release a workflow to Dify

Shipping overwrites the app's draft on a shared Dify instance. Do it only on the user's explicit request, and confirm the target app before uploading.

Target workflow directory: `$ARGUMENTS` (default: current directory `.`, or pass `-C <dir>`).

## 1. Preflight (local, no side effects)

```bash
git status --short                         # uncommitted changes? say so; prefer releasing committed code
difycult check                             # runs test + lint + build -> dist/<name>.yml (contains secrets)
```

Stop on any failure. Note the commit hash you're releasing (`git rev-parse --short HEAD`).

**Env injection:** `build` copies each workflow environment variable's value from `.env` (names starting with `DIFY_` are skipped) into `dist/<name>.yml`. That is what makes keys reach Dify. If the user will hand the file to someone else, build with `--no-inject-env` and let them set the values in Studio instead.

## 2. Ship: pick one route

**A. Console API.** Use this if `DIFY_CONSOLE_TOKEN` and the app id (`DIFY_APP_ID` or `--app-id`) are set. Confirm with the user first, naming the app id:

```bash
difycult upload --app-id <id>
```

Check the printed status:

- `completed`: the draft was replaced.
- `completed-with-warnings`: relay the warnings.
- `pending`: **nothing was applied.** Dify wants confirmation, usually because of a DSL version mismatch; switch to route B.
- An HTTP error, e.g. the Console API is unreachable on a self-hosted instance: switch to route B and don't retry.

`difycult deploy` runs `test` + `lint` + `build` + `upload` together. (`difycult upload --file <path>` also accepts `.ifpkg` app packages as well as compiled `.yml`/`.yaml` DSL files.)

**B. Manual import.** Tell the user:

1. which file: the absolute path to `dist/<name>.yml`;
2. to open the existing app in Studio and import the DSL over it (app menu → Import DSL), rather than creating a new app. A new app gets a new API key and a new app id.

**Either route:** remind the user to **Publish** in Studio. The Workflow API and E2E run the published version, not the draft.

## 3. Verify

After the user confirms it's published, run the E2E cases that cover the change (`dify-e2e` skill). Each should have `expect_nodes` naming a new or changed node:

```bash
difycult e2e --case <id> [--case <id> ...]
```

If an expected node "did not run", the published version is still the old one. Go back to step 2's Publish reminder rather than debugging.

## 4. Report

Tell the user:

- the workflow and commit released;
- the route used and the upload status;
- the E2E result (`passed/total` plus the run directory);
- anything skipped.

Don't print or paste `dist/<name>.yml`.
