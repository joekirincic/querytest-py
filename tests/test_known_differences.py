"""Known differences between engines that translation leaves (#27): each is
either fixed, so DuckDB gives the source engine's answer, or reported as a
Translation gap, so `strict_translation` covers it."""

from __future__ import annotations

import datetime as dt
import warnings
from decimal import Decimal
from typing import Any

import pytest

from querytest import UnfaithfulTranslationError, analyze, mock_table, run_mocked


def run(sql: str, mocks: dict[str, Any], source: str, **kw: Any) -> list[dict]:
    """run_mocked with strict translation, so a gap would raise."""
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        return run_mocked(sql, mocks, source, strict_translation=True, **kw)


def gaps(
    sql: str, mocks: dict[str, Any], source: str, target: str = "duckdb", **kw: Any
):
    return analyze(sql, mocks, source, **kw).translation_gaps(target)


# --- DECIMAL without precision ----------------------------------------------


def test_bigquery_numeric_keeps_nine_decimal_places() -> None:
    rows = run(
        "SELECT SUM(x) AS s FROM t",
        {"t": mock_table([{"x": "0.1234"}, {"x": "0.0004"}], types={"x": "NUMERIC"})},
        "bigquery",
    )
    assert rows == [{"s": Decimal("0.1238")}]


def test_bigquery_numeric_in_a_query_cast() -> None:
    rows = run("SELECT CAST('0.1234' AS NUMERIC) * 2 AS v", {}, "bigquery")
    assert rows == [{"v": Decimal("0.2468")}]


def test_the_precision_reaches_a_mock_written_as_text() -> None:
    # Mocks of 20 rows or more are written as text, not as a tree.
    mock = mock_table([{"x": "0.0001"} for _ in range(30)], types={"x": "NUMERIC"})
    rows = run("SELECT SUM(x) AS s FROM t", {"t": mock}, "bigquery")
    assert rows == [{"s": Decimal("0.003")}]
    assert "DECIMAL(38, 9)" in analyze(
        "SELECT x FROM t", {"t": mock}, "bigquery"
    ).to_sql("duckdb")


@pytest.mark.parametrize(
    ("source", "type_", "expected"),
    [
        ("redshift", "DECIMAL", "DECIMAL(18, 0)"),
        ("tsql", "DECIMAL", "DECIMAL(18, 0)"),
        ("mysql", "DECIMAL", "DECIMAL(10, 0)"),
        ("spark", "DECIMAL", "DECIMAL(10, 0)"),
        ("bigquery", "NUMERIC", "DECIMAL(38, 9)"),
    ],
)
def test_a_documented_default_precision_is_written_out(
    source: str, type_: str, expected: str
) -> None:
    plan = analyze(f"SELECT CAST(x AS {type_}) AS v FROM t", {"t": [{"x": 1}]}, source)
    assert expected in plan.to_sql("duckdb")
    assert plan.translation_gaps("duckdb") == frozenset()


def test_postgres_numeric_without_precision_is_a_gap() -> None:
    sql = "SELECT ROUND(AVG(x)::numeric, 2) AS r FROM t"
    found = gaps(sql, {"t": [{"x": 0.12499}]}, "postgres")
    assert any(
        "NUMERIC without a precision is unbounded in postgres" in g for g in found
    )
    with pytest.raises(UnfaithfulTranslationError, match="NUMERIC without a precision"):
        run(sql, {"t": [{"x": 0.12499}]}, "postgres")
    # With a precision there is nothing to report, and Postgres's answer.
    assert run(
        "SELECT ROUND(AVG(x)::numeric(38, 10), 2) AS r FROM t",
        {"t": [{"x": 0.12499}]},
        "postgres",
    ) == [{"r": Decimal("0.12")}]


def test_bigquery_bignumeric_is_a_gap() -> None:
    assert any(
        g.startswith("BIGNUMERIC")
        for g in gaps(
            "SELECT CAST(x AS BIGNUMERIC) AS v FROM t", {"t": [{"x": 1}]}, "bigquery"
        )
    )


# --- Division by zero ---------------------------------------------------------


@pytest.mark.parametrize("source", ["snowflake", "bigquery", "postgres", "redshift"])
def test_division_by_zero_raises_as_in_the_source(source: str) -> None:
    with pytest.raises(Exception, match="division by zero"):
        run("SELECT a / b AS q FROM t", {"t": [{"a": 1, "b": 0}]}, source)


def test_a_null_divisor_still_gives_null_and_others_divide() -> None:
    rows = run(
        "SELECT a / b AS q FROM t ORDER BY a",
        {
            "t": mock_table(
                [{"a": 1.0, "b": 4.0}, {"a": 2.0, "b": None}],
                types={"a": "DOUBLE", "b": "DOUBLE"},
            )
        },
        "snowflake",
    )
    assert rows == [{"q": 0.25}, {"q": None}]


def test_integer_division_by_zero_raises_too() -> None:
    # Postgres integer `/` becomes DuckDB's `//`, which gives NULL for zero.
    with pytest.raises(Exception, match="division by zero"):
        run(
            "SELECT a / b AS q FROM t",
            {"t": mock_table([{"a": 7, "b": 0}], types={"a": "INT", "b": "INT"})},
            "postgres",
        )


def test_a_nonzero_literal_divisor_is_left_alone() -> None:
    sql = analyze(
        "SELECT a / 2 AS h, a / 2.5 AS g FROM t", {"t": [{"a": 1.0}]}, "snowflake"
    ).to_sql("duckdb")
    assert "ERROR" not in sql


def test_safe_division_is_left_alone() -> None:
    assert run("SELECT SAFE_DIVIDE(1, 0) AS q", {}, "bigquery") == [{"q": None}]


# --- Date functions on a DATE ---------------------------------------------------


@pytest.mark.parametrize(
    ("source", "expr", "expected"),
    [
        ("snowflake", "DATEADD(day, 1, d)", dt.date(2024, 3, 10)),
        ("snowflake", "DATE_TRUNC('month', d)", dt.date(2024, 3, 1)),
        ("bigquery", "DATE_ADD(d, INTERVAL 1 DAY)", dt.date(2024, 3, 10)),
        ("bigquery", "DATE_SUB(d, INTERVAL 1 MONTH)", dt.date(2024, 2, 9)),
        ("bigquery", "DATE_TRUNC(d, MONTH)", dt.date(2024, 3, 1)),
    ],
)
def test_a_date_function_on_a_date_returns_a_date(
    source: str, expr: str, expected: dt.date
) -> None:
    rows = run(
        f"SELECT {expr} AS v FROM t",
        {"t": mock_table([{"d": "2024-03-09"}], types={"d": "DATE"})},
        source,
    )
    assert rows == [{"v": expected}]
    assert type(rows[0]["v"]) is dt.date


def test_a_sub_day_unit_still_returns_a_timestamp() -> None:
    rows = run(
        "SELECT DATEADD(hour, 1, d) AS v FROM t",
        {"t": mock_table([{"d": "2024-03-09"}], types={"d": "DATE"})},
        "snowflake",
    )
    assert rows == [{"v": dt.datetime(2024, 3, 9, 1, 0)}]


def test_a_date_function_on_an_operand_of_unknown_type_is_a_gap() -> None:
    found = gaps("SELECT DATEADD(day, 1, d) AS v FROM real_table", {}, "snowflake")
    assert any("on an operand of unknown type" in g for g in found)


# --- Spark Unix timestamp conversion -------------------------------------------


@pytest.mark.parametrize("function", ["unix_timestamp(ts)", "CAST(ts AS LONG)"])
@pytest.mark.parametrize(
    ("stamp", "seconds"),
    [("2024-03-05 00:00:00", 1709596800), ("1969-12-31 23:59:59", -1)],
)
def test_databricks_timestamp_to_unix_seconds(
    function: str, stamp: str, seconds: int
) -> None:
    rows = run_mocked(
        f"SELECT {function} AS s FROM t",
        {"t": mock_table([{"ts": stamp}], types={"ts": "TIMESTAMP"})},
        "databricks",
    )
    assert rows == [{"s": seconds}]
    assert isinstance(rows[0]["s"], int)


def test_databricks_unix_timestamp_string_is_integer() -> None:
    rows = run_mocked(
        "SELECT unix_timestamp('2024-03-05 00:00:00') AS s", {}, "databricks"
    )
    assert rows == [{"s": 1709596800}]
    assert isinstance(rows[0]["s"], int)


def test_databricks_unix_conversions_differ_before_epoch_for_fractional_time() -> None:
    rows = run_mocked(
        "SELECT unix_timestamp(ts) AS u, CAST(ts AS LONG) AS c FROM t",
        {
            "t": mock_table(
                [{"ts": "1969-12-31 23:59:59.500"}], types={"ts": "TIMESTAMP"}
            )
        },
        "databricks",
    )
    assert rows == [{"u": 0, "c": -1}]


def test_databricks_unix_timestamp_with_custom_string_format_and_null() -> None:
    rows = run_mocked(
        "SELECT unix_timestamp(ts, 'yyyy/MM/dd') AS u FROM t",
        {"t": [{"ts": "2024/03/05"}, {"ts": None}]},
        "databricks",
    )
    assert rows == [{"u": 1709596800}, {"u": None}]


def test_databricks_cast_integer_as_long_is_unchanged() -> None:
    assert run_mocked("SELECT CAST(7 AS LONG) AS x", {}, "databricks") == [{"x": 7}]


def test_databricks_unix_timestamp_with_no_argument_returns_integer() -> None:
    rows = run_mocked("SELECT unix_timestamp() AS u", {}, "databricks")
    assert isinstance(rows[0]["u"], int)


def test_databricks_unix_timestamp_null_typed_timestamp() -> None:
    rows = run_mocked(
        "SELECT unix_timestamp(ts) AS u, CAST(ts AS LONG) AS c FROM t",
        {"t": mock_table([{"ts": None}], types={"ts": "TIMESTAMP"})},
        "databricks",
    )
    assert rows == [{"u": None, "c": None}]


# --- BigQuery weeks ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("unit", "expected"),
    [("WEEK", 9), ("WEEK(SUNDAY)", 9), ("WEEK(MONDAY)", 10), ("ISOWEEK", 10)],
)
def test_bigquery_extract_week(unit: str, expected: int) -> None:
    # 2024-03-09 is a Saturday.
    rows = run(f"SELECT EXTRACT({unit} FROM DATE '2024-03-09') AS w", {}, "bigquery")
    assert rows == [{"w": expected}]


def test_bigquery_extract_week_on_another_day_is_a_gap() -> None:
    found = gaps(
        "SELECT EXTRACT(WEEK(TUESDAY) FROM DATE '2024-03-09') AS w", {}, "bigquery"
    )
    assert any(g.startswith("EXTRACT(WEEK(TUESDAY)") for g in found)


@pytest.mark.parametrize(
    ("unit", "expected"),
    [
        ("WEEK", dt.date(2024, 3, 10)),  # Sunday
        ("WEEK(MONDAY)", dt.date(2024, 3, 11)),
        ("WEEK(SATURDAY)", dt.date(2024, 3, 9)),
        ("WEEK(WEDNESDAY)", dt.date(2024, 3, 13)),
    ],
)
def test_bigquery_date_trunc_week(unit: str, expected: dt.date) -> None:
    # 2024-03-13 is a Wednesday.
    rows = run(f"SELECT DATE_TRUNC(DATE '2024-03-13', {unit}) AS w", {}, "bigquery")
    assert rows == [{"w": expected}]


# --- Reported only ------------------------------------------------------------------


def test_an_untranslated_format_element_is_a_gap() -> None:
    found = gaps(
        "SELECT to_char(d, 'Mon YYYY') AS s FROM t",
        {"t": mock_table([{"d": "2024-03-09"}], types={"d": "DATE"})},
        "postgres",
    )
    assert found == frozenset(
        {"date format 'Mon %Y': Mon not translated; duckdb prints it as written"}
    )
    # A format sqlglot translates completely is not.
    assert (
        gaps(
            "SELECT to_char(d, 'YYYY-MM-DD') AS s FROM t",
            {"t": mock_table([{"d": "2024-03-09"}], types={"d": "DATE"})},
            "postgres",
        )
        == frozenset()
    )


def test_bigquery_format_letters_are_literal_text_already() -> None:
    assert gaps(
        "SELECT FORMAT_DATE('Week %U', DATE '2024-03-09') AS s", {}, "bigquery"
    ) == (frozenset())


def test_postgres_round_of_a_double_is_a_gap() -> None:
    found = gaps(
        "SELECT ROUND(f) AS r FROM t",
        {"t": mock_table([{"f": 2.5}], types={"f": "DOUBLE PRECISION"})},
        "postgres",
    )
    assert any(
        g.startswith("ROUND(f): postgres rounds a double precision") for g in found
    )


def test_postgres_round_of_a_numeric_or_integer_is_not() -> None:
    for type_ in ("NUMERIC(10, 2)", "INT"):
        assert (
            gaps(
                "SELECT ROUND(f) AS r FROM t",
                {"t": mock_table([{"f": 2}], types={"f": type_})},
                "postgres",
            )
            == frozenset()
        )


def test_hash_is_a_gap() -> None:
    assert gaps(
        "SELECT HASH(a) AS h FROM t", {"t": [{"a": 1}]}, "snowflake"
    ) == frozenset(
        {"HASH: duckdb's hash function is not snowflake's, so the values differ"}
    )


def test_snowflake_flatten_is_a_gap() -> None:
    found = gaps(
        "SELECT f.value AS v FROM t, LATERAL FLATTEN(input => t.arr) f", {}, "snowflake"
    )
    assert any(g.startswith("FLATTEN is not translated") for g in found)


def test_at_time_zone_to_sqlite_is_a_gap() -> None:
    found = gaps(
        "SELECT ts AT TIME ZONE 'UTC' AS u FROM t",
        {"t": [{"ts": "2024-03-09 10:00:00+00"}]},
        "postgres",
        target="sqlite",
    )
    assert found == frozenset(
        {"AT TIME ZONE has no sqlite equivalent: the SQL does not run"}
    )


# --- Nothing changes without a translation -------------------------------------------


def test_same_dialect_renders_are_untouched() -> None:
    sql = "SELECT a / b AS q, CAST(x AS NUMERIC) AS n FROM t"
    plan = analyze(sql, {"t": [{"a": 1, "b": 2, "x": 1}]}, "postgres")
    assert plan.translation_gaps() == frozenset()
    assert "ERROR" not in plan.to_sql() and "NUMERIC(" not in plan.to_sql()


# --- Decimal division ------------------------------------------------------------

NUMERIC_GAP = "stays NUMERIC, while duckdb divides a DECIMAL as a DOUBLE"
NUM_ROWS = {
    "t": mock_table(
        [{"amount": "10.00", "n": 3, "f": 1.5}],
        types={"amount": "NUMERIC(12, 2)", "n": "INT", "f": "DOUBLE PRECISION"},
    )
}


@pytest.mark.parametrize("source", ["postgres", "redshift"])
@pytest.mark.parametrize(
    "expr", ["amount / 3", "amount / n", "n / amount", "amount / amount"]
)
def test_a_numeric_division_is_a_gap(source: str, expr: str) -> None:
    found = gaps(f"SELECT {expr} AS q FROM t", NUM_ROWS, source)
    assert [g for g in found if NUMERIC_GAP in g] == [
        f"division {expr}: a NUMERIC divided in {source} stays NUMERIC, while "
        "duckdb divides a DECIMAL as a DOUBLE, so the digits after the 15th or "
        "16th differ"
    ]


@pytest.mark.parametrize(
    ("sql", "source"),
    [
        ("SELECT n / 2 AS q FROM t", "postgres"),
        ("SELECT f / 2 AS q FROM t", "postgres"),
        ("SELECT amount * 3 AS q FROM t", "postgres"),
        ("SELECT amount / 3 AS q FROM t", "snowflake"),
    ],
)
def test_other_divisions_are_not(sql: str, source: str) -> None:
    found = gaps(sql, NUM_ROWS, source)
    assert not [g for g in found if NUMERIC_GAP in g]


def test_an_operand_of_unknown_type_is_not_reported() -> None:
    assert not [
        g
        for g in gaps("SELECT x / y AS q FROM real_t", {}, "postgres")
        if NUMERIC_GAP in g
    ]


def test_the_issue_case_runs_as_a_double_and_is_strict() -> None:
    sql = "SELECT amount / 3 AS q FROM t"
    with pytest.warns(Warning, match="stays NUMERIC"):
        rows = run_mocked(sql, NUM_ROWS, "postgres")
    assert rows == [{"q": 10 / 3}]
    with pytest.raises(UnfaithfulTranslationError, match="stays NUMERIC"):
        run(sql, NUM_ROWS, "postgres")
