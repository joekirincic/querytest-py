"""Which statements querytest rewrites, and what counts as a table:
table-valued functions in FROM (#35) and non-query statements (#39)."""

from __future__ import annotations

import datetime as dt

import pytest

from querytest import (
    QuerytestError,
    UnsupportedStatementError,
    analyze,
    render_mocked,
    run_mocked,
)

# --- #35: a table-valued function reads no table ------------------------------


@pytest.mark.parametrize(
    ("sql", "dialect"),
    [
        ("SELECT * FROM generate_series(1, 3)", "postgres"),
        ("SELECT d FROM generate_series(1, 3) AS g(d)", "postgres"),
        (
            "SELECT x FROM generate_series(1, 3) AS g(x), "
            "LATERAL generate_series(1, x)",
            "postgres",
        ),
        ("SELECT * FROM range(3)", "duckdb"),
    ],
)
def test_a_table_valued_function_is_not_a_table(sql: str, dialect: str) -> None:
    plan = analyze(sql, {}, dialect)
    assert plan.passthrough == frozenset()
    assert plan.mocked == frozenset()


def test_a_date_spine_joins_a_mocked_table() -> None:
    sql = (
        "SELECT d::date AS day, COUNT(o.id) AS n "
        "FROM generate_series('2024-03-01'::date, '2024-03-03'::date, "
        "interval '1 day') AS g(d) "
        "LEFT JOIN orders o ON o.placed = d::date "
        "GROUP BY 1 ORDER BY 1"
    )
    mocks = {"orders": [{"id": 1, "placed": dt.date(2024, 3, 2)}]}
    plan = analyze(sql, mocks, "postgres")
    assert plan.mocked == frozenset({"orders"}) and plan.passthrough == frozenset()
    rows = run_mocked(sql, mocks, "postgres", strict=True)
    assert [(r["day"], r["n"]) for r in rows] == [
        (dt.date(2024, 3, 1), 0),
        (dt.date(2024, 3, 2), 1),
        (dt.date(2024, 3, 3), 0),
    ]


def test_a_real_table_beside_a_function_is_still_found() -> None:
    plan = analyze("SELECT * FROM range(3) AS r, t", {}, "duckdb")
    assert plan.passthrough == frozenset({"t"})


# --- #39: only queries are rewritten -----------------------------------------------


@pytest.mark.parametrize(
    ("sql", "dialect", "kind", "hint"),
    [
        (
            "CREATE OR REPLACE TABLE `p.d.out` AS SELECT id FROM `p.d.emp`",
            "bigquery",
            "CREATE TABLE",
            True,
        ),
        ("INSERT INTO x SELECT * FROM y", "postgres", "INSERT", True),
        ("UPDATE t SET a = 1 FROM u WHERE t.id = u.id", "postgres", "UPDATE", False),
        ("DELETE FROM t USING u WHERE t.id = u.id", "postgres", "DELETE", False),
        (
            "MERGE INTO t USING s ON t.id = s.id WHEN MATCHED THEN DELETE",
            "postgres",
            "MERGE",
            False,
        ),
        ("CREATE VIEW v AS SELECT 1 AS a", "duckdb", "CREATE VIEW", True),
    ],
)
def test_a_statement_that_is_not_a_query_is_rejected(
    sql: str, dialect: str, kind: str, hint: bool
) -> None:
    with pytest.raises(UnsupportedStatementError) as excinfo:
        analyze(sql, {}, dialect)
    message = str(excinfo.value)
    assert f"this statement is {kind}." in message
    assert message.startswith("querytest tests SELECT statements")
    assert ("pass that SELECT on its own" in message) is hint
    assert isinstance(excinfo.value, QuerytestError)


def test_render_and_run_reject_it_too() -> None:
    sql = "CREATE TABLE out_t AS SELECT id FROM emp"
    mocks = {"emp": [{"id": 1}]}
    with pytest.raises(UnsupportedStatementError):
        render_mocked(sql, mocks, "duckdb")
    with pytest.raises(UnsupportedStatementError):
        run_mocked(sql, mocks, "duckdb")


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT a FROM t",
        "WITH x AS (SELECT a FROM t) SELECT a FROM x",
        "SELECT a FROM t UNION ALL SELECT a FROM t",
        "(SELECT a FROM t)",
        "VALUES (1), (2)",
    ],
)
def test_queries_are_accepted(sql: str) -> None:
    analyze(sql, {"t": [{"a": 1}]}, "duckdb").to_sql()


@pytest.mark.parametrize(
    ("sql", "dialect"),
    [
        ("SELECT * INTO #tmp FROM t", "tsql"),
        ("SELECT * INTO result_table FROM t", "postgres"),
        ("WITH x AS (SELECT * FROM t) SELECT * INTO result_table FROM x", "postgres"),
    ],
)
@pytest.mark.parametrize("entrypoint", [analyze, render_mocked, run_mocked])
def test_select_into_is_rejected_before_execution(sql, dialect, entrypoint):
    with pytest.raises(UnsupportedStatementError, match="pass that SELECT on its own"):
        entrypoint(sql, {"t": [{"a": 1}]}, dialect)
