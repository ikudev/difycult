# Analyzing and fixing LLM node evaluations

## 1. Run `difycult eval analyze`

```bash
difycult eval analyze -C <dir>
difycult eval analyze -C <dir> --json
```

Inspect `llm_evals/output/run_<timestamp>/report.json` alongside `analyze --json`. Each failed case records:
- `inputs`: exact inputs supplied to the `.prompt`
- `output`: raw model response string
- `assertions`: pass/fail booleans and rationales (from `ValidJsonSchemaEvaluator`, `Contains`, `EqualsExpected`, `LLMJudge`, etc.)
- `evaluator_failures` / `task_error`: rendering or provider/judge API exceptions

## 2. Root-cause diagnosis matrix

| Cluster category | What actually failed | Fix playbook |
|---|---|---|
| `prompt_render_error` | Missing `prompts/<slug>.prompt`, invalid YAML/Handlebars syntax, or a case missing a required key from `dify.inputs`/`input.schema` | Fix `.prompt` syntax/mapping or add the missing key (or `input.default`) in `llm_evals/eval_<slug>.yaml`; verify offline with `difycult lint -C <dir> --strict` and `difycult eval run -C <dir> --dry-run`. |
| `model_api_error` | Missing provider extra (`openai`/`google`/`anthropic`), missing API key in `.env`, invalid `model:` string, or `LLMJudge` missing judge key | Install `difycult[all-llm]`, set provider API key in `.env`, fix `.prompt` `model:` prefix, or pass `--model` / `--judge-model`. Do **not** edit the prompt text for an API/auth failure. |
| `schema_validation_error` | Response wasn't valid JSON (often wrapped in ` ```json ` or prose), missed a required key, violated an `enum`, or returned wrong type | 1) Strengthen `{{role "system"}}` (*"Output raw JSON only; no markdown fences"*). 2) Include explicit key list/types in system prompt. 3) Verify `output.schema` (make nullable fields `field?: type` in Picoschema when legitimate). 4) Lower `config.temperature` to `0.0–0.2` or raise `max_tokens` if output truncated mid-JSON. |
| `deterministic_assertion_failed` | `Contains`, `EqualsExpected`, `MaxDuration`, etc. returned `False` | Inspect `output` in `report.json` vs expectation. Add explicit formatting rule, canonical enum labels, or concise-length cap in `prompts/<slug>.prompt`, or add a 1-shot `{{role "model"}}` example. |
| `tool_call_mismatch` | Agent node: `ToolCalls` failed (expected call missing or out of order, wrong arguments, forbidden/extra calls, count out of range) | Read `tool_calls` in `report.json`. Clarify in the instruction *when* to call each tool, which arguments to pass, and when to stop; correct the `ToolCalls` expectation only if it contradicts the intended behavior. |
| `tool_mock_missing` | Agent node: `ToolMocksCovered` failed (a tool call no mock covers) | If the call is reasonable, add a `mocks.<tool>` entry (with `match`) in `llm_evals/tools_<slug>.yaml` or the case's `_tool_mocks`; if not, tighten the instruction. |
| `agent_iteration_limit` | Agent node exceeded `agent_parameters.maximum_iterations` (tool-call loop) | Add stop conditions to the instruction, make sure mocks return usable results (not errors), or raise the limit in `template.yml` if the task genuinely needs more steps. |
| `llm_judge_failed` | `LLMJudge` failed output against its rubric | Read `assertions.<Judge>.reason` carefully across all cases in the cluster: add missing negative constraints (*"Never invent citations"*), clarify ambiguous rules, handle edge/empty inputs explicitly in `{{role "system"}}`, or invoke `difycult-prompt` for structural rewrite. |

## 3. Distinguish prompt bugs from bad test cases

Before editing `prompts/<slug>.prompt`:
- **Prompt bug (90% of real failures):** Model misunderstood instructions, hallucinated, leaked markdown fences, ignored edge-case rules, or ran out of tokens (`config.max_tokens` too low). Fix `prompts/<slug>.prompt`.
- **Test case bug (rare):** Only edit `llm_evals/eval_<slug>.yaml` if the case passes invalid types violating `input.schema` or contains a factual contradiction in `expected_output`. **Never weaken `LLMJudge` rubrics or delete failing cases to turn CI red -> green.**

## 4. Controlled fix -> verify -> compare loop

1. Edit `prompts/<slug>.prompt` (instructions, few-shot examples, `config`, `model`, or `output.schema`).
2. Verify syntax & graph wiring offline:
   ```bash
   difycult lint -C <dir> --strict
   difycult eval run -C <dir> --dry-run
   ```
3. Rerun only targeted failing case(s) first (minimize API cost):
   ```bash
   difycult eval run -C <dir> --node <slug> --case <failing_case>
   ```
4. Once targeted cases pass, rerun the entire node suite and compare against the baseline run to confirm zero regressions:
   ```bash
   difycult eval run -C <dir> --node <slug>
   difycult eval compare llm_evals/output/run_<before>/report.json llm_evals/output/run_<after>/report.json
   ```
5. Run `difycult check -C <dir> --strict` to compile `.prompt` updates into `dist/<name>.yml`, then hand off to `difycult-deploy` + `difycult-eval-workflow` for full workflow verification.
