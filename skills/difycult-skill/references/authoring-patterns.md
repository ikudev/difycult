# Authoring High-Precision Dify Agent Skills

## 1. The Trigger Description Formula

Dify's runtime only exposes `name` and `description` in Layer 1 (before activation). Write `description` (<= 1024 chars) as an explicit routing contract:

```yaml
description: >
  Evaluate customer refund requests against the 30-day policy and calculate
  prorated amounts. Use when the user asks for a refund, return, money back,
  or order cancellation credit. Do NOT use for shipping status inquiries or
  exchange-only requests.
```

Checklist:
1. **What it produces / does** (concrete action + domain nouns).
2. **Positive trigger phrases** (`Use when the user asks for / about ...` + real synonyms/keywords).
3. **Negative boundaries** (`Do NOT use for ...`) whenever a sibling skill covers adjacent requests.
4. **Stay concise (`<= 1024` chars)** — Dify rejects longer descriptions on upload.

## 2. Progressive Disclosure (3 Layers)

1. **Layer 1 (Always loaded):** `name` + `description` (~50–150 tokens).
2. **Layer 2 (`SKILL.md` body, loaded on `activate_skill`):** Keep under **500 lines**. Include:
   - **When to use / preconditions**
   - **Numbered procedure** with exact tool mentions (`@tool_name` matching configured tools) and stop conditions
   - **Output format & constraints** (no fabricated IDs, explicit fallback when data is missing)
   - **Explicit pointers to bundled files**: e.g. `Read references/policy-matrix.md before approving amounts over $100.`
3. **Layer 3 (`references/`, `scripts/`, `assets/`, loaded on demand):** Long policy tables, JSON schemas, few-shot edge cases, and deterministic Python helpers.

## 3. Sibling Disambiguation Rules

When an agent has multiple skills:
- Give each skill non-overlapping domain verbs and artifacts.
- Never copy-paste the same boilerplate opening into sibling `description`s (`difycult skill validate` warns when Jaccard token similarity >= 0.65).
- Verify routing with `T-04_sibling_disambiguation` cases in `skill_evals/eval_<slug>.yaml`.

## 4. Common Anti-Patterns

- **Vague descriptions** (`"Helps with customer tasks"`): causes both under-triggering and false positives.
- **Unreferenced `references/` files**: agents won't read a reference file unless `SKILL.md` explicitly tells them *when* and *why* to read it.
- **Prompt duplication**: duplicating global persona/safety rules from `prompts/<slug>.prompt` inside every skill wastes context and creates conflicting instructions.
- **Monolithic `SKILL.md` (> 500 lines)**: split lookup tables and edge-case catalogs into `references/`.
