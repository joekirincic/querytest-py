"""Which database engine a connection reaches, when querytest can tell.

One definition for both uses: run_mocked renders in that engine's dialect
(api.py), and a DuckDB connection runs the query itself rather than through
cursor() (execute.py).
"""

from __future__ import annotations

import re
import sys
from typing import Any

from sqlglot import exp
from sqlglot.dialects.dialect import Dialect
from sqlglot.dialects.duckdb import DuckDB
from sqlglot.dialects.mysql import MySQL
from sqlglot.dialects.postgres import Postgres
from sqlglot.dialects.sqlite import SQLite
from sqlglot.errors import ParseError, TokenError
from sqlglot.tokens import TokenType

from ._options import resolve_source_dialect
from ._validate import check_dialect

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


def sql_for_params(
    sql: str, source_dialect: str | None, connection: Any | None, params: object
) -> str:
    """Read the source driver's percent escapes when binding on DuckDB or SQLite.

    Do this before parsing (a doubled modulo is not SQL) and before inserting
    mock rows, whose values never went through the source driver.
    """
    if params is None or not isinstance(sql, str) or "%%" not in sql:
        return sql
    if engine(connection) is None:
        return sql  # The original driver still reads the escapes.
    source = resolve_source_dialect(source_dialect)
    check_dialect(source, "source_dialect")
    dialect = Dialect.get_or_raise(source)
    try:
        if isinstance(dialect, Postgres):
            # Let the parser distinguish id%s (modulo) from id = %s and a
            # slice's colon from :name. A ? is marked jdbc, :name holds a
            # string, and %(name)s holds an Identifier.
            unescaped = sql.replace("%%", "%")
            for tree in dialect.parse(unescaped):
                if tree and any(
                    not p.args.get("jdbc") and not isinstance(p.this, str)
                    for p in tree.find_all(exp.Placeholder)
                ):
                    return unescaped
        elif isinstance(dialect, MySQL):
            return _mysql_params(sql, dialect)
    except (ParseError, TokenError):
        pass  # Let analyze report the parse error as usual.
    return sql


# Read %% first so the s in an escaped modulo like "id %%s" stays a column.
_PERCENT_TOKEN = re.compile(r"%%|%(?:\((\w+)\))?s\b")


def _mysql_params(sql: str, dialect: MySQL) -> str:
    """MySQL's parser accepts ? and :name but not the driver's %s and %(name)s.
    Only a % token can start one, never text in a string, identifier or comment.
    """
    percents = set()
    for token in dialect.tokenize(sql):
        if token.token_type in (TokenType.PLACEHOLDER, TokenType.COLON):
            return sql
        if token.token_type == TokenType.MOD:
            percents.add(token.start)

    parts = []
    start = 0
    for match in _PERCENT_TOKEN.finditer(sql):
        if match[0] == "%%" or match.start() not in percents:
            continue
        parts.append(sql[start : match.start()])
        parts.append(f":{match[1]}" if match[1] else "?")
        start = match.end()
    if not parts:
        return sql
    parts.append(sql[start:])
    return "".join(parts).replace("%%", "%")
