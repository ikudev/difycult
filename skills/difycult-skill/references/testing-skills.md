# Testing Dify Agent Skills (`difycult skill eval`)

## 1. Three-layer test strategy

1. **Layer 1 — Static & packaging compliance (`difycult skill validate --strict`)**:
   - Dify `SkillPackageService` schema (`name`, `description`, sizes, UTF-8, zip-safety).
   - Reference integrity (`references/`, `scripts/`), Python AST syntax, sibling description overlap.
2. **Layer 2 — Progressive-disclosure trigger & routing (`SkillActivated`)**:
   - **Positive trigger (`trigger_positive`)**: realistic user phrasings MUST call `activate_skill(<name>)`.
   - **Negative trigger (`trigger_negative`)**: out-of-scope / chit-chat queries MUST NOT call `activate_skill(<name>)` (`forbidden: [<name>]`).
   - **Sibling disambiguation (`disambiguation`)**: queries belonging to a sibling skill MUST activate the sibling and NOT this skill.
3. **Layer 3 — Execution, reference reading, & A/B value (`--without-skill`)**:
   - Verify the agent reads required `references/...` files (`SkillActivated(files_read=[...])`).
   - Verify mocked tool calls (`ToolCalls`) and final answer quality (`LLMJudge`).
   - Run `--without-skill` vs normal run and verify positive delta with `difycult skill eval compare`.

## 2. Dataset schema (`skill_evals/eval_<slug>.yaml`)

```yaml
name: skill_refund_requests
evaluators:
  - IsInstance: str
cases:
  - name: T-01_positive_trigger
    inputs:
      query: I bought headphones 10 days ago and want my money back.
    metadata:
      category: trigger_positive
    evaluators:
      - SkillActivated:
          expected: [refund-requests]
      - LLMJudge:
          rubric: Applies the 30-day refund policy accurately and cites order checks.
          include_input: true

  - name: T-02_negative_trigger
    inputs:
      query: What are your weekend support hours?
    metadata:
      category: trigger_negative
    evaluators:
      - SkillActivated:
          forbidden: [refund-requests]

  - name: T-03_execution_and_refs
    inputs:
      query: Process a $250 refund for order #8821 purchased 20 days ago.
    metadata:
      category: execution
    evaluators:
      - SkillActivated:
          expected: [refund-requests]
          files_read: [references/policy.md]
      - LLMJudge:
          rubric: Follows the high-value approval steps documented in references/policy.md.
          include_input: true

  - name: T-04_sibling_disambiguation
    inputs:
      query: Where is my package right now? Tracking hasn't updated.
    metadata:
      category: disambiguation
    evaluators:
      - SkillActivated:
          expected: [order-tracking]
          forbidden: [refund-requests]
```

> If the parent agent uses mocked Dify tools (`llm_evals/tools_<agent>.yaml`), `difycult skill eval run` automatically loads those mocks (and honors per-case `_tool_mocks` in `inputs`).

## 3. Triaging `difycult skill eval analyze` clusters

| Category | Meaning | Fix |
|---|---|---|
| `skill_under_triggered` | Expected skill was not activated | Add user phrasing, intent synonyms, and explicit `Use when...` triggers to `description` |
| `skill_over_triggered` | Skill activated on an out-of-scope query | Narrow `description` and add explicit `Do NOT use for...` boundaries |
| `skill_wrong_routing` | Wrong sibling skill activated | Differentiate verbs/nouns between sibling `description`s |
| `skill_reference_unread` | Skill activated, but bundled `references/` file was ignored | Add an explicit instruction in `SKILL.md` telling the agent when to call `read_skill_file` |
| `skill_procedure_failed` | Triggered properly, but final answer failed `LLMJudge` / assertion | Clarify steps, edge cases, and output format inside `SKILL.md` or `references/` |
| `tool_call_mismatch` | Skill procedure did not guide tool use properly | Specify `@tool_name` arguments and stop conditions in `SKILL.md` |
