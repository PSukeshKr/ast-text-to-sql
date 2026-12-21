# Contributing

1. Fork or branch from `main` using a descriptive branch name (e.g., `feat/add-pg-dialect` or `fix/ast-cte-check`).
2. Install dev dependencies and pre-commit hooks:
   ```bash
   pip install -e ".[dev]"
   pre-commit install
   ```
3. Run all checks locally before opening a PR:
   ```bash
   ruff check src tests eval
   ruff format --check src tests eval
   mypy src
   pytest --cov=ast_sql --cov-fail-under=85
   ```
4. Use [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`, `docs:`, `test:`, `ci:`, `chore:`).
