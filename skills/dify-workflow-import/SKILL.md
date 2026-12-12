---
name: dify-workflow-import
description: Bring a Dify workflow under difycult management (from a blank template, an exported DSL .yml/.yaml, App Package .ifpkg, or the Console API), or re-sync local files after someone edited the app in Dify Studio. Use when the user wants to initialize a workflow directory, shares a DSL or .ifpkg file, names a Dify app to start working on, or says the Studio version changed.
---

# Initialize, import, or re-sync a Dify workflow

Goal: end with a single workflow directory (`./` or `-C <dir>`) holding `template.yml`, readable `nodes/*.py`, real unit tests, and a filled `.env`, with `test`, `lint`, and `build` all passing.

## 0. Pick the workflow directory

Each directory represents one workflow (default: current directory `.`, or specify `<dir>` / `-C <dir>`).

## 1. Initialize or get the DSL

**A. Start blank (`Start → Code → End`).**

```bash
difycult init [dir]                        # creates template.yml, nodes/n1_main.py, tests/test_n1_main.py, e2e/, dist/, .env
```

**B. The user gives you an exported file (`.yml`/`.yaml` DSL or `.ifpkg` App Package).** In Studio this is the app menu, then Export DSL / Export App Package. Use the file as-is:

```bash
difycult init [dir] --from <path/to/export.ifpkg>
# or inside an existing directory:
difycult unpack -C <dir> --file <path/to/export.yml>
```

If a `.ifpkg` v2 archive also bundles dependent Workflow Tools, pass `--include-tools` to unpack them under `tools/`.

**C. Console API.** Only with the user's OK, and only if `DIFY_CONSOLE_TOKEN` (plus `DIFY_APP_ID` or `--app-id`) is set:

```bash
difycult pull -C <dir> --app-id <app-id>   # = download (.yml or .ifpkg) to dist/, then unpack
```

If this fails with 401/403/404 or a connection error, the instance probably doesn't expose the Console API to scripts. Switch to route B instead of retrying.

## 2. What `init` / `unpack` creates

- `template.yml`, with every Code node's `code:` replaced by `@file:nodes/n<k>_<slug>.py` and every environment variable value blanked.
- `nodes/*.py`, one per Code node, and `nodes/__init__.py` (plain package marker, no `difycult` import).
- `tests/test_<module>.py` files run via `python -m unittest discover` (`unpack` creates minimal stubs that should be replaced with real tests).
- `e2e/testcases.json` (empty), plus `e2e/input/` and `e2e/output/`.
- `dist/` and `.gitignore` (ignoring `.env`, `dist/*.yml`, `dist/*.yaml`, `dist/*.ifpkg`, and `e2e/output/`).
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
   difycult test -C <dir>
   difycult lint -C <dir>
   difycult build -C <dir> --no-inject-env --out <scratch>/check.yml
   ```

   Lint errors on a freshly imported app are real bugs that already exist in Studio, such as error paths that skip declared outputs. Report them to the user before fixing anything.
5. **Set up E2E** by designing a test specification (`e2e/test_spec.{md,html,xlsx}`) and generating `e2e/testcases.json` with the `dify-test-design` skill, then running and debugging with the `dify-e2e` skill.
6. **Commit** `template.yml`, `nodes/`, `tests/`, `e2e/` (not `e2e/output/`), `.env.example`, `.gitignore`, and the `__init__.py` files (`nodes/__init__.py`, `tests/__init__.py`). Don't commit `.env` or anything in `dist/`.

## Re-sync after Studio edits

**Generated workflows (with `make_template.py`) are not re-synced with `unpack`.** For a layout-only change, run `make_template.py --layout-from <export.yml|export.ifpkg>`. Port graph changes into the script by hand, using the semantic diff between the export and a fresh `difycult build --no-inject-env` as the checklist. The steps below are for Studio-authored workflows.

`unpack` **overwrites** `template.yml` and every node file with the DSL's version, so any local edits that aren't committed will be lost.

1. Ask whether any local changes should win. Then commit or stash them: `git status` must be clean.
2. Run `difycult unpack -C <dir> --file <new export>`, or `difycult pull -C <dir>` with the user's OK.
3. Review `git diff`, which is exactly what changed in Studio. Check for:
   - **New Code nodes:** they get new `n<k>_*.py` files and stub tests. Rename them and write tests.
   - **Deleted nodes:** their files and tests remain as orphans. Delete them; the linter won't flag them, so compare against the `@file:` lines.
   - **Environment variables:** values in `template.yml` are blanked again, which is expected. `.env.example` is regenerated from scratch, so restore any comments you had added to it. Add any new names to `.env` yourself; `.env` is never overwritten.
4. Run `difycult check -C <dir>` (or `test`, `lint`, `build`), then commit with a message like `sync workflow from Studio (<date>)`.
