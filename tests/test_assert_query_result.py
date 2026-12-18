"""assert_query_result: the Python counterpart of R's expect_query_result (#47)."""

from __future__ import annotations

import datetime
import re
from decimal import Decimal
from typing import Any

import pytest

import querytest
import querytest.assertions as assertions
from querytest import InvalidArgumentError, UnmockedTableError, assert_query_result

UTC = datetime.UTC
TOKYO = datetime.timezone(datetime.timedelta(hours=9))


def _failure(*args: Any, **kwargs: Any) -> str:
    with pytest.raises(AssertionError) as info:
        assert_query_result(*args, **kwargs)
    return str(info.value)


ORDERS = {
    "orders": [
        {"status": "paid", "amount": 10},
        {"status": "paid", "amount": 15},
        {"status": "refunded", "amount": 7},
    ]
}
TOTALS_SQL = (
    "SELECT status, SUM(amount) AS total FROM orders GROUP BY status ORDER BY status"
)


def test_passes_and_returns_the_rows() -> None:
    rows = assert_query_result(
        TOTALS_SQL,
        ORDERS,
        [{"status": "paid", "total": 25}, {"status": "refunded", "total": 7}],
        "postgres",
    )
    assert rows == [{"status": "paid", "total": 25}, {"status": "refunded", "total": 7}]


# --- How values compare -----------------------------------------------------


@pytest.mark.parametrize(
    "sql, expected",
    [
        ("SELECT COUNT(*) AS x FROM t", 1.0),  # an integer against a float
        ("SELECT CAST(22.5 AS DECIMAL(5, 2)) AS x FROM t", 22.5),
        ("SELECT CAST(22.5 AS DECIMAL(5, 2)) AS x FROM t", Decimal("22.50")),
        ("SELECT 0.1 * 3 AS x FROM t", 0.3),  # within float tolerance
        ("SELECT CAST('nan' AS DOUBLE) AS x FROM t", float("nan")),
        ("SELECT NULL AS x FROM t", None),
    ],
    ids=["int-float", "decimal-float", "decimal-decimal", "tolerance", "nan", "null"],
)
def test_values_that_compare_equal(sql: str, expected: Any) -> None:
    assert_query_result(sql, {"t": [{"a": 1}]}, [{"x": expected}], "duckdb")


def test_pytest_approx_uses_its_own_tolerance() -> None:
    sql = "SELECT 1 / 3 AS x"
    assert_query_result(sql, {}, [{"x": pytest.approx(1 / 3)}], "databricks")
    assert_query_result(sql, {}, [{"x": pytest.approx(0.33, abs=0.01)}], "databricks")
    message = _failure(sql, {}, [{"x": pytest.approx(0.33, abs=0.001)}], "databricks")
    assert "Row 1, 'x': actual" in message


@pytest.mark.parametrize(
    "sql, target",
    [
        ("SELECT CAST(0.3 AS DECIMAL(4, 1)) AS x", 0.3),
        ("SELECT CAST(0.3 AS DOUBLE) AS x", Decimal("0.3")),
    ],
)
def test_approx_across_float_and_decimal(sql: str, target: Any) -> None:
    assert_query_result(sql, {}, [{"x": pytest.approx(target)}], "duckdb")
    _failure(sql, {}, [{"x": pytest.approx(target * 2)}], "duckdb")


def test_decimal_does_not_round_into_an_exact_approx_match() -> None:
    sql = "SELECT CAST(9007199254740993 AS DECIMAL(19,0)) AS x"
    _failure(sql, {}, [{"x": pytest.approx(9007199254740992.0, abs=0)}], "duckdb")


def test_decimal_just_outside_approx_tolerance_does_not_round_to_the_boundary() -> None:
    expected = [{"x": pytest.approx(0.0, abs=1)}]
    assert_query_result("SELECT CAST(1 AS DECIMAL(30,29)) AS x", {}, expected, "duckdb")
    sql = "SELECT CAST(1.00000000000000000000000000001 AS DECIMAL(30,29)) AS x"
    _failure(sql, {}, expected, "duckdb")


def test_nan_against_a_decimal_approx_reports_a_difference() -> None:
    expected = [{"x": pytest.approx(Decimal("1"))}]
    message = _failure("SELECT CAST('NaN' AS DOUBLE) AS x", {}, expected, "duckdb")
    assert "Row 1" in message


@pytest.mark.parametrize("value", ["NULL", "TRUE"])
def test_pytest_approx_does_not_turn_null_or_bool_into_a_number(value: str) -> None:
    expected = [{"x": pytest.approx(1, abs=1)}]
    assert "Row 1" in _failure(f"SELECT {value} AS x", {}, expected, "duckdb")


def test_unordered_approx_matches_whole_rows_once() -> None:
    sql = "SELECT k, x FROM t ORDER BY k, x"
    rows = [{"k": "a", "x": 1}, {"k": "a", "x": 2}, {"k": "b", "x": 1}]
    wide = pytest.approx(0, abs=2)
    narrow = {"k": "a", "x": pytest.approx(1, abs=0)}
    # Only the wide match can take the second row.
    expected = [{"k": "a", "x": wide}, narrow, {"k": "b", "x": 1}]
    assert "ignore_row_order=True" in _failure(sql, {"t": rows}, expected, "duckdb")
    assert (
        assert_query_result(sql, {"t": rows}, expected, "duckdb", ignore_row_order=True)
        == rows
    )
    # Two 1s exist, but only one belongs to "a".
    duplicate = [narrow, narrow, {"k": "b", "x": wide}]
    _failure(sql, {"t": rows}, duplicate, "duckdb", ignore_row_order=True)


def test_repeated_tolerances_do_not_rescan_every_narrow_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The wide matches take all the ones. Each narrow match needs to move
    # just one wide match to a two, however many ones were already reclaimed.
    k = 32
    expected = [{"x": pytest.approx(0, abs=2)} for _ in range(k)]
    expected += [{"x": pytest.approx(1, abs=0)} for _ in range(k)]
    comparisons = 0
    same = assertions._same

    def counted(a: object, b: object) -> bool:
        nonlocal comparisons
        comparisons += 1
        return same(a, b)

    monkeypatch.setattr(assertions, "_same", counted)
    sql = f"SELECT CASE WHEN i < {k} THEN 1 ELSE 2 END AS x FROM range({2 * k}) AS r(i)"
    assert_query_result(sql, {}, expected, "duckdb", ignore_row_order=True)
    assert comparisons <= 2 * len(expected) ** 2


@pytest.mark.parametrize(
    "sql, expected",
    [
        ("SELECT TRUE AS x FROM t", 1),  # a bool is not a number
        ("SELECT DATE '2024-03-01' AS x FROM t", "2024-03-01"),
        ("SELECT DATE '2024-03-01' AS x FROM t", datetime.datetime(2024, 3, 1)),
        ("SELECT 1.5 AS x FROM t", 1.5000001),  # outside float tolerance
        ("SELECT NULL AS x FROM t", 0),
        ("SELECT 'a' AS x FROM t", None),
    ],
    ids=["bool-int", "date-str", "date-datetime", "tolerance", "null-zero", "str-null"],
)
def test_values_that_differ(sql: str, expected: Any) -> None:
    message = _failure(sql, {"t": [{"a": 1}]}, [{"x": expected}], "duckdb")
    assert "Row 1, 'x': actual" in message


def test_aware_datetimes_compare_as_instants() -> None:
    sql = "SELECT CAST(ts AS TIMESTAMPTZ) AS x FROM t"
    mocks = {"t": [{"ts": "2024-03-01 23:30:00+00"}]}
    tokyo = datetime.datetime(2024, 3, 2, 8, 30, tzinfo=TOKYO)
    assert_query_result(sql, mocks, [{"x": tokyo}], "duckdb")
    naive = datetime.datetime(2024, 3, 1, 23, 30)
    assert "Row 1" in _failure(sql, mocks, [{"x": naive}], "duckdb")


# --- Columns and rows ---------------------------------------------------------


def test_column_order_counts_unless_ignored() -> None:
    expected = [{"total": 25, "status": "paid"}, {"total": 7, "status": "refunded"}]
    message = _failure(TOTALS_SQL, ORDERS, expected, "postgres")
    assert "Columns: actual has ['status', 'total'], expected has" in message
    assert "They are the same columns in a different order." in message
    assert "pass `ignore_col_order=True`" in message
    assert "different order. If the query" not in message  # rows are in order
    assert_query_result(TOTALS_SQL, ORDERS, expected, "postgres", ignore_col_order=True)


def test_column_names_count_even_when_order_is_ignored() -> None:
    expected = [{"status": "paid", "sum": 25}, {"status": "refunded", "sum": 7}]
    message = _failure(TOTALS_SQL, ORDERS, expected, "postgres", ignore_col_order=True)
    assert "Columns:" in message


def test_row_order_counts_and_the_failure_says_so() -> None:
    expected = [{"status": "refunded", "total": 7}, {"status": "paid", "total": 25}]
    message = _failure(TOTALS_SQL, ORDERS, expected, "postgres")
    assert "They are the same rows in a different order." in message
    assert "`ignore_row_order=True`" in message
    assert_query_result(TOTALS_SQL, ORDERS, expected, "postgres", ignore_row_order=True)


def test_a_missing_row_and_an_extra_row() -> None:
    missing = _failure(
        TOTALS_SQL, ORDERS, [{"status": "paid", "total": 25}], "postgres"
    )
    assert "actual has 2 rows, expected has 1." in missing
    assert "Row 2 is only in actual: {'status': 'refunded', 'total': 7}" in missing
    assert "different order" not in missing


def test_no_rows_against_some() -> None:
    message = _failure(
        "SELECT a FROM t WHERE a > 5", {"t": [{"a": 1}]}, [{"a": 9}], "duckdb"
    )
    assert "actual has 0 rows, expected has 1." in message
    assert "Row 1 is only in expected: {'a': 9}" in message


def test_many_differences_are_cut_short() -> None:
    mocks = {"t": [{"a": i} for i in range(15)]}
    expected = [{"a": i + 100} for i in range(15)]
    message = _failure("SELECT a FROM t ORDER BY a", mocks, expected, "duckdb")
    assert message.count("Row ") == 10
    assert "... and 5 more rows that differ." in message


# --- The SQL that ran -------------------------------------------------------


def test_the_failure_shows_the_sql_that_ran() -> None:
    message = _failure(TOTALS_SQL, ORDERS, [{"status": "x", "total": 1}], "postgres")
    sql = message.split("The rewritten SQL that ran:\n", 1)[1]
    assert sql.startswith("WITH __qt_mock__orders AS (")
    assert "GROUP BY" in sql
    assert "more lines" not in sql


def test_long_sql_is_cut_and_says_where_to_see_it() -> None:
    mocks = {"t": [{"a": i} for i in range(40)]}
    message = _failure("SELECT a FROM t", mocks, [], "postgres")
    sql = message.split("The rewritten SQL that ran:\n", 1)[1].splitlines()
    assert len(sql) == 31
    assert re.fullmatch(
        r'\.\.\. \d+ more lines: see `analyze\(\.\.\.\)\.to_sql\("duckdb", '
        r"pretty=True\)`\.",
        sql[-1],
    )


def test_untranslated_sql_points_at_render_mocked() -> None:
    mocks = {"t": [{"a": i} for i in range(40)]}
    message = _failure("SELECT a FROM t", mocks, [], "duckdb")
    assert message.endswith("see `render_mocked(..., pretty=True)`.")


# --- Arguments ----------------------------------------------------------------


def test_strict_by_default() -> None:
    with pytest.raises(UnmockedTableError):
        assert_query_result(
            "SELECT a FROM t", {"t": [{"a": 1}], "typo": []}, [], "duckdb"
        )


def test_passes_arguments_through_to_run_mocked() -> None:
    assert_query_result(
        "WITH big AS (SELECT a FROM t WHERE a > %(n)s) SELECT * FROM big",
        {"t": [{"a": 1}, {"a": 5}]},
        [{"a": 5}],
        "postgres",
        params={"n": 2},
        select_cte="big",
    )


@pytest.mark.parametrize(
    "expected, hint",
    [
        ("postgres", "pass it as `source_dialect='postgres'`"),
        ({"a": 1}, "wrap it in a list"),
        ([1, 2], ""),
    ],
    ids=["swapped-dialect", "one-row", "not-rows"],
)
def test_expected_must_be_rows(expected: Any, hint: str) -> None:
    with pytest.raises(
        TypeError, match="`expected` must be a sequence of rows"
    ) as info:
        assert_query_result("SELECT a FROM t", {"t": [{"a": 1}]}, expected, "duckdb")
    assert hint in str(info.value)


def test_ignoring_row_order_numbers_rows_as_sorted() -> None:
    message = _failure(
        "SELECT a FROM t",
        {"t": [{"a": 2}, {"a": 1}]},
        [{"a": 1}, {"a": 3}],
        "duckdb",
        ignore_row_order=True,
    )
    assert "Rows are compared sorted, and numbered in that order.\n" in message
    assert "Row 2, 'a': actual 2, expected 3" in message


def test_both_orders_differ_and_both_hints_show() -> None:
    expected = [{"total": 7, "status": "refunded"}, {"total": 25, "status": "paid"}]
    message = _failure(TOTALS_SQL, ORDERS, expected, "postgres")
    assert "They are the same columns in a different order." in message
    assert "They are the same rows in a different order." in message
    assert_query_result(
        TOTALS_SQL,
        ORDERS,
        expected,
        "postgres",
        ignore_row_order=True,
        ignore_col_order=True,
    )


def test_no_order_hint_when_values_differ_too() -> None:
    expected = [{"total": 7, "status": "refunded"}, {"total": 26, "status": "paid"}]
    message = _failure(TOTALS_SQL, ORDERS, expected, "postgres")
    assert "same columns" not in message and "same rows" not in message


def test_rows_come_back_in_the_query_column_order() -> None:
    expected = [{"total": 25, "status": "paid"}, {"total": 7, "status": "refunded"}]
    rows = assert_query_result(
        TOTALS_SQL, ORDERS, expected, "postgres", ignore_col_order=True
    )
    assert [list(row) for row in rows] == [["status", "total"]] * 2


# --- Project-wide defaults (querytest.options) -------------------------------


def test_source_dialect_and_strict_come_from_the_options() -> None:
    with querytest.options(source_dialect="postgres", strict=False):
        # 7 / 2 is 3 in Postgres: the dialect came from the option.
        assert_query_result(
            "SELECT a / b AS q FROM t",
            {"t": [{"a": 7, "b": 2}], "unused": [{"x": 1}]},
            [{"q": 3}],
        )


def test_an_argument_overrides_the_option() -> None:
    with querytest.options(source_dialect="duckdb", strict=False):
        assert_query_result(
            "SELECT a / b AS q FROM t",
            {"t": [{"a": 7, "b": 2}]},
            [{"q": 3}],
            "postgres",
        )
        with pytest.raises(UnmockedTableError):
            assert_query_result(
                "SELECT a FROM t",
                {"t": [{"a": 1}], "unused": [{"x": 1}]},
                [{"a": 1}],
                strict=True,
            )


def test_with_no_dialect_anywhere_it_is_required() -> None:
    with pytest.raises(InvalidArgumentError, match="`source_dialect` is required"):
        assert_query_result("SELECT a FROM t", {"t": [{"a": 1}]}, [{"a": 1}])


def test_the_failure_renders_the_sql_in_the_option_dialect() -> None:
    mocks = {"t": [{"a": i} for i in range(40)]}
    with querytest.options(source_dialect="postgres"):
        message = _failure("SELECT a FROM t", mocks, [])
    assert message.endswith('see `analyze(...).to_sql("duckdb", pretty=True)`.')
