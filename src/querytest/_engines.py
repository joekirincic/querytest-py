"""Which database engine a connection reaches, when querytest can tell.

One definition for both uses: run_mocked renders in that engine's dialect
(api.py), and a DuckDB connection runs the query itself rather than through
cursor() (execute.py).
"""

from __future__ import annotations

import sys
from typing import Any

from sqlglot.dialects.dialect import Dialect
from sqlglot.dialects.duckdb import DuckDB
from sqlglot.dialects.sqlite import SQLite

# The engines run_mocked recognizes from the connection: (module, class name,
# sqlglot dialect name, sqlglot dialect class, how to name the engine in a
# message). Only these two: a DB-API driver names a wire protocol, not a
# dialect (psycopg reaches Postgres, Redshift and CockroachDB; pyodbc reaches
# anything), so guessing from any other driver could translate into the wrong
# dialect without a word.
_ENGINES = (
    ("duckdb", "DuckDBPyConnection", "duckdb", DuckDB, "your DuckDB connection"),
    ("sqlite3", "Connection", "sqlite", SQLite, "your SQLite connection"),
)


def engine(connection: Any | None) -> tuple[str, type[Dialect], str] | None:
    """The dialect of the engine `connection` reaches, when querytest can tell:
    DuckDB for no connection (run_mocked opens an in-memory DuckDB database)
    and for a DuckDB connection, SQLite for a `sqlite3.Connection`, else None.

    Never imports a driver: a module that isn't loaded has no connections."""
    if connection is None:
        return "duckdb", DuckDB, "an in-memory DuckDB database (no `connection`)"
    for module, cls_name, dialect, dialect_cls, where in _ENGINES:
        cls = getattr(sys.modules.get(module), cls_name, None)
        if isinstance(cls, type) and isinstance(connection, cls):
            return dialect, dialect_cls, where
    return None


def reads_percent(connection: Any | None) -> bool:
    """Whether `connection`'s driver reads ``%`` in SQL it is given parameters
    for: DB-API paramstyle ``format`` (``%s``) or ``pyformat`` (``%(name)s``),
    as psycopg, psycopg2 and PyMySQL use. Such a driver turns ``%%`` into
    ``%``, and fails on a lone ``%`` it can't read as a placeholder.

    The paramstyle is the driver module's, found from the connection's class.
    """
    if connection is None:
        return False
    package = type(connection).__module__.partition(".")[0]
    paramstyle = getattr(sys.modules.get(package), "paramstyle", None)
    return paramstyle in ("format", "pyformat")
