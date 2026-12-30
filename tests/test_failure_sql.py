"""The SQL in an `assert_query_result` failure, mock CTEs collapsed (#75).

Each mock CTE is shown as ``<name> AS (<N mock rows>)`` on a line of its own,
so the 30 lines go to the query rather than to mock rows. The rest of the
statement is exactly what ran.
"""

from __future__ import annotations

import re
import warnings
from typing import Any

import duckdb
import pandas as pd
import polars as pl
import pytest
from sqlglot.dialects.dialect import Dialects
from sqlglot.generator import _DISPATCH_CACHE

import querytest._excerpt as excerpt_module
import querytest.assertions as assertions_module
import querytest.plan as plan_module
from querytest import (
    LargeMockWarning,
    RewritePlan,
    analyze,
    assert_query_result,
    mock_table,
    render_mocked,
)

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


def _sql_of(excerpt: str) -> str:
    """The SQL lines of an excerpt: without its heading and closing line."""
    return "\n".join(excerpt.splitlines()[1:-1])


# A whole line for a mock CTE, as the collapsing writes it.
_MOCK_LINE = re.compile(
    r"^ *(?:WITH (?:RECURSIVE )?)?(\w+) AS \(<\d+ mock rows?>\)(?=,?$)", re.MULTILINE
)


def _assert_is_the_full_render(collapsed: str, full: str, mocks: int = 2) -> None:
    """Assert that `collapsed` is `full` with each mock CTE's body left out:
    the same text before the first mock CTE and after the last one, and
    `mocks` mock CTEs between, in order. Mock values must hold no
    parentheses."""
    lines = list(_MOCK_LINE.finditer(collapsed))
    names = [m.group(1) for m in lines]
    assert len(names) == mocks
    starts = [full.index(f"{name} AS (\n") for name in names]
    assert starts == sorted(starts)
    # Before the first: the same text.
    assert collapsed[: lines[0].start(1)] == full[: starts[0]]
    # After the last: in `full`, past the parenthesis that closes it.
    after_collapsed = collapsed[lines[-1].end() :]
    pos = starts[-1] + len(f"{names[-1]} AS (")
    depth = 1
    while depth:
        depth += {"(": 1, ")": -1}.get(full[pos], 0)
        pos += 1
    after_full = full[pos:]
    if after_collapsed.startswith(","):
        # The query's first CTE: on a line of its own, not after ", ".
        assert after_full.startswith(", ")
        assert after_collapsed[1:].lstrip(" \n") == after_full[2:]
    else:
        assert after_collapsed == after_full


def _empty_mock(columns: dict[str, str]) -> dict[str, Any]:
    """`run_mocked` arguments for a mock of no rows, which needs its types."""
    return {"mocks": {"t": mock_table([], types=columns)}}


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
    # Mock values are never written on the collapsed path, by design; this
    # guards that design. The values do reach the SQL that ran, yet the
    # excerpt is the one benign values give, which matches the full render.
    sql = "SELECT o.note FROM orders o JOIN customers c ON c.id = o.id"
    plain = {
        "orders": [{"id": 1, "note": "a"}, {"id": 2, "note": "b"}],
        "customers": [{"id": 1, "name": "c"}],
    }
    tricky = {
        "orders": [{"id": 1, "note": value}, {"id": 2, "note": value}],
        "customers": [{"id": 1, "name": value}],
    }
    expected = [{"note": "nothing"}]
    escaped = value.replace("'", "''")
    assert escaped in analyze(sql, tricky, "duckdb").to_sql(pretty=True)

    excerpt = _excerpt(sql, tricky, expected, "duckdb")
    assert excerpt == _excerpt(sql, plain, expected, "duckdb")
    assert excerpt.splitlines()[1:3] == [
        "WITH __qt_mock__orders AS (<2 mock rows>),",
        "__qt_mock__customers AS (<1 mock row>)",
    ]
    _assert_is_the_full_render(
        _sql_of(excerpt), analyze(sql, plain, "duckdb").to_sql(pretty=True)
    )


def test_the_query_text_may_hold_the_mock_line_pattern() -> None:
    literal = "WITH __qt_mock__orders AS (<2 mock rows>), x"
    sql = (
        "WITH __qt_mock__orders AS (SELECT id FROM orders) "
        f"SELECT id, '{literal}' AS note FROM __qt_mock__orders"
    )
    mocks = {"orders": [{"id": 1}, {"id": 2}]}
    excerpt = _sql_of(_excerpt(sql, mocks, [], "duckdb"))
    assert excerpt.splitlines()[:2] == [
        "WITH __qt_mock__orders_2 AS (<2 mock rows>),",
        "__qt_mock__orders AS (",
    ]
    assert f"'{literal}' AS note" in excerpt
    _assert_is_the_full_render(
        excerpt, analyze(sql, mocks, "duckdb").to_sql(pretty=True), mocks=1
    )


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


def test_translated_query_shows_the_percent_that_ran() -> None:
    excerpt = _excerpt(
        "SELECT '50%%' AS note FROM orders WHERE id = %(id)s",
        {"orders": ORDERS},
        [{"note": "other"}],
        "postgres",
        params={"id": 1},
    )
    assert "'50%' AS note" in excerpt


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


def test_if_collapsing_fails_the_sql_is_shown_in_full(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # As if a sqlglot release no longer reached the handlers querytest sets:
    # the mocks would be written out, which the collapsing detects.
    monkeypatch.setattr(excerpt_module, "_collapse", lambda generator: None)
    sql = "WITH p AS (SELECT a FROM t) SELECT a FROM p"
    message = _failure(sql, {"t": [{"a": 1}]}, [{"a": 2}], "duckdb")
    assert message == "\n".join(
        [
            "The query's rows differ from `expected`.",
            "",
            "Row 1, 'a': actual 1, expected 2",
            "",
            "The rewritten SQL that ran:",
            analyze(sql, {"t": [{"a": 1}]}, "duckdb").to_sql(pretty=True),
        ]
    )


def test_if_collapsing_fails_a_long_sql_is_cut_as_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(excerpt_module, "_collapse", lambda generator: None)
    mocks = {"t": [{"a": i} for i in range(40)]}
    lines = _excerpt("SELECT a FROM t", mocks, [], "postgres").splitlines()
    assert lines[:3] == [
        "The rewritten SQL that ran:",
        "WITH __qt_mock__t AS (",
        "  SELECT",
    ]
    assert len(lines) == 1 + 30 + 1
    assert lines[-1] == (
        '... 94 more lines: see `analyze(...).to_sql("duckdb", pretty=True)`.'
    )


def test_if_no_sql_can_be_rendered_the_failure_still_shows_the_diff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*args: Any) -> Any:
        raise RuntimeError("no SQL")

    real = assertions_module.analyze

    def broken(*args: Any, **kwargs: Any) -> Any:
        plan = real(*args, **kwargs)
        monkeypatch.setattr(plan, "_render_collapsed", fail)
        monkeypatch.setattr(plan, "_render", fail)
        return plan

    # Only the plan the failure message renders from is broken, not the run.
    monkeypatch.setattr(assertions_module, "analyze", broken)
    message = _failure("SELECT a FROM t", {"t": [{"a": 1}]}, [{"a": 2}], "duckdb")
    assert message == (
        "The query's rows differ from `expected`.\n\nRow 1, 'a': actual 1, expected 2"
    )


@pytest.mark.parametrize("collapsing", [True, False], ids=["collapsed", "fallback"])
def test_a_large_mock_warns_once_in_a_failing_assertion(
    monkeypatch: pytest.MonkeyPatch, collapsing: bool
) -> None:
    monkeypatch.setattr(plan_module, "LARGE_MOCK_ROWS", 3)
    if not collapsing:
        monkeypatch.setattr(excerpt_module, "_collapse", lambda generator: None)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        _failure("SELECT a FROM t", {"t": [{"a": i} for i in range(5)]}, [], "duckdb")
    assert [w.category for w in caught] == [LargeMockWarning]


def test_with_no_mocks_a_long_sql_is_cut_as_before() -> None:
    connection = duckdb.connect()
    connection.execute("CREATE TABLE t AS SELECT 1 AS a")
    columns = ", ".join(f"a AS c{i}" for i in range(40))
    lines = _excerpt(
        f"SELECT {columns} FROM t", {}, [], "duckdb", connection=connection
    )
    lines = lines.splitlines()
    assert lines[:3] == ["The rewritten SQL that ran:", "SELECT", "  a AS c0,"]
    assert len(lines) == 1 + 30 + 1
    # SELECT, 40 columns and FROM: 42 lines.
    assert lines[-1] == "... 12 more lines: see `render_mocked(..., pretty=True)`."


# --- The pointer to the full SQL -------------------------------------------------

SELECT_CTE_SQL = "WITH p AS (SELECT a FROM t WHERE a > 0) SELECT COUNT(*) AS n FROM p"


def test_a_translated_select_cte_is_named_in_the_pointer() -> None:
    mocks = {"t": [{"a": 1}]}
    lines = _excerpt(SELECT_CTE_SQL, mocks, [{"a": 2}], "postgres", select_cte="p")
    lines = lines.splitlines()
    assert lines[-4:] == [
        "SELECT",
        "  *",
        "FROM p",
        'For the full SQL, see `analyze(...).to_sql("duckdb", select_cte="p", '
        "pretty=True)`.",
    ]
    # That call is the statement that ran.
    plan = analyze(SELECT_CTE_SQL, mocks, "postgres")
    assert plan.to_sql("duckdb", select_cte="p", pretty=True).endswith(
        "\n".join(lines[-4:-1])
    )


def test_a_cut_select_cte_is_named_in_the_pointer() -> None:
    columns = ", ".join(f"a AS c{i}" for i in range(40))
    sql = f"WITH p AS (SELECT {columns} FROM t) SELECT 1 AS x"
    lines = _excerpt(sql, {"t": [{"a": 1}]}, [], "postgres", select_cte="p")
    assert lines.splitlines()[-1] == (
        '... 18 more lines: see `analyze(...).to_sql("duckdb", select_cte="p", '
        "pretty=True)`."
    )


def test_an_untranslated_select_cte_points_at_render_mocked_as_it_was_called() -> None:
    # render_mocked takes select_cte as assert_query_result does, so the
    # same arguments give the statement that ran.
    mocks = {"t": [{"a": 1}]}
    excerpt = _excerpt(SELECT_CTE_SQL, mocks, [{"a": 2}], "duckdb", select_cte="p")
    assert excerpt.endswith(RENDER_MOCKED)
    plan = analyze(SELECT_CTE_SQL, mocks, "duckdb")
    assert (
        render_mocked(SELECT_CTE_SQL, mocks, "duckdb", select_cte="p", pretty=True)
        == plan._render("duckdb", "p", True)[0]
    )


# --- No trace left ----------------------------------------------------------------


@pytest.mark.parametrize("dialect", ["duckdb", "athena"])
def test_a_failure_leaves_later_renders_unchanged(dialect: str) -> None:
    sql = (
        "WITH p AS (SELECT id FROM orders) "
        "SELECT p.id FROM p JOIN customers c ON c.id = p.id"
    )
    mocks = {"orders": ORDERS, "customers": CUSTOMERS}

    def renders() -> tuple[str, str]:
        plan = analyze(sql, mocks, dialect)
        return (
            plan.to_sql(dialect, pretty=True),
            render_mocked(sql, mocks, dialect, pretty=True),
        )

    before = renders()
    cache = {cls: dict(table) for cls, table in _DISPATCH_CACHE.items()}
    # An unknown connection runs the query in its own dialect.
    excerpt = _excerpt(sql, mocks, [{"id": 99}], dialect, connection=_FakeConnection())
    assert "__qt_mock__orders AS (<3 mock rows>)," in excerpt

    assert renders() == before
    for cls, table in cache.items():
        assert _DISPATCH_CACHE[cls] == table
    # Only generator instances were changed, never a shared table.
    assert not any(
        getattr(handler, "__module__", None) == excerpt_module.__name__
        for table in _DISPATCH_CACHE.values()
        for handler in table.values()
    )


# --- Where a dialect puts the WITH --------------------------------------------------

STRUCTURES = {
    # sqlglot rewrites DISTINCT ON for these into a subquery, and the WITH,
    # mocks included, moves into it.
    "DISTINCT ON to sqlite": (
        "WITH x AS (SELECT id, c FROM orders) SELECT DISTINCT ON (c) id, c "
        "FROM x JOIN customers k ON k.id = x.c ORDER BY c, id",
        "sqlite",
    ),
    "DISTINCT ON to tsql": (
        "WITH x AS (SELECT id, c FROM orders) SELECT DISTINCT ON (c) id, c "
        "FROM x JOIN customers k ON k.id = x.c ORDER BY c, id",
        "tsql",
    ),
    "nested WITH": (
        "SELECT * FROM (WITH y AS (SELECT id FROM orders) SELECT id FROM y) s "
        "JOIN customers k ON k.id = s.id",
        "duckdb",
    ),
    "top-level UNION": (
        "SELECT id FROM orders UNION ALL SELECT id FROM customers",
        "duckdb",
    ),
}


@pytest.mark.parametrize("structure", list(STRUCTURES))
def test_where_the_with_ends_up(structure: str) -> None:
    sql, target = STRUCTURES[structure]
    mocks = {"orders": [{"id": 1, "c": 2}, {"id": 2, "c": 2}], "customers": [{"id": 2}]}
    plan = analyze(sql, mocks, "postgres")
    collapsed = plan._render_collapsed(target, None)
    full = plan.to_sql(target, pretty=True)
    assert "__qt_mock__orders AS (<2 mock rows>),\n" in collapsed
    assert "__qt_mock__customers AS (<1 mock row>)" in collapsed
    _assert_is_the_full_render(collapsed, full)
    if structure.startswith("DISTINCT ON"):
        # The WITH is indented in the subquery; so is the second mock line.
        assert "\n  WITH __qt_mock__orders AS (<2 mock rows>),\n" in collapsed
        assert "\n  __qt_mock__customers AS (<1 mock row>),\n  x AS (\n" in collapsed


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


# --- mock_table (#109) ---------------------------------------------------------


def test_mock_tables_collapse_with_their_row_counts() -> None:
    # Rows, a DataFrame and no rows, each wrapped in mock_table.
    sql = "SELECT a.x, b.y FROM a, b, c"
    mocks = {
        "a": mock_table([{"x": 1}, {"x": 2}, {"x": 3}], types={"x": "INT"}),
        "b": mock_table(pd.DataFrame({"y": [1.5, float("nan")]})),
        "c": mock_table([], types={"z": "TEXT"}),
    }
    # The mock with no rows makes the result empty, so expect a row.
    excerpt = _excerpt(sql, mocks, [{"x": 1, "y": 1.5}], "duckdb")
    assert "WITH __qt_mock__a AS (<3 mock rows>)," in excerpt
    assert "__qt_mock__b AS (<2 mock rows>)," in excerpt
    assert "__qt_mock__c AS (<0 mock rows>)" in excerpt
    assert excerpt.endswith(RENDER_MOCKED)
    full = analyze(sql, mocks, "duckdb").to_sql(pretty=True)
    _assert_is_the_full_render(_sql_of(excerpt), full, mocks=3)


def test_mock_tables_fall_back_to_the_full_sql(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: Any, **kwargs: Any) -> str:
        raise RuntimeError("collapsing failed")

    monkeypatch.setattr(RewritePlan, "_render_collapsed", fail)
    mocks = {"t": mock_table([{"a": 1}], types={"a": "BIGINT"})}
    excerpt = _excerpt("SELECT a FROM t", mocks, [], "duckdb")
    assert excerpt.splitlines()[0] == "The rewritten SQL that ran:"
    assert "CAST(1 AS BIGINT) AS a" in excerpt
