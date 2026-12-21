"""The SQL in an `assert_query_result` failure, mock CTEs collapsed (#75).

Each mock CTE is shown as ``<name> AS (<N mock rows>)`` on a line of its own,
so the 30 lines go to the query rather than to mock rows. The rest of the
statement is exactly what ran.
"""

from __future__ import annotations

from typing import Any

import duckdb
import pandas as pd
import polars as pl
import pytest
from sqlglot.dialects.dialect import Dialects

import querytest.plan as plan_module
from querytest import analyze, assert_query_result

# This module stands in for a DB-API driver of paramstyle "pyformat", as in
# test_params.py: querytest finds the paramstyle on the connection's module.
paramstyle = "pyformat"

HEADING = "The rewritten SQL that ran, with the mock rows left out:"
RENDER_MOCKED = "For the full SQL, see `render_mocked(..., pretty=True)`."

ORDERS = [
    {"id": 1, "customer_id": 1, "status": "paid"},
    {"id": 2, "customer_id": 2, "status": "paid"},
    {"id": 3, "customer_id": 1, "status": "refunded"},
]
CUSTOMERS = [{"id": 1, "name": "ann"}, {"id": 2, "name": "bo"}]
REGIONS = [{"id": 1, "region": "north"}]


def _failure(*args: Any, **kwargs: Any) -> str:
    with pytest.raises(AssertionError) as info:
        assert_query_result(*args, **kwargs)
    return str(info.value)


def _excerpt(*args: Any, **kwargs: Any) -> str:
    """The SQL part of a failure: from its heading to the end."""
    message = _failure(*args, **kwargs)
    return message[message.index("The rewritten SQL that ran") :]


def _empty_mock(columns: dict[str, str]) -> dict[str, Any]:
    """`run_mocked` arguments for a mock of no rows, which needs its types.

    Kept to this one place: issue #109 replaces `schemas` with
    `mock_table(rows, types=...)`."""
    return {"mocks": {"t": []}, "schemas": {"t": columns}}


def test_several_mocks_one_line_each() -> None:
    sql = (
        "SELECT c.name, r.region FROM sales.orders o "
        "JOIN crm.customers c ON c.id = o.customer_id "
        "JOIN crm.regions r ON r.id = c.id ORDER BY c.name"
    )
    mocks = {
        "sales.orders": ORDERS,
        "crm.customers": CUSTOMERS,
        "crm.regions": REGIONS,
    }
    assert _excerpt(sql, mocks, [], "duckdb") == "\n".join(
        [
            HEADING,
            "WITH __qt_mock__sales__orders AS (<3 mock rows>),",
            "__qt_mock__crm__customers AS (<2 mock rows>),",
            "__qt_mock__crm__regions AS (<1 mock row>)",
            "SELECT",
            "  c.name,",
            "  r.region",
            "FROM __qt_mock__sales__orders AS o",
            "JOIN __qt_mock__crm__customers AS c",
            "  ON c.id = o.customer_id",
            "JOIN __qt_mock__crm__regions AS r",
            "  ON r.id = c.id",
            "ORDER BY",
            "  c.name",
            RENDER_MOCKED,
        ]
    )


def test_the_query_own_ctes_follow_the_mocks_on_a_line_of_their_own() -> None:
    sql = (
        "WITH paid AS (SELECT customer_id FROM orders WHERE status = 'paid'), "
        "named AS (SELECT c.name FROM paid p JOIN customers c ON c.id = p.customer_id)"
        " SELECT name FROM named ORDER BY name"
    )
    mocks = {"orders": ORDERS, "customers": CUSTOMERS}
    lines = _excerpt(sql, mocks, [], "duckdb").splitlines()
    assert lines[:5] == [
        HEADING,
        "WITH __qt_mock__orders AS (<3 mock rows>),",
        "__qt_mock__customers AS (<2 mock rows>),",
        "paid AS (",
        "  SELECT",
    ]
    # The query's own CTEs are as the generator writes them.
    assert "), named AS (" in lines
    full = analyze(sql, mocks, "duckdb").to_sql(pretty=True)
    assert full.endswith("\n".join(lines[3:-1]))


def test_a_mock_with_no_rows_and_one_with_one_row() -> None:
    empty = _excerpt(
        "SELECT a FROM t",
        expected=[{"a": 1}],
        source_dialect="duckdb",
        **_empty_mock({"a": "INTEGER"}),
    )
    assert "WITH __qt_mock__t AS (<0 mock rows>)\nSELECT" in empty
    one = _excerpt("SELECT a FROM t", {"t": [{"a": 1}]}, [], "duckdb")
    assert "WITH __qt_mock__t AS (<1 mock row>)\nSELECT" in one


def test_a_large_mock_written_as_text_collapses_too() -> None:
    # Mocks of 20 rows or more are rendered by another path (see _body.py).
    rows = [{"a": i, "b": f"v{i}"} for i in range(25)]
    excerpt = _excerpt("SELECT a FROM t", {"t": rows}, [], "duckdb")
    assert excerpt.splitlines()[1] == "WITH __qt_mock__t AS (<25 mock rows>)"
    assert "v24" not in excerpt


def test_select_cte() -> None:
    sql = (
        "WITH paid AS (SELECT id FROM orders WHERE status = 'paid'), "
        "n AS (SELECT COUNT(*) AS n FROM paid) SELECT n FROM n"
    )
    excerpt = _excerpt(
        sql, {"orders": ORDERS}, [{"id": 9}], "duckdb", select_cte="paid"
    )
    lines = excerpt.splitlines()
    assert lines[1:3] == ["WITH __qt_mock__orders AS (<3 mock rows>),", "paid AS ("]
    assert lines[-5:] == [")", "SELECT", "  *", "FROM paid", RENDER_MOCKED]


def test_a_passthrough_table_is_shown_by_name() -> None:
    connection = duckdb.connect()
    connection.execute("CREATE TABLE regions AS SELECT 1 AS id, 'north' AS region")
    sql = "SELECT c.name, r.region FROM customers c JOIN regions r ON r.id = c.id"
    excerpt = _excerpt(
        sql, {"customers": CUSTOMERS}, [], "duckdb", connection=connection
    )
    assert excerpt.splitlines()[1:3] == [
        "WITH __qt_mock__customers AS (<2 mock rows>)",
        "SELECT",
    ]
    assert "JOIN regions AS r" in excerpt


def test_with_no_mocks_the_sql_runs_as_shown() -> None:
    # Nothing is left out, so the heading and the end are as they were.
    connection = duckdb.connect()
    connection.execute("CREATE TABLE t AS SELECT 1 AS a")
    excerpt = _excerpt("SELECT a FROM t", {}, [], "duckdb", connection=connection)
    assert excerpt == "The rewritten SQL that ran:\nSELECT\n  a\nFROM t"


def test_mocks_from_data_frames() -> None:
    sql = "SELECT o.id, c.name FROM orders o JOIN customers c ON c.id = o.customer_id"
    mocks = {"orders": pd.DataFrame(ORDERS), "customers": pl.DataFrame(CUSTOMERS)}
    lines = _excerpt(sql, mocks, [], "duckdb").splitlines()
    assert lines[1:4] == [
        "WITH __qt_mock__orders AS (<3 mock rows>),",
        "__qt_mock__customers AS (<2 mock rows>)",
        "SELECT",
    ]


@pytest.mark.parametrize(
    "value",
    [
        "x') UNION ALL SELECT 1 AS id, ('",
        "__qt_mock__customers AS (<2 mock rows>), paid AS (",
        "WITH __qt_mock__orders AS (<9 mock rows>)",
        "(((",
        ")\nSELECT\n  *",
        "50% off %(c)s %%",
    ],
)
def test_mock_values_cannot_confuse_the_collapsing(value: str) -> None:
    sql = "SELECT o.note FROM orders o JOIN customers c ON c.id = o.id"
    plain = [{"id": 1, "note": "a"}, {"id": 2, "note": "b"}]
    tricky = [{"id": 1, "note": value}, {"id": 2, "note": value}]
    customers = [{"id": 1, "name": value}]
    expected = [{"note": "nothing"}]

    def excerpt(orders: list[dict[str, Any]]) -> str:
        mocks = {"orders": orders, "customers": customers}
        return _excerpt(sql, mocks, expected, "duckdb")

    assert excerpt(tricky) == excerpt(plain)
    assert value not in excerpt(tricky)


def test_a_query_cte_named_like_a_mock_cte_is_shown_in_full() -> None:
    sql = (
        "WITH __qt_mock__orders AS (SELECT id FROM orders WHERE id > 1) "
        "SELECT id FROM __qt_mock__orders"
    )
    lines = _excerpt(sql, {"orders": ORDERS}, [], "duckdb").splitlines()
    # The mock's CTE takes another name, and the query's own CTE stays.
    assert lines[1:4] == [
        "WITH __qt_mock__orders_2 AS (<3 mock rows>),",
        "__qt_mock__orders AS (",
        "  SELECT",
    ]


class _FakeCursor:
    description = [("id",)]

    def execute(self, *args: Any) -> None:
        pass

    def fetchall(self) -> list[tuple[Any, ...]]:
        return [(1,)]


class _FakeConnection:
    """A driver of paramstyle pyformat, which doubles % in mock values."""

    def cursor(self) -> _FakeCursor:
        return _FakeCursor()


def test_bind_parameters_with_percent_escaping() -> None:
    sql = "SELECT id FROM orders WHERE customer_id = %(c)s AND note LIKE '%%off'"
    mocks = {"orders": [{"id": 1, "customer_id": 7, "note": "50% off"}]}
    excerpt = _excerpt(
        sql,
        mocks,
        [{"id": 2}],
        "postgres",
        params={"c": 7},
        connection=_FakeConnection(),
    )
    # The mock's values, doubled for the driver, are left out; the query's
    # own text is as it ran.
    assert "off'" not in excerpt.replace("LIKE '%%off'", "")
    assert "customer_id = %(c)s" in excerpt
    assert "LIKE '%%off'" in excerpt
    assert excerpt.endswith(RENDER_MOCKED)


def test_a_long_query_is_cut_after_30_lines() -> None:
    columns = ", ".join(f"o.id AS c{i}" for i in range(40))
    sql = f"SELECT {columns} FROM orders o JOIN customers c ON c.id = o.id"
    mocks = {"orders": ORDERS, "customers": CUSTOMERS}
    lines = _excerpt(sql, mocks, [], "duckdb").splitlines()
    assert len(lines) == 1 + 30 + 1
    assert lines[1:4] == [
        "WITH __qt_mock__orders AS (<3 mock rows>),",
        "__qt_mock__customers AS (<2 mock rows>)",
        "SELECT",
    ]
    # 2 mock lines, SELECT, 40 columns, FROM, JOIN and ON: 46 lines.
    assert lines[-1] == "... 16 more lines: see `render_mocked(..., pretty=True)`."


def test_an_excerpt_of_exactly_30_lines_is_not_cut() -> None:
    # 1 mock line, SELECT, 27 columns and FROM.
    columns = ", ".join(f"a AS c{i}" for i in range(27))
    lines = _excerpt(f"SELECT {columns} FROM t", {"t": [{"a": 1}]}, [], "duckdb")
    lines = lines.splitlines()
    assert len(lines) == 1 + 30 + 1
    assert lines[-1] == RENDER_MOCKED


def test_without_an_excerpt_the_failure_still_shows_the_diff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*args: Any) -> str:
        raise RuntimeError("no excerpt")

    monkeypatch.setattr(plan_module.RewritePlan, "_render_collapsed", fail)
    message = _failure("SELECT a FROM t", {"t": [{"a": 1}]}, [{"a": 2}], "duckdb")
    assert message == (
        "The query's rows differ from `expected`.\n\nRow 1, 'a': actual 1, expected 2"
    )


# --- Every target dialect -------------------------------------------------------

DIALECTS = sorted(d.value for d in Dialects if d.value)

QUERIES = {
    "own CTEs": (
        "WITH p AS (SELECT id FROM orders), q AS (SELECT id FROM p) "
        "SELECT q.id, c.name FROM q JOIN customers c ON c.id = q.id",
        None,
    ),
    "no CTEs": (
        "SELECT o.id FROM orders o JOIN customers c ON c.id = o.id "
        "JOIN regions r ON r.id = o.id",
        None,
    ),
    "select_cte": (
        "WITH p AS (SELECT id FROM orders), q AS (SELECT id FROM p) "
        "SELECT q.id FROM q JOIN customers c ON c.id = q.id",
        "p",
    ),
    # Presto and Trino give every CTE of a WITH RECURSIVE a column list.
    "recursive": (
        "WITH RECURSIVE r AS (SELECT 1 AS n UNION ALL SELECT n + 1 FROM r "
        "WHERE n < 3) SELECT r.n FROM r JOIN orders o ON o.id = r.n "
        "JOIN customers c ON c.id = o.id",
        None,
    ),
}


@pytest.mark.parametrize("dialect", DIALECTS)
@pytest.mark.parametrize("query", list(QUERIES))
def test_every_dialect_collapses_mocks_and_keeps_the_query(
    dialect: str, query: str
) -> None:
    sql, select_cte = QUERIES[query]
    mocks = {
        "orders": [{"id": 1, "note": "first"}, {"id": 2, "note": "second"}],
        "customers": [{"id": 1, "name": "ann"}],
    }
    plan = analyze(sql, mocks, "postgres")
    full = plan.to_sql(dialect, select_cte, pretty=True)
    collapsed = plan._render_collapsed(dialect, select_cte, False)

    lines = collapsed.splitlines()
    # Some dialects write no RECURSIVE keyword.
    head = "WITH RECURSIVE " if full.startswith("WITH RECURSIVE ") else "WITH "
    assert lines[:2] == [
        f"{head}__qt_mock__orders AS (<2 mock rows>),",
        "__qt_mock__customers AS (<1 mock row>)" + ("" if query == "no CTEs" else ","),
    ]
    # Everything after the mocks is what ran, character for character.
    rest = "\n".join(lines[2:])
    assert full.endswith(rest)
    assert full[: -len(rest)].endswith((")\n", "), "))
    if query == "recursive" and dialect in ("presto", "trino"):
        # A column list on the mock CTE is left out with its rows.
        assert "__qt_mock__orders(id, note) AS (" in full
    for value in ("first", "second", "ann"):
        assert value not in collapsed


def test_the_collapsed_render_defaults_to_the_source_dialect() -> None:
    plan = analyze("SELECT a FROM t", {"t": [{"a": 1}]}, "postgres")
    assert plan._render_collapsed(None, None) == plan._render_collapsed(
        "postgres", None
    )
