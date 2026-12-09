from __future__ import annotations

import sys
from typing import Any

_NO_DUCKDB = (
    "run_mocked() with no `connection` runs the query on an in-memory DuckDB "
    "database, and the duckdb package is not installed. Install it with "
    "`pip install 'querytest[duckdb]'` (or `uv add 'querytest[duckdb]'`), or "
    "pass `connection=` (any DB-API 2.0 connection, e.g. sqlite3.connect()). "
    "render_mocked() and analyze() do not need duckdb."
)

# The session time zone of the default connection. DuckDB otherwise takes the
# operating system's zone, so a TIMESTAMPTZ would be bucketed, extracted and
# returned in local time and the same test would give different rows on a
# laptop and in CI.
_DEFAULT_TIME_ZONE = "UTC"


def _default_connection() -> Any:
    # duckdb is the optional `querytest[duckdb]` extra.
    try:
        import duckdb
    except ModuleNotFoundError as e:
        if e.name != "duckdb":
            raise
        raise ModuleNotFoundError(_NO_DUCKDB, name="duckdb") from e

    connection = duckdb.connect(":memory:")
    # Not `duckdb.connect(config={"TimeZone": ...})`: DuckDB refuses that,
    # since the setting belongs to the ICU extension, which loads only after
    # the database opens. GLOBAL so that every cursor of this database gets it.
    connection.execute(f"SET GLOBAL TimeZone = '{_DEFAULT_TIME_ZONE}'")
    return connection


def _is_duckdb(connection: Any) -> bool:
    # A DuckDB connection can only exist if duckdb has been imported, so
    # checking sys.modules avoids importing it (it is an optional extra).
    duckdb = sys.modules.get("duckdb")
    return duckdb is not None and isinstance(connection, duckdb.DuckDBPyConnection)


def execute(rewritten_sql: str, connection: Any | None = None) -> list[dict]:
    if connection is None:
        connection = _default_connection()

    if _is_duckdb(connection):
        # DuckDB's cursor() is not a DB-API cursor on the same session: it opens
        # a new connection to the same database, with default settings. The
        # caller's `SET TimeZone`, TEMP tables and variables would be lost, so
        # run on the connection itself, which DuckDB lets you do directly.
        cursor = connection.execute(rewritten_sql)
    else:
        # For other drivers a cursor shares its connection's session.
        cursor = connection.cursor()
        cursor.execute(rewritten_sql)
    columns = [d[0] for d in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]
