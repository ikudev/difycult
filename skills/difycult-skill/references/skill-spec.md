# Dify Agent Skill & `.ifpkg` Specification

## 1. Directory & `template.yml` layout

Standalone Roster Agents (`app.mode: agent`) place skills under `skills/<skill-name>/`; multi-node workflows (`agent_node_kind: dify_agent`) place skills under `skills/<agent_slug>/<skill-name>/` (e.g. `skills/a1_triage_agent/refund-requests/`):

```text
my-agent/
├── template.yml
├── prompts/
│   └── agent.prompt                 # @file:prompts/agent.prompt in soul.prompt.system_prompt
├── skills/
│   └── refund-requests/
│       ├── SKILL.md                 # required entrypoint
│       ├── references/              # optional domain docs (loaded on demand)
│       │   └── policy.md
│       └── scripts/                 # optional helper scripts
│           └── calc.py
└── skill_evals/
    └── eval_refund_requests.yaml    # progressive-disclosure behavioral eval suite
```

In `template.yml`:

```yaml
agent_packages:
  agent_1:
    soul:
      prompt:
        system_prompt: "@file:prompts/agent.prompt"
      config_skills:
        - name: refund-requests
          description: "Handle customer refund eligibility..."
          file_kind: tool_file
          file_id: "@dir:skills/refund-requests"
          is_missing: false
          mime_type: application/zip
    workspace_skills:
      - name: shared-tone
        display_name: Shared Tone
        description: "..."
        priority: 0
        source: "@dir:skills/shared-tone"   # local-only; stripped on `difycult build`
```

- **Re-unpacking preserves paths:** Existing `@dir:...` entries in `template.yml` are matched by `(package_ref, skill_name)` so custom folder names survive `difycult scaffold unpack` / `difycult sync pull`.
- **Dify `extra="forbid"` compliance:** `difycult build` strips the local-only `workspace_skills[i].source` field before serializing `app.yaml` / `dist/<name>.yml`.

## 2. `SKILL.md` compliance rules (Dify `SkillPackageService`)

| Rule | Constraint |
|---|---|
| Entry file | `SKILL.md` at the skill root (UTF-8, `<= 2 MiB`) |
| Frontmatter delimiters | Standalone `---` lines enclosing a YAML mapping |
| `name` (required) | 1–64 chars, `^[a-z0-9]+(?:-[a-z0-9]+)*$` (lowercase letters, digits, hyphens; no leading/trailing/double hyphen); must match `template.yml` |
| `description` (required) | Non-empty string, `<= 1024` chars |
| `display_name` (optional) | Human-friendly UI label |
| Archive limits | `<= 500` files, `<= 50 MiB` compressed, no zip-slip paths (`..`, `\`, leading `/`, NUL bytes) |

## 3. Build output (`.ifpkg` vs `.yml`)

- **`difycult build` (default `auto`)**: packs each `@dir:` directory into a deterministic `s_XXXXXX.zip` (with `SKILL.md` at archive root), updates `file_id`, `size`, `hash`, and `description`, and writes `dist/<name>.ifpkg` (`format: dify.roster-agent` v1 for `app.mode: agent`, or `format: dify.app` v2 for workflows/chatflows).
- **`difycult build --format yaml`**: writes `dist/<name>.yml` only, strips `source`, and marks `config_skills` as `is_missing: true` with `omitted_assets` hints matching Dify's YAML-only export contract.
