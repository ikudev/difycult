# Evaluating Agent nodes (`type: agent`)

`difycult eval` runs an Agent node in isolation as a tool-calling agent:

- **System prompt:** the rendered `{{role "system"}}` instruction from `prompts/<slug>.prompt`.
- **User prompt:** the rendered `{{role "user"}}` query (usually `{{query}}` from `sys.query`), or the node's inline `query` when the `.prompt` file has no user block.
- **Tools:** the node's enabled `agent_parameters.tools`. Names, descriptions, and JSON Schemas come from each tool's `schemas` (only `form: llm` parameters the model fills in; parameters fixed with `auto: 0` are hidden). A parameter's `input_schema` is used as-is when present, and array parameters always get `items`.
- **Iteration cap:** `agent_parameters.maximum_iterations` becomes the model request limit.

The final text is the case `output`, so `Contains`, `LLMJudge`, `IsInstance`, etc. work as for LLM nodes. The tool calls the agent made are recorded per case (`tool_calls` in `report.json`) and judged by `ToolCalls`.

## 1. Tool mocks (default, deterministic)

`llm_evals/tools_<slug>.yaml` (created by `difycult eval generate`) holds node-level mocks:

```yaml
mocks:
  search_docs:
    - match: { query: refund policy }      # subset of the call arguments
      result: "Refunds are accepted within 30 days."
    - match: { scope: policy }
      result: { hits: [{ title: Refunds, url: https://example.com/refunds }] }   # JSON is serialized
    - error: "upstream timeout"           # no `match`: catches every other call
  get_order:
    result: { status: shipped }           # a single entry (no list) is fine
```

- Entries are tried in order; the first whose `match` fits wins. A plain value (no `match`/`result`/`error` keys) always matches.
- `result` is returned to the model as-is (strings) or as JSON. `error` returns `Error: <message>`, so you can test how the agent recovers.
- A case can override node-level mocks with `_tool_mocks` in its `inputs` (checked first). The key is removed before the prompt is rendered:

```yaml
cases:
  - name: N-02_out_of_stock
    inputs:
      query: Where is order 42?
      _tool_mocks:
        get_order:
          - match: { order_id: "42" }
            result: { status: backordered, eta: 2027-01-10 }
```

- Record realistic results: copy real tool outputs (redacted) from Dify run logs or a `--live-tools` run's `report.json` instead of inventing them.
- `ToolMocksCovered` is added automatically to mocked runs. It fails a case when the agent called a tool with arguments no mock covers (`tool_mock_missing` in `eval analyze`). The agent still receives an `Error: no mock result ...` message for that call.

## 2. Judging the tool-call sequence (`ToolCalls`)

Add `ToolCalls` to a case's or dataset's `evaluators`:

```yaml
evaluators:
  - ToolCalls:
      calls:                             # each a tool name or {name, args}; args is a subset match
        - name: search_docs
          args: { query: refund policy }
        - get_order
      ordered: true                      # in this order (other calls may sit between them)
      allow_extra: false                 # no calls besides the expected ones
      counts:                            # per-tool count: exact int or {min, max}
        search_docs: { min: 1, max: 2 }
      forbidden: [cancel_order]          # must not be called
      max_total: 4                       # at most 4 tool calls overall
```

- Shorthand: `- ToolCalls: [search_docs]` sets `calls` only.
- Unordered `calls` are matched to distinct actual calls as a whole (bipartite matching), so `[search_docs, {name: search_docs, args: {query: refund}}]` passes whenever two `search_docs` calls exist and one of them has `query: refund`, in any order.
- Every field is optional; combine only what the case needs. Typical patterns:
  - **Must look it up:** `calls: [search_docs]`.
  - **No tools for chit-chat:** `max_total: 0`.
  - **Never do something destructive without confirmation:** `forbidden: [cancel_order]`.
  - **No redundant loops:** `counts: { search_docs: { max: 2 } }`.
- Keep judging the final answer with `LLMJudge` / `Contains` as well: a correct tool sequence with a wrong answer is still a failure.

## 3. Live tools (`--live-tools`, MCP)

To check the agent end to end against real tools, list MCP servers in the same fixture file:

```yaml
mcp_servers:
  - url: http://127.0.0.1:8000/mcp
    bearer_token_env: MCP_TOKEN          # optional; read from the environment / .env
    headers: { X-Tenant: "${TENANT_ID}" } # optional; ${VAR} is expanded from the environment (unset = error)
```

```bash
difycult eval run -C <dir> --node <slug> --live-tools
```

- Live runs use only the MCP servers' tools: mocks and `ToolMocksCovered` are not applied. Tool names exposed by the server must match what the instruction and `ToolCalls` expect.
- They need the MCP client in the difycult environment (`pydantic-ai-slim[mcp]`), and they spend real model and tool quota, and may have side effects. **Ask the user before running them**, and point them only at test or staging servers.
- Never write tokens into `tools_<slug>.yaml`; reference environment variables instead.

## 4. Analyze categories specific to Agent nodes

| Category | Meaning | First fix to try |
|---|---|---|
| `tool_call_mismatch` | `ToolCalls` failed | Clarify when/which tool to call, required arguments, and stop conditions in the instruction |
| `tool_mock_missing` | `ToolMocksCovered` failed | Add a mock for a reasonable call, or tighten the instruction if the call is wrong |
| `agent_iteration_limit` | `maximum_iterations` exceeded | Add stop conditions; make sure mocks return usable results |
