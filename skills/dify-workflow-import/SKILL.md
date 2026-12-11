---
name: dify-workflow-import
description: Bring a Dify workflow under difycult management (from an exported DSL .yml or the Console API), start a brand-new workflow, or re-sync local files after someone edited the app in Dify Studio. Use when the user shares a DSL file, names a Dify app to start working on, or says the Studio version changed.
---

# Import or re-sync a Dify workflow

Goal: end with `workflows/<name>/` holding `template.yml`, readable `nodes/*.py`, real unit tests and a filled `.env`, and with `test`, `lint`, and `build` all passing.

## 0. Name the workflow

Pick a `<name>` in ASCII `snake_case`. It becomes the folder name (`workflows/<name>/`) and the default `dist/<name>.yml`, and `download` looks the app up by this name when no `--app-id` is given.

If this is a new workspace without `workflows/` or `dist/`, initialize it first with `difycult init`.

## 1. Get the DSL

**A. The user gives you an exported file.** In Studio this is the app menu, then Export DSL. Use the file as-is:

```bash
difycult unpack <name> --file <path/to/export.yml>
```

**B. Console API.** Only with the user's OK, and only if `DIFY_CONSOLE_TOKEN` (plus `DIFY_APP_ID` or `--app-id`) is set:

```bash
difycult pull <name> --app-id <app-id>      # = download to dist/<name>.yml, then unpack
```

If this fails with 401/403/404 or a connection error, the instance probably doesn't expose the Console API to scripts. Switch to route A instead of retrying.

**C. A brand-new workflow.** Ask the user to create a minimal app in Studio (Start → one Code node → End), export it, and give you the file. Then use route A. Don't write a DSL from scratch: the DSL `version`, `features` and plugin `dependencies` depend on the instance, and a hand-written header often fails to import.

## 2. What `unpack` creates

- `template.yml`, with every Code node's `code:` replaced by `@file:nodes/n<k>_<slug>.py` and every environment variable value blanked.
- `nodes/*.py`, one per Code node, and `nodes/__init__.py`, which loads `.env` through `difycult.core.config.load_dotenv`.
- `tests/run_unit_tests.py` plus `tests/test_<module>.py` stubs. The stubs only assert `callable(main)` and must be replaced with real tests.
- `e2e/testcases.json` (empty), plus `e2e/input/` and `e2e/output/`.
- `.env.example`, with the `DIFY_*` keys and every environment variable name, and a `.env` copied from it if none existed.

## 3. Make it workable

1. **Rename unreadable node files.** Non-ASCII titles become `n3_node_<id>.py`. For each one, pick a name from what the code does, then:
   - rename `nodes/<old>.py` to `nodes/<new>.py`;
   - update `code: "@file:nodes/<new>.py"` in `template.yml`;
   - rename `tests/test_<old>.py` to `tests/test_<new>.py` and fix its `from nodes.<old> import main` line.

   Re-unpacking keeps these names, because files map to nodes by node id.
2. **Fill `.env`.** Ask the user for the values; never invent keys or commit `.env`:
   - `DIFY_BASE_URL`: the Service API base URL, including `/v1`.
   - `DIFY_WORKFLOW_API_KEY`: the app's API key (`app-...`) from the app's API Access page.
   - Each workflow environment variable the nodes need.
3. **Write real unit tests** for each node, following the `dify-code-node` skill.
4. **Verify:**

   ```bash
   difycult test <name>
   difycult lint <name>
   difycult build <name> --no-inject-env --out <scratch>/check.yml
   ```

   Lint errors on a freshly imported app are real bugs that already exist in Studio, such as error paths that skip declared outputs. Report them to the user before fixing anything.
5. **Set up E2E** following the `dify-e2e` skill.
6. **Commit** `template.yml`, `nodes/`, `tests/`, `e2e/` (not `e2e/output/`), `.env.example` and the `__init__.py` files. Don't commit `.env` or anything in `dist/`.

## Re-sync after Studio edits

**Generated workflows (with `make_template.py`) are not re-synced with `unpack`.** For a layout-only change, run `make_template.py --layout-from <export.yml>`. Port graph changes into the script by hand, using the semantic diff between the export and a fresh `difycult build --no-inject-env` as the checklist. The steps below are for Studio-authored workflows.

`unpack` **overwrites** `template.yml` and every node file with the DSL's version, so any local edits that aren't committed will be lost.

1. Ask whether any local changes should win. Then commit or stash them: `git status` must be clean for `workflows/<name>/`.
2. Run `difycult unpack <name> --file <new export>`, or `difycult pull <name>` with the user's OK.
3. Review `git diff workflows/<name>`, which is exactly what changed in Studio. Check for:
   - **New Code nodes:** they get new `n<k>_*.py` files and stub tests. Rename them and write tests.
   - **Deleted nodes:** their files and tests remain as orphans. Delete them; the linter won't flag them, so compare against the `@file:` lines.
   - **Environment variables:** values in `template.yml` are blanked again, which is expected. `.env.example` is regenerated from scratch, so restore any comments you had added to it. Add any new names to `.env` yourself; `.env` is never overwritten.
4. Run `difycult check <name>` (or `test`, `lint`, `build`), then commit with a message like `sync <name> from Studio (<date>)`.
