@AGENTS.md

## Claude Code notes

- Use `uv` to manage Python environments and dependencies (`uv sync`, `uv add`, `uv run`).
- Use `uv run difycult` (or `uv run python -m difycult`) when running the local development CLI from this repository.
- Reusable agent skills live in `src/difycult/skills/data/` (bundled in the wheel) and are mirrored to `skills/` for `npx skills` and `package.json`. Keep both copies identical.
- Run the test suite with `uv run python -m unittest discover -s tests -v` after any change to `src/difycult/`.
- Never read or commit `.env` or compiled `dist/*.yml` files containing injected secrets.
- Keep scratch builds and temporary test workspaces in `tempfile` / system temp directories, not in the repository root.
