# Example: a pytest suite for SQL queries

The project behind the [Testing with
pytest](https://joekirincic.github.io/querytest-py/user-guide/testing-with-pytest.html)
guide. It installs querytest from PyPI, like any project that uses it.

```bash
uv lock          # once; commit uv.lock in your own project
uv run pytest
```

The tests in `tests/test_on_postgres.py` run only when `DATABASE_URL` points
at a Postgres database; otherwise they are skipped.
