# difycult Agent Skills

Agent skills for building, testing, evaluating, and shipping Dify workflows as code with `difycult`. Install into any coding agent via [`npx skills`](https://github.com/vercel-labs/skills) or `difycult setup`.

## Skills

| Skill | Description |
|-------|-------------|
| `difycult-workflow` | Master lifecycle orchestrator: orient, design `.difycult-spec.md`, coordinate stages & manual Studio handoffs |
| `difycult-scaffold` | Create blank workflows, import `.yml`/`.yaml`/`.ifpkg`, pull via Console API or guide manual Studio export |
| `difycult-develop` | Develop Dify Code nodes (`nodes/*.py`), `template.yml`, and `make_template.py` |
| `difycult-test` | Generate (`test generate`), run (`test run`), evaluate quality/sandbox (`test evaluate`), and fix Code node unit tests |
| `difycult-prompt` | Generate, author, extract (`eval extract`), and refine Google Dotprompt files (`prompts/<slug>.prompt`) |
| `difycult-skill` | Author, validate (`skill validate`), pack (`skill pack`), and evaluate (`skill eval`) Dify Agent Skills (`SKILL.md`) |
| `difycult-eval-llm` | Generate per-LLM-node `pydantic-evals` datasets (`eval generate`), run (`eval run`), analyze & fix prompts (`eval analyze` / `compare`) |
| `difycult-eval-workflow` | Design `e2e/test_spec.md`, generate workflow E2E cases/fixtures (`e2e generate`), validate, run, analyze & fix (`e2e analyze` / `compare`), and report |
| `difycult-deploy` | Preflight checks, Console API upload or guided manual Studio Import + Publish cooperation, and post-deploy verification |
| `difycult-local-env` | Provision and bootstrap a localhost-only Dify Community Docker stack with local LLM/mock and headless `.env` wiring |
