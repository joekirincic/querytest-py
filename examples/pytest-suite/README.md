# Example: a pytest suite for SQL queries

The project behind the [Testing with
pytest](https://joekirincic.github.io/querytest-py/user-guide/testing-with-pytest.html)
guide.

Copy it as a starting point, then:

```bash
uv lock          # once; commit uv.lock in your own project
uv run pytest
```

The tests in `tests/test_on_postgres.py` run only when `DATABASE_URL` points
at a Postgres database; otherwise they are skipped.

To run it against the querytest code in this repository instead of the latest
release, as CI does, run this first (it edits `pyproject.toml`; don't commit
that):

```bash
uv add --dev --editable ../..
```
