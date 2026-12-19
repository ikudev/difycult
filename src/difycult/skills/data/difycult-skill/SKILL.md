---
name: difycult-skill
description: >
  Author, validate, pack, and evaluate Dify Agent Skills (SKILL.md packages
  with references/ and scripts/) for Roster Agents (app.mode: agent) and
  Workflow/Chatflow Agent V2 nodes (agent_node_kind: dify_agent). Use when
  extracting or creating reusable Agent Skills, writing high-precision trigger
  descriptions, structuring progressive disclosure, running `difycult skill
  validate`, or running behavioral trigger/execution evaluations (`difycult
  skill eval`) and A/B comparisons (`--without-skill`).
metadata:
  author: difycult
  license: MIT
  version: "0.3.0"
  requires:
    bins:
      - difycult
    install: "uv tool install git+https://github.com/ikudev/difycult.git"
---

# Author, validate, and test Dify Agent Skills (`difycult skill`)

Dify Agent V2 / Roster Agents (`app.mode: agent`, `format: dify.roster-agent`) and Workflow/Chatflow Agent V2 nodes (`type: agent`, `version: "2"`, `agent_node_kind: dify_agent`) separate:
- **Agent instruction (`prompts/<slug>.prompt`)**: identity, global guardrails, tone, and tool policy (`difycult-prompt`).
- **Agent Skills (`skills/**/SKILL.md`)**: modular, on-demand domain procedures, checklists, references, and helper scripts loaded dynamically via **progressive disclosure**.

## 1. Instruction vs. Skill decision rule

Keep behavior in **`prompts/<slug>.prompt`** when it applies to **every** conversation (persona, safety constraints, output voice). Extract it into a **Skill (`skills/.../SKILL.md`)** when it is:
- A distinct multi-step workflow or domain SOP triggered only for specific intents (e.g. `refund-requests`, `sql-triage`).
- Accompanied by detailed lookup tables, templates, or helper scripts (`references/`, `scripts/`) that would bloat the base system prompt.
- Reusable across multiple agents (`workspace_skills`).

## 2. Inspect, scaffold, and author a Skill (`difycult skill`)

```bash
difycult skill status -C <dir>            # list wired & standalone skills, validation & eval status
difycult skill create refund-requests -C <dir> \
  --description "Handle customer refund eligibility and policy checks. Use when the user asks for a refund, return, or chargeback." \
  --with-references                       # optional starter reference doc (or --with-scripts)
```

- **Target agent**: if `template.yml` has multiple Agent V2 nodes, pass `--agent <slug_or_package_ref>`.
- **Scope**: `--scope agent_config` (default, bundled in `soul.config_skills`) or `--scope workspace` (`workspace_skills`).
- **Authoring rules**: read `references/skill-spec.md` for Dify's exact `SkillPackageService` schema (`name` regex `^[a-z0-9]+(?:-[a-z0-9]+)*$`, `description` <= 1024 chars, UTF-8, zip-safety) and `references/authoring-patterns.md` for trigger-description engineering and progressive disclosure.

## 3. Validate static compliance & quality (`difycult skill validate`)

```bash
difycult skill validate -C <dir> --strict
difycult skill pack refund-requests -C <dir>   # optional standalone Dify-normalized .zip export
```

`difycult skill validate` (and `difycult lint --strict`) enforces:
- Dify `SkillPackageService` rules: valid `SKILL.md` frontmatter `name` & `description`, UTF-8, `<= 2 MiB` `SKILL.md`, `<= 500` entries, `<= 50 MiB` archive, zip-slip safety, and `frontmatter.name == template.yml` skill name.
- Progressive disclosure & quality: non-empty body, `<= 500` lines warning, no `TODO`/`TBD`, explicit trigger phrasing in `description`, valid `references/` & `scripts/` links, Python `ast.parse` on `scripts/*.py`, and sibling description overlap detection (Jaccard similarity >= 0.65).

## 4. Behavioral testing & A/B evaluation (`difycult skill eval`)

Static validation proves a skill *packages*; `difycult skill eval` proves an LLM **triggers it reliably, avoids false positives, reads references, and executes the procedure**. Read `references/testing-skills.md` for the full testing workflow.

```bash
difycult skill eval generate -C <dir>                # scaffolds skill_evals/eval_<slug>.yaml
difycult skill eval run -C <dir> --dry-run           # validates progressive-disclosure catalog offline
```

Ask the user before spending model/judge API quota, then run live evals + A/B baseline:

```bash
# Baseline without the target skill (proves the skill actually helps)
difycult skill eval run -C <dir> --skill refund-requests --without-skill
# Candidate with the target skill active
difycult skill eval run -C <dir> --skill refund-requests
# Compare baseline vs candidate (pass rate, trigger Precision & Recall)
difycult skill eval compare skill_evals/output/run_<a>/report.json skill_evals/output/run_<b>/report.json
# Cluster failures (skill_under_triggered, skill_over_triggered, skill_wrong_routing, skill_reference_unread, skill_procedure_failed)
difycult skill eval analyze -C <dir>
```

## 5. Package & verify (`difycult check`)

```bash
difycult check -C <dir> --strict
```

`difycult build` compiles Dotprompts, packs every `@dir:skills/...` folder into canonical Dify `s_XXXXXX.zip` archives with SHA-256 checksums, strips local-only keys, and writes a Dify-ready `dist/<name>.ifpkg` (`dify.roster-agent` v1 or `dify.app` v2).

## References

| File | Read when |
|---|---|
| `references/skill-spec.md` | Exact Dify `SKILL.md`, `SkillPackageService`, `.ifpkg`, and `@dir:` wiring rules |
| `references/authoring-patterns.md` | Designing trigger descriptions, progressive disclosure, sibling disambiguation, and skill archetypes |
| `references/testing-skills.md` | Writing `skill_evals/eval_<slug>.yaml` cases, `SkillActivated`, `--without-skill` A/B runs, and triaging failure clusters |
