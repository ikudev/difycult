# Test Specification: <workflow_name>

| Field | Value |
|---|---|
| Workflow | `<workflow_name>` |
| DSL Version | `<version>` |
| Commit | `<short_sha>` |
| Updated | `<YYYY-MM-DD>` |

## Workflow Interface

### Start Inputs

| Variable | Type | Required | Constraints / Options | Notes |
|---|---|---|---|---|
| `<variable>` | `<type>` | `true` / `false` | `<max_length, options, allowed_file_types, default>` | `<notes>` |

### End Outputs

| End Node | Variable | Type | Source (`<node_title>.<output>`) | Notes |
|---|---|---|---|---|
| `<End>` | `<variable>` | `<value_type>` | `<producer>` | `<notes>` |

### Branches & Error Paths

- **`<Branch / Node Title>`**: `<condition or error_strategy>` -> `<target path / End node>`

## Test Case Matrix

| Case ID | Category | Description | Inputs / Fixtures | Expected Status & Outputs | Node Coverage |
|---|---|---|---|---|---|
| `N-01` | Normal | `<happy path description>` | `<inputs>` | `succeeded`; `<output assertions>` | `expect`: `<node titles>` |
| `B-01` | Boundary | `<boundary description>` | `<inputs>` | `succeeded`; `<output assertions>` | `expect`: `<node titles>` |
| `E-01` | Error / Branch | `<error or branch description>` | `<inputs>` | `<succeeded/failed>`; `<output assertions>` | `expect`: `<titles>`; `absent`: `<titles>` |
| `F-01` | File | `<file input description>` | `e2e/input/<file>` | `succeeded`; `<output assertions>` | `expect`: `<node titles>` |

## Fixture Inventory

| File (`e2e/input/...`) | Cases | Description |
|---|---|---|
| `<filename>` | `<case_ids>` | `<fictional/scrubbed fixture description>` |

## Assumptions & Risks

- `<External side effects, nondeterministic LLM assertions, or missing fixtures>`
