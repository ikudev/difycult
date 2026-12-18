---
name: difycult-workflow
description: >
  Master lifecycle orchestrator for building, modifying, testing, evaluating,
  and deploying Dify workflows as code with difycult. Use when starting a new
  Dify workflow, resuming work from .difycult-spec.md, onboarding an exported
  DSL/.ifpkg, or coordinating across scaffold, develop, eval, and deploy stages.
metadata:
  author: difycult
  license: MIT
  version: "0.2.0"
  requires:
    bins:
      - difycult
    install: "uv tool install git+https://github.com/ikudev/difycult.git"
---

# Build a Dify workflow with difycult

Work through the stages in order. At the start of each stage, and again after context compaction, invoke the Skill tool for the skill in its row (or read `../<skill-name>/SKILL.md` directly if no Skill tool is available).

| Stage | Skill | Done when |
|---|---|---|
| 1. Orient & detect | this one | `difycult info` shows whether a project exists, its authoring mode (`studio` vs `generated`), and API readiness |
| 2. Design & spec | this one (`references/design.md` for non-trivial workflows) | User approved `.difycult-spec.md` (new workflows or major graph/capability changes) |
| 3. Scaffold / Import | `difycult-scaffold` | `difycult info` shows the workflow, `difycult check --no-inject-env` passes, and `.env` is configured |
| 4. Develop | `difycult-develop` | `difycult lint --strict` and `difycult build` succeed |
| 5. Unit test Code nodes | `difycult-test` | `difycult test evaluate --strict` and `difycult check --strict` pass with `PASS` |
| 6. Author & extract Dotprompts | `difycult-prompt` | Prompts extracted/generated (`prompts/<slug>.prompt`) and `difycult lint --strict` passes |
| 7. Author & test Agent Skills | `difycult-skill` | Skills extracted/authored (`skills/**/SKILL.md`), `difycult skill validate --strict`, and `difycult skill eval run` pass |
| 8. Eval individual LLM/Agent nodes | `difycult-eval-llm` | `difycult eval run --dry-run` passes and `difycult eval run` meets node evals |
| 9. Evaluate workflow E2E | `difycult-eval-workflow` | `difycult e2e validate` passes and user-approved `difycult e2e run` meets assertions |
| 10. Deploy & verify | `difycult-deploy` | User explicitly approved upload/import, Studio app is Published, and post-deploy E2E passes |

Resuming an existing session? Read `.difycult-spec.md` if present, then run `difycult info`.

## 1. Orient & detect

Run `difycult info` (or `difycult info --json`) in the target workflow directory (or pass `-C <dir>`):

- **No project (`has_project: false`)**:
  - If the user supplied an exported `.yml`/`.yaml`/`.ifpkg` or asked to pull from Dify, hand off to `difycult-scaffold`.
  - If building a new workflow from scratch, finish Stage 2 (Design & spec) before scaffolding.
- **Existing project (`has_project: true`)**:
  - Note `authoring_mode`: `generated` (`make_template.py` exists — never run `unpack`) vs `studio` (edit `template.yml` directly or re-sync via `difycult sync`).
  - For localized code or DSL changes, skip Stage 2–3 and go straight to `difycult-develop` (update `.difycult-spec.md` if present).
  - For new capabilities, branches, or external tools/nodes, confirm design changes first.

## 2. Design & spec (for new or major changes)

For non-trivial workflows (multiple branches, external HTTP/tool calls, file inputs, LLM structured outputs), read `references/design.md` and interview the user in rounds:

1. Ask settled-prerequisite questions numbered with your recommended default, then wait for answers.
2. Cover:
   - Workflow goal, Start inputs (types, required flags, file types), and End outputs.
   - Authoring mode: **Studio-authored (`template.yml`)** (recommended when using Studio nodes/plugins/LLMs) vs **Generated (`make_template.py`)** (programmatic multi-node layouts via `difycult.core.template_builder`).
   - External tools, LLM providers, or environment secrets needed (`[env, NAME]`).
   - Success criteria for unit tests and E2E cases (`e2e/test_spec.md`).
3. Write `.difycult-spec.md` in the workflow directory and ask the user to approve it before scaffolding or writing nodes.

## 3. Code preservation & secret hygiene

- **Code preservation**: Change only what is requested. Preserve unrelated node IDs, positions, comments, formatting, and `.env` values.
- **Zero dependency in workflow dirs**: Code nodes (`nodes/*.py`) run in Dify's sandbox — never import `difycult`, sibling `nodes/`, `os.environ`, or network libraries inside `nodes/*.py`.
- **Prompt ownership**: Code nodes prepare deterministic data parameters only — never generate, concatenate, or format LLM prompts inside `nodes/*.py` to pass into LLM nodes. Write all prompts in LLM nodes (`prompts/<slug>.prompt`) accepting only structured data parameters from upstream nodes.
- **Secret hygiene**: Never print, log, paste, or commit `.env` or `dist/*.yml` containing injected secrets. Keep `template.yml` environment variable `value` fields blank (`""`).
- **Live operations gate**: Always ask the user before running `difycult e2e run` (non-dry-run), `difycult eval run` (non-dry-run), `difycult sync pull`, `difycult sync download`, `difycult sync upload`, or `difycult deploy` (without `--dry-run`).

## 4. Working without Console API (local Docker or manual Studio)

If `difycult info` shows `Console API: not configured` (no `DIFY_CONSOLE_TOKEN` / `DIFY_APP_ID`) or Console API calls fail:

- Local development (`create`, `scaffold import`/`unpack`, `test`, `lint`, `build`, `check`, `eval`, `e2e generate`, `e2e validate`, `e2e analyze`, `e2e compare`, `deploy --dry-run`) works **100% offline** with no Console API key.
- **Need a hands-off local Dify runtime (no cloud account or real LLM API keys)?** Invoke `difycult-local-env` to provision a localhost-only Dify Community Docker stack + local LLM/mock (`local-llm-mock` or Ollama), bootstrap admin/app keys headlessly into `.env`, and run full E2E verification autonomously.
- **Working against an existing remote/Studio Dify without Console API:** Never stall or retry failing Console API calls. Instead, cooperate transparently with the user:
  - For initial import or pulling Studio edits: invoke `difycult-scaffold` (`manual-studio-sync.md`) to ask the user to export `.yml`/`.ifpkg` from Studio.
  - For releasing changes: build locally with `difycult deploy --dry-run` (or `difycult build --no-inject-env`), invoke `difycult-deploy` (`manual-studio-handoff.md`) to give the exact `dist/<name>.yml` path + **Import DSL → Publish** steps, wait for confirmation, and then run verification (`difycult-eval-workflow`).

## References

| File | Read when |
|---|---|
| `references/design.md` | Designing a new workflow or major capability change: interview rounds and `.difycult-spec.md` template |
