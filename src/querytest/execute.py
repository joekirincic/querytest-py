from __future__ import annotations

from typing import Any

_NO_DUCKDB = (
    "run_mocked() with no `connection` runs the query on an in-memory DuckDB "
    "database, and the duckdb package is not installed. Install it with "
    "`pip install 'querytest[duckdb]'` (or `uv add 'querytest[duckdb]'`), or "
    "pass `connection=` (any DB-API 2.0 connection, e.g. sqlite3.connect()). "
    "render_mocked() and analyze() do not need duckdb."
)


def execute(rewritten_sql: str, connection: Any | None = None) -> list[dict]:
    if connection is None:
        # duckdb is the optional `querytest[duckdb]` extra.
        try:
            import duckdb
        except ModuleNotFoundError as e:
            if e.name != "duckdb":
                raise
            raise ModuleNotFoundError(_NO_DUCKDB, name="duckdb") from e

        connection = duckdb.connect(":memory:")

    cursor = connection.cursor()
    cursor.execute(rewritten_sql)
    columns = [d[0] for d in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]
