# Example: a pytest suite for SQL queries

The project behind the [Testing with
pytest](https://joekirincic.github.io/querytest-py/user-guide/testing-with-pytest.html)
guide.

It runs against the querytest code in this repository: `[tool.uv.sources]` in
`pyproject.toml` points at `../..`. When you copy it into your own project,
delete that table, so querytest comes from PyPI.

```bash
uv lock          # once; commit uv.lock in your own project
uv run pytest
```

The tests in `tests/test_on_postgres.py` run only when `DATABASE_URL` points
at a Postgres database; otherwise they are skipped.
