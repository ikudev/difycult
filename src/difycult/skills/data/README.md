# difycult Agent Skills

Agent skills for building, testing, evaluating, and shipping Dify workflows as code with `difycult`. Install into any coding agent via [`npx skills`](https://github.com/vercel-labs/skills) or `difycult setup`.

## Skills

| Skill | Description |
|-------|-------------|
| `difycult-workflow` | Master lifecycle orchestrator: orient, design `.difycult-spec.md`, scaffold, develop, test, evaluate, and deploy |
| `difycult-scaffold` | Create blank workflows, import `.yml`/`.yaml`/`.ifpkg`, pull from Console API, and re-sync after Studio edits |
| `difycult-develop` | Develop Dify Code nodes (`nodes/*.py`), `template.yml`, and `make_template.py` |
| `difycult-test` | Audit coverage (`test status`), generate zero-dependency tests (`test generate`), and run `difycult test run` |
| `difycult-eval` | Design `e2e/test_spec.md`, generate `e2e/testcases.json`, validate offline, run E2E, compare reports, and write `report.md` |
| `difycult-deploy` | Preflight checks, Console API upload / Studio import, Publish gate, and post-deploy verification |
