# difycult Agent Skills

Agent skills for building, testing, evaluating, and shipping Dify workflows as code with `difycult`. Install into any coding agent via [`npx skills`](https://github.com/vercel-labs/skills) or `difycult setup`.

## Skills

| Skill | Description |
|-------|-------------|
| `difycult-workflow` | Master lifecycle orchestrator: orient, design `.difycult-spec.md`, coordinate stages & manual Studio handoffs |
| `difycult-scaffold` | Create blank workflows, import `.yml`/`.yaml`/`.ifpkg`, pull via Console API or guide manual Studio export |
| `difycult-develop` | Develop Dify Code nodes (`nodes/*.py`), `template.yml`, and `make_template.py` |
| `difycult-test` | Generate (`test generate`), run (`test run`), evaluate quality/sandbox (`test evaluate`), and fix Code node unit tests |
| `difycult-llm` | Extract LLM prompts as Google Dotprompt files (`prompts/<slug>.prompt`) and generate, run, analyze, and fix `pydantic-evals` per LLM node |
| `difycult-eval` | Design `e2e/test_spec.md`, generate cases/fixtures (`eval generate`), validate, run, analyze/fix failures (`eval analyze`), compare, and report |
| `difycult-deploy` | Preflight checks, Console API upload or guided manual Studio Import + Publish cooperation, and post-deploy verification |
