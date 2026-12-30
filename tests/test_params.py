"""Bind parameters: `run_mocked(..., params=...)` (#30)."""

from __future__ import annotations

import contextlib
import sqlite3
from typing import Any

import duckdb
import pytest

from querytest import ExecutionError, analyze, mock_table, run_mocked

# This module stands in for a DB-API driver: `_FakeConnection` is defined
# here, and querytest finds a connection's paramstyle on its class's module.
paramstyle = "pyformat"

ORDERS = {
    "orders": [
        {"id": 1, "customer_id": 7, "note": "50% off"},
        {"id": 2, "customer_id": 8, "note": "full price"},
        {"id": 3, "customer_id": 7, "note": "100%"},
    ]
}


class _FakeCursor:
    def __init__(self, calls: list[tuple[Any, ...]]) -> None:
        self._calls = calls
        self.description = [("id",)]

    def execute(self, *args: Any) -> None:
        self._calls.append(args)

    def fetchall(self) -> list[tuple[Any, ...]]:
        return [(1,)]


class _FakeConnection:
    """Records what run_mocked passes to cursor.execute."""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self.calls)


# --- DuckDB: placeholders are translated ---------------------------------------


@pytest.mark.parametrize(
    "sql, params",
    [
        ("SELECT id FROM orders WHERE customer_id = %(c)s ORDER BY id", {"c": 7}),
        ("SELECT id FROM orders WHERE customer_id = %s ORDER BY id", [7]),
        ("SELECT id FROM orders WHERE customer_id = $1 ORDER BY id", [7]),
        ("SELECT id FROM orders WHERE customer_id = :c ORDER BY id", {"c": 7}),
    ],
    ids=["pyformat", "format", "numeric", "named"],
)
def test_postgres_placeholders_on_duckdb(sql: str, params: Any) -> None:
    rows = run_mocked(sql, ORDERS, "postgres", params=params)
    assert rows == [{"id": 1}, {"id": 3}]


def test_params_on_a_duckdb_connection() -> None:
    connection = duckdb.connect()
    rows = run_mocked(
        "SELECT id FROM orders WHERE customer_id = %(c)s ORDER BY id",
        ORDERS,
        "postgres",
        params={"c": 8},
        connection=connection,
    )
    assert rows == [{"id": 2}]


def test_a_tuple_of_values() -> None:
    sql = "SELECT id FROM orders WHERE customer_id = %s AND id > %s"
    assert run_mocked(sql, ORDERS, "postgres", params=(7, 1)) == [{"id": 3}]


def test_a_percent_in_a_mock_value_is_left_alone_on_duckdb() -> None:
    rows = run_mocked(
        "SELECT note FROM orders WHERE id = %(id)s",
        ORDERS,
        "postgres",
        params={"id": 1},
    )
    assert rows == [{"note": "50% off"}]


@pytest.mark.parametrize("placeholder, params", [("%(id)s", {"id": 3}), ("%s", [3])])
def test_translating_percent_placeholders_unescapes_the_query(
    placeholder: str, params: Any
) -> None:
    # LIKE would match the same rows with one or two wildcards (#149).
    sql = f"SELECT id FROM orders WHERE note = '100%%' AND id = {placeholder}"
    rows = run_mocked(sql, ORDERS, "postgres", params=params, strict_translation=True)
    assert rows == [{"id": 3}]
    with contextlib.closing(sqlite3.connect(":memory:")) as conn:
        rows = run_mocked(sql, ORDERS, "postgres", params=params, connection=conn)
    assert rows == [{"id": 3}]


def test_only_the_query_is_unescaped_and_only_once() -> None:
    rows = run_mocked(
        "SELECT note, '%%%%' AS pair FROM orders WHERE id = %s",
        {"orders": [{"id": 1, "note": "50%% off"}]},
        "postgres",
        params=[1],
    )
    assert rows == [{"note": "50%% off", "pair": "%%"}]


@pytest.mark.parametrize(
    "placeholder, params, expected",
    [
        ("%s", [1], "2026-12"),
        ("%(id)s", {"id": 1}, "2026-12"),
        ("?", [1], "%Y-%m"),
        (":id", {"id": 1}, "%Y-%m"),
    ],
)
def test_percent_escapes_in_a_mysql_date_format(
    placeholder: str, params: Any, expected: str
) -> None:
    rows = run_mocked(
        f"SELECT DATE_FORMAT(d, '%%Y-%%m') AS ym FROM t WHERE id = {placeholder}",
        {"t": [{"id": 1, "d": "2026-12-24"}]},
        "mysql",
        params=params,
    )
    assert rows == [{"ym": expected}]


def test_a_slice_colon_is_not_a_named_placeholder() -> None:
    sql = "SELECT '%%' AS note, ARRAY[1, 2][1:1] AS part FROM orders WHERE id = %s"
    rows = run_mocked(sql, ORDERS, "postgres", params=[1])
    assert rows == [{"note": "%", "part": [1]}]


@pytest.mark.parametrize("source", ["postgres", "mysql"])
def test_modulo_before_a_column_named_s(source: str) -> None:
    mocks = {"t": [{"id": 3, "s": 2}]}
    escaped = "SELECT id %%s AS n FROM t WHERE id = %s"
    assert run_mocked(escaped, mocks, source, params=[3]) == [{"n": 1}]
    plain = "SELECT id %s AS n, '%%' AS note FROM t WHERE id = ?"
    rows = run_mocked(plain, mocks, source, params=[3])
    assert rows == [{"n": 1, "note": "%%"}]


@pytest.mark.parametrize(
    "value, params",
    [(":id", {"id": 1}), ("?", [1]), ("$1", [1]), ("1", None), ("1", [])],
)
def test_other_placeholders_keep_double_percents(value: str, params: Any) -> None:
    sql = f"SELECT '%% %s' AS note FROM orders WHERE id = {value} /* %(id)s */"
    rows = run_mocked(sql, ORDERS, "postgres", params=params)
    assert rows == [{"note": "%% %s"}]


def test_a_wrong_number_of_values_is_the_engine_error() -> None:
    with pytest.raises(ExecutionError) as info:
        run_mocked("SELECT id FROM orders WHERE id = %s", ORDERS, "postgres", params=[])
    assert isinstance(info.value.__cause__, duckdb.InvalidInputException)


# --- SQLite: placeholders are translated ---------------------------------------


@pytest.mark.parametrize(
    "sql, params",
    [
        ("SELECT id FROM orders WHERE customer_id = %(c)s ORDER BY id", {"c": 7}),
        ("SELECT id FROM orders WHERE customer_id = %s ORDER BY id", [7]),
    ],
    ids=["pyformat", "format"],
)
def test_postgres_placeholders_on_sqlite(sql: str, params: Any) -> None:
    with contextlib.closing(sqlite3.connect(":memory:")) as conn:
        rows = run_mocked(sql, ORDERS, "postgres", params=params, connection=conn)
    assert rows == [{"id": 1}, {"id": 3}]


# Numbered placeholders bind by number on SQLite, in any order (#73). sqlglot
# writes `$1` as `@1`, which `sqlite3` binds by position of appearance.
_NUMBERED = "SELECT id FROM orders WHERE id < $2 AND customer_id = $1 ORDER BY id"


@pytest.mark.parametrize("source", ["postgres", "duckdb", "snowflake"])
@pytest.mark.parametrize("params", [[7, 3], (7, 3), {"1": 7, "2": 3}])
@pytest.mark.filterwarnings("error")
def test_numbered_placeholders_bind_by_number_on_sqlite(
    source: str, params: Any
) -> None:
    with contextlib.closing(sqlite3.connect(":memory:")) as conn:
        rows = run_mocked(_NUMBERED, ORDERS, source, params=params, connection=conn)
    assert rows == run_mocked(_NUMBERED, ORDERS, source, params=[7, 3])
    assert rows == [{"id": 1}]


@pytest.mark.filterwarnings("error")
def test_a_repeated_numbered_placeholder_on_sqlite() -> None:
    sql = "SELECT id FROM orders WHERE customer_id = $1 OR id = $1 ORDER BY id"
    with contextlib.closing(sqlite3.connect(":memory:")) as conn:
        rows = run_mocked(sql, ORDERS, "postgres", params=[7], connection=conn)
    assert rows == run_mocked(sql, ORDERS, "postgres", params=[7])


def test_numbered_placeholders_render_as_question_mark_numbers_for_sqlite() -> None:
    plan = analyze(_NUMBERED, ORDERS, "postgres")
    assert "id < ?2 AND customer_id = ?1" in plan.to_sql("sqlite")
    # Other targets, and named placeholders, are untouched.
    assert "id < $2 AND customer_id = $1" in plan.to_sql("duckdb")
    named = analyze("SELECT id FROM orders WHERE id = %(i)s", ORDERS, "postgres")
    assert "id = :i" in named.to_sql("sqlite")


# --- Any other connection: placeholders and values as given -------------------


def test_other_drivers_get_the_sql_and_params_as_written() -> None:
    connection = _FakeConnection()
    run_mocked(
        "SELECT id FROM orders WHERE customer_id = %(c)s",
        {"orders": [{"id": 1, "customer_id": 7}]},
        "postgres",
        params={"c": 7},
        connection=connection,
    )
    ((sql, params),) = connection.calls
    assert "customer_id = %(c)s" in sql
    assert params == {"c": 7}


def test_without_params_execute_gets_the_sql_alone() -> None:
    # A pyformat driver reads `%` only when it is given parameters.
    connection = _FakeConnection()
    run_mocked("SELECT id FROM orders", ORDERS, "postgres", connection=connection)
    ((sql,),) = connection.calls
    assert "'50% off'" in sql


def test_percent_in_mock_values_is_doubled_for_a_pyformat_driver() -> None:
    connection = _FakeConnection()
    run_mocked(
        "SELECT id FROM orders WHERE customer_id = %(c)s AND note LIKE '%%off'",
        {"orders": mock_table(ORDERS["orders"], types={"note": "TEXT"})},
        "postgres",
        params={"c": 7},
        connection=connection,
    )
    ((sql, _),) = connection.calls
    # The mock values are doubled; the query's own text is left as written.
    assert "'50%% off'" in sql
    assert "'100%%'" in sql
    assert "LIKE '%%off'" in sql
    assert "%(c)s" in sql


def test_percent_doubling_covers_large_mocks() -> None:
    # Mocks of 20 rows or more are written as text, by another path.
    connection = _FakeConnection()
    rows = [{"id": i, "note": f"{i}%"} for i in range(30)]
    run_mocked(
        "SELECT id FROM orders WHERE id = %s",
        {"orders": rows},
        "postgres",
        params=[1],
        connection=connection,
    )
    ((sql, _),) = connection.calls
    assert "'29%%'" in sql
    assert "'29%'" not in sql


def test_no_doubling_for_a_driver_that_does_not_read_percent() -> None:
    connection = _FakeConnection()
    global paramstyle
    paramstyle = "qmark"
    try:
        run_mocked(
            "SELECT id FROM orders WHERE id = ?",
            ORDERS,
            "postgres",
            params=[1],
            connection=connection,
        )
    finally:
        paramstyle = "pyformat"
    ((sql, _),) = connection.calls
    assert "'50% off'" in sql
