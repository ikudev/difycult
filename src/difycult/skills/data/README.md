# difycult Agent Skills

Agent skills for building, testing, evaluating, and shipping Dify workflows as code with `difycult`. Install into any coding agent via [`npx skills`](https://github.com/vercel-labs/skills) or `difycult setup`.

## Skills

| Skill | Description |
|-------|-------------|
| `difycult-workflow` | Master lifecycle orchestrator: orient, design `.difycult-spec.md`, coordinate stages & manual Studio handoffs |
| `difycult-scaffold` | Create blank workflows, import `.yml`/`.yaml`/`.ifpkg`, pull via Console API or guide manual Studio export |
| `difycult-develop` | Develop Dify Code nodes (`nodes/*.py`), `template.yml`, and `make_template.py` |
| `difycult-test` | Generate (`test generate`), run (`test run`), evaluate quality/sandbox (`test evaluate`), and fix Code node unit tests |
| `difycult-prompt` | Generate, author, extract (`llm extract`), and refine Google Dotprompt files (`prompts/<slug>.prompt`) |
| `difycult-eval-llm` | Generate per-LLM-node `pydantic-evals` datasets (`eval llm generate`), run (`eval llm run`), analyze & fix prompts (`eval llm analyze` / `compare`) |
| `difycult-eval-workflow` | Design `e2e/test_spec.md`, generate workflow E2E cases/fixtures (`eval workflow generate`), validate, run, analyze & fix (`eval workflow analyze` / `compare`), and report |
| `difycult-deploy` | Preflight checks, Console API upload or guided manual Studio Import + Publish cooperation, and post-deploy verification |
