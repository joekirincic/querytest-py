from __future__ import annotations

from collections import Counter
from typing import Any

from ._engines import engine
from ._options import connection_factory
from .errors import InvalidArgumentError
from .rows import Rows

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


def connect(connection: Any | None) -> Any:
    """`connection`; when it is None, a connection from the `connection`
    option's factory, or else a fresh default connection."""
    if connection is not None:
        return connection
    factory = connection_factory()
    if factory is None:
        return _default_connection()
    made = factory()
    found = engine(made)
    if found is None or found[0] != "duckdb":
        close = getattr(made, "close", None)
        if callable(close):
            close()
        raise InvalidArgumentError(
            "The `connection` option configures the default in-memory DuckDB "
            "database, so it must return a DuckDB connection, not a "
            f"{type(made).__name__}. To run on another database, pass "
            "`connection`.",
            argument="connection",
        )
    return made


def run(rewritten_sql: str, connection: Any, params: Any | None = None) -> Rows:
    """Execute `rewritten_sql` on `connection`, with `params` when given, and
    return its rows as dicts, with the column names the driver reports.
    Whatever the driver raises propagates."""
    # Without parameters, call execute(sql) alone: some drivers read `%` in
    # the SQL as a placeholder only when they are given parameters.
    args = (rewritten_sql,) if params is None else (rewritten_sql, params)
    found = engine(connection)
    if found is not None and found[0] == "duckdb":
        # DuckDB's cursor() is not a DB-API cursor on the same session: it opens
        # a new connection to the same database, with default settings. The
        # caller's `SET TimeZone`, TEMP tables and variables would be lost, so
        # run on the connection itself, which DuckDB lets you do directly.
        cursor = connection.execute(*args)
    else:
        # For other drivers a cursor shares its connection's session.
        cursor = connection.cursor()
        cursor.execute(*args)
    columns = [d[0] for d in cursor.description]
    _check_unique(columns)
    rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
    return Rows(rows, columns)


def _check_unique(columns: list[str]) -> None:
    """Raise for a column name the query returns more than once: a row dict
    holds one value for it, so the others would be lost, and a test could
    pass on the one that is left."""
    repeated = [name for name, n in Counter(columns).items() if n > 1]
    if not repeated:
        return
    names = ", ".join(f"`{name}`" for name in repeated)
    raise InvalidArgumentError(
        f"The query returns more than one column with the same name: {names}. "
        "querytest gives each row as a dict, which holds one value for a "
        "name, so the others would be lost. Give each column its own name "
        "with `AS` (for a join, list the columns rather than `SELECT *`: "
        "`SELECT o.id AS order_id, u.id AS user_id, ...`). The query's "
        "columns are " + ", ".join(f"`{c}`" for c in columns) + ".",
        argument="sql",
    )


def execute(
    rewritten_sql: str, connection: Any | None = None, params: Any | None = None
) -> Rows:
    return run(rewritten_sql, connect(connection), params)
