# Generating production Dotprompts (`prompts/<slug>.prompt`)

## 1. Derive contracts before writing a single instruction

> **Rule:** Never build prompts in a Code node (`nodes/*.py`) and pass them into an LLM node. Keep all prompt wording and Handlebars conditionals (`{{#if ...}}`, `{{#each ...}}`) inside `prompts/<slug>.prompt`, accepting only clean data parameters from upstream nodes.

Gather four inputs from `template.yml`, `nodes/*.py`, and `.difycult-spec.md` before drafting:

1. **Upstream sources (`dify.inputs` & `input.schema`)**: Every upstream output (`1001.query`, `n1_parse.clean_text`, `sys.user_id`, `context`) and environment variable (`{{@env.LOCALE}}`). Choose accurate Picoschema types (`string`, `number`, `integer`, `boolean`, `string[]`, `object`) and mark optional values with `?` + `input.default`.
2. **Downstream consumers (`output.format` & `output.schema`)**: Check whether the next node is a `code` node running `json.loads(...)`, an `if-else` checking exact enum strings, or an `end` node displaying Markdown.
   - If downstream expects JSON, set `output.format: json` and define `output.schema` in frontmatter — `difycult build` compiles it directly into Dify `structured_output`, and `difycult eval llm run` validates every response with `jsonschema`.
3. **Failure & empty-input contract**: Decide what the model must emit when an input is empty, noisy, out-of-scope, or unanswerable (`{"error": "missing_input", ...}` or explicit abstention) so downstream nodes never crash.
4. **Model & `config` budget**: Match model tier to task complexity (`temperature: 0.0–0.2` for classification/extraction/JSON; `0.4–0.7` for drafting) and set explicit `max_tokens` / `maxOutputTokens`.

## 2. Prompt engineering checklist

- **System vs User separation**: Put persona, task rules, output contract, and negative constraints in `{{role "system"}}`; put runtime data (`{{query}}`, `{{context}}`) wrapped in clear XML/Markdown delimiters (`<document>...</document>`) inside `{{role "user"}}` to resist prompt injection.
- **Zero fluff on structured outputs**: Explicitly forbid markdown code fences (` ```json `), preambles, and trailing explanations when emitting raw JSON.
- **Groundedness rules**: For RAG/extraction tasks, state explicitly: *"Use ONLY facts present in `<context>`. If information is absent, return `null` (or `'UNKNOWN'`) — do not guess."*
- **Conditional sections with Handlebars**: Use `{{#if flag}}...{{/if}}` instead of awkward natural-language toggles when optional parameters exist.
- **Few-shot examples (`{{role "user"}}` / `{{role "model"}}`)**: Add 1–2 concise demonstrations for tricky edge cases, enum normalization, or strict formatting.

## 3. Ready-to-adapt `.prompt` archetypes

### A. Structured JSON Extractor (Picoschema output + nullable fields)

```handlebars
---
model: openai/gpt-4o-mini
config:
  temperature: 0.0
  max_tokens: 800
input:
  default:
    language: en
  schema:
    document: string
    language?: string
output:
  format: json
  schema:
    title: string, concise normalized title
    category(enum): [invoice, contract, receipt, other]
    total_amount?: number, extracted numeric total or null if absent
    tags(array): string
dify.mode: chat
dify.provider: openai
dify.inputs:
  document: 1001.text
dify.message_ids:
  - sys-1
  - usr-1
---
{{role "system"}}
You are a strict document metadata extractor (output language: {{language}}).
Return ONLY a valid JSON object matching the output schema. Do NOT wrap JSON in markdown fences or add commentary.
Extract facts strictly from <document>; set optional fields to null when missing.

{{role "user"}}
<document>
{{document}}
</document>
```

### B. Grounded RAG Summarizer (Context + `@env` + Conditional instructions)

```handlebars
---
model: googleai/gemini-2.5-flash
config:
  temperature: 0.2
input:
  default:
    detailed: false
  schema:
    question: string
    context: string
    detailed?: boolean
dify.mode: chat
dify.provider: google
dify.inputs:
  question: 1001.query
  context: context
---
{{role "system"}}
Answer the user's question using ONLY <context>. Response locale: {{@env.LOCALE}}.
If <context> does not contain enough evidence, reply clearly that the answer is unavailable in the provided sources.
{{#if detailed}}Provide a brief rationale citing relevant facts from <context>.{{else}}Keep the answer under 3 concise sentences.{{/if}}

{{role "user"}}
<context>
{{context}}
</context>

Question: {{question}}
```

### C. Few-shot Router / Classifier (`{{role "user"}}` + `{{role "model"}}`)

```handlebars
---
model: openai/gpt-4o-mini
config:
  temperature: 0.0
input:
  schema:
    ticket_text: string
output:
  format: json
  schema:
    intent(enum): [billing, bug_report, feature_request, unknown]
    confidence: number
dify.mode: chat
dify.provider: openai
dify.inputs:
  ticket_text: 1001.ticket_text
---
{{role "system"}}
Classify the support ticket into one intent and confidence score (0.0 to 1.0). Output raw JSON only.

{{role "user"}}
I was charged twice for my Pro plan invoice #992.
{{role "model"}}
{"intent": "billing", "confidence": 0.98}

{{role "user"}}
<ticket>
{{ticket_text}}
</ticket>
```

## 4. Wire & validate immediately

After saving `prompts/<slug>.prompt` (e.g. `prompts/l1_extract_metadata.prompt`):

1. Link in `template.yml`: `prompt_template: "@file:prompts/l1_extract_metadata.prompt"` (or in `make_template.py`: `g.llm(2, "Extract Metadata", prompt_file="l1_extract_metadata", ...)`).
2. Run `difycult lint -C <dir> --strict` and `difycult build -C <dir> --no-inject-env`.
3. Hand off to **`difycult-eval-llm`** to generate test cases and validate behavior empirically.
