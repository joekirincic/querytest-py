from __future__ import annotations

import sqlglot
from sqlglot import exp

from querytest.matching import normalize_key, normalize_table


def _table_of(sql: str, dialect: str) -> exp.Table:
    parsed = sqlglot.parse_one(sql, read=dialect)
    table = parsed.find(exp.Table)
    assert table is not None
    return table


def test_postgres_unquoted_lowercases() -> None:
    t = _table_of("SELECT * FROM Users", "postgres")
    assert normalize_table(t, "postgres") == "users"


def test_postgres_quoted_preserves_case() -> None:
    t = _table_of('SELECT * FROM "Users"', "postgres")
    assert normalize_table(t, "postgres") == "Users"


def test_qualified_name_three_parts() -> None:
    t = _table_of("SELECT * FROM proj.dataset.table", "bigquery")
    assert normalize_table(t, "bigquery") == "proj.dataset.table"


def test_normalize_key_round_trip() -> None:
    assert normalize_key("Users", "postgres") == "users"
    assert normalize_key('"Users"', "postgres") == "Users"
    assert normalize_key("a.b", "postgres") == "a.b"
