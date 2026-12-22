"""pandas and polars DataFrames as mocks and as `expected` (#110).

querytest recognises a DataFrame without importing pandas or polars, turns it
into row dicts, and treats a pandas missing value as NULL.
"""

from __future__ import annotations

import datetime as dt
import math
import os
import subprocess
import sys
import tomllib
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import polars as pl
import pytest

from querytest import (
    InvalidArgumentError,
    InvalidMocksError,
    MissingSchemaError,
    MockShapeError,
    QuerytestError,
    Rows,
    analyze,
    assert_query_result,
    mock_table,
    render_mocked,
    run_mocked,
)
from querytest._frames import frame_library, pandas_value

UTC = dt.timezone.utc


def _bad(value: Any) -> Any:
    """Pass `value` where the signature wants another type, on purpose."""
    return value


# --- Mocks -------------------------------------------------------------------


def test_a_pandas_data_frame_is_a_mock() -> None:
    events = pd.DataFrame({"user_id": [1, 1, 2], "kind": ["a", "b", "a"]})
    rows = run_mocked(
        "SELECT user_id, COUNT(*) AS n FROM events GROUP BY 1 ORDER BY 1",
        {"events": events},
        "postgres",
    )
    assert rows == [{"user_id": 1, "n": 2}, {"user_id": 2, "n": 1}]


def test_a_polars_data_frame_is_a_mock() -> None:
    events = pl.DataFrame({"user_id": [1, 1, 2], "kind": ["a", "b", "a"]})
    rows = run_mocked(
        "SELECT user_id, COUNT(*) AS n FROM events GROUP BY 1 ORDER BY 1",
        {"events": events},
        "postgres",
    )
    assert rows == [{"user_id": 1, "n": 2}, {"user_id": 2, "n": 1}]


def test_frames_and_lists_mix_in_one_call() -> None:
    rows = run_mocked(
        "SELECT a.id, b.name FROM a JOIN b ON a.id = b.id",
        {"a": pl.DataFrame({"id": [1]}), "b": [{"id": 1, "name": "x"}]},
        "duckdb",
    )
    assert rows == [{"id": 1, "name": "x"}]


def test_render_mocked_and_analyze_take_frames() -> None:
    frame = pd.DataFrame({"id": [1, 2]})
    plan = analyze("SELECT id FROM t", {"t": frame}, "duckdb")
    assert plan.mocked == frozenset({"t"})
    assert render_mocked("SELECT id FROM t", {"t": frame}, "duckdb") == plan.to_sql()


def test_a_subclass_of_a_pandas_data_frame_is_one() -> None:
    class Events(pd.DataFrame):
        pass

    rows = run_mocked("SELECT id FROM t", {"t": Events({"id": [7]})}, "duckdb")
    assert rows == [{"id": 7}]


@pytest.mark.parametrize(
    "column",
    [
        pytest.param([1.5, np.nan], id="NaN in a float column"),
        pytest.param(pd.array([1, None], dtype="Int64"), id="pd.NA in Int64"),
        pytest.param(pd.to_datetime(["2024-01-01", None]), id="NaT"),
        pytest.param(pd.to_datetime(["2024-01-01T00:00Z", None]), id="aware NaT"),
        pytest.param(["a", None], id="missing string"),
        pytest.param(pd.Series(["a", pd.NA], dtype="string"), id="pd.NA string"),
        pytest.param(pd.array([True, None], dtype="boolean"), id="pd.NA boolean"),
    ],
)
def test_a_pandas_missing_value_is_null(column: Any) -> None:
    frame = pd.DataFrame({"x": column})
    rows = run_mocked(
        "SELECT COUNT(x) AS n, COUNT(*) FILTER (WHERE x IS NULL) AS nulls FROM t",
        {"t": frame},
        "duckdb",
    )
    assert rows == [{"n": 1, "nulls": 1}]


def test_a_pandas_column_of_only_missing_values_needs_a_type() -> None:
    # As for None in a list of dicts: a NULL has no type to infer.
    frame = pd.DataFrame({"x": [np.nan, np.nan]})
    with pytest.raises(MissingSchemaError):
        run_mocked("SELECT x FROM t", {"t": frame}, "duckdb")
    rows = run_mocked(
        "SELECT COUNT(x) AS n FROM t",
        {"t": mock_table(frame, types={"x": "DOUBLE"})},
        "duckdb",
    )
    assert rows == [{"n": 0}]


def test_numpy_integers_are_integers() -> None:
    # An object column keeps numpy scalars as they were put in.
    frame = pd.DataFrame(
        {"a": pd.Series([np.int64(3), np.int32(4)], dtype=object)},
    )
    rows = run_mocked("SELECT a + 1 AS b FROM t ORDER BY b", {"t": frame}, "duckdb")
    assert rows == [{"b": 4}, {"b": 5}]
    assert all(type(row["b"]) is int for row in rows)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (np.int64(3), 3),
        (np.int8(-1), -1),
        (np.float32(1.5), 1.5),
        (np.float64("nan"), None),
        (np.bool_(True), True),
        (np.str_("a"), "a"),
        (
            np.datetime64("2024-01-02T03:04:05.123456789", "ns"),
            dt.datetime(2024, 1, 2, 3, 4, 5, 123456),
        ),
        (np.datetime64("NaT", "ns"), None),
        (np.timedelta64(90, "s"), dt.timedelta(seconds=90)),
        (pd.NaT, None),
        (pd.NA, None),
        (float("nan"), None),
        (pd.Timestamp("2024-01-02 03:04:05"), dt.datetime(2024, 1, 2, 3, 4, 5)),
        (pd.Timedelta("1h"), dt.timedelta(hours=1)),
        (Decimal("1.20"), Decimal("1.20")),
        ("x", "x"),
        (None, None),
    ],
    ids=repr,
)
def test_a_pandas_value_becomes_a_python_value(value: Any, expected: Any) -> None:
    got = pandas_value(value)
    assert got == expected
    assert type(got) is type(expected)


def test_aware_pandas_timestamps_keep_their_instant() -> None:
    frame = pd.DataFrame(
        {
            "utc": pd.to_datetime(["2024-03-09T10:30:00Z"]),
            "ny": pd.to_datetime(["2024-03-09T10:30:00"]).tz_localize(
                "America/New_York"
            ),
        }
    )
    rows = run_mocked(
        "SELECT utc, ny, typeof(utc) AS t, ny - utc AS gap FROM t",
        {"t": frame},
        "duckdb",
    )
    assert rows[0]["utc"] == dt.datetime(2024, 3, 9, 10, 30, tzinfo=UTC)
    assert rows[0]["ny"] == dt.datetime(2024, 3, 9, 15, 30, tzinfo=UTC)
    assert rows[0]["t"] == "TIMESTAMP WITH TIME ZONE"
    assert rows[0]["gap"] == dt.timedelta(hours=5)


def test_naive_pandas_timestamps_are_timestamps() -> None:
    frame = pd.DataFrame({"ts": pd.to_datetime(["2024-03-09 10:30:00"])})
    rows = run_mocked("SELECT ts, typeof(ts) AS t FROM t", {"t": frame}, "duckdb")
    assert rows == [{"ts": dt.datetime(2024, 3, 9, 10, 30), "t": "TIMESTAMP"}]


def test_a_polars_nan_stays_nan_and_its_null_is_null() -> None:
    frame = pl.DataFrame({"f": [float("nan"), None]})
    rows = run_mocked("SELECT f, f IS NULL AS is_null FROM t", {"t": frame}, "duckdb")
    assert math.isnan(rows[0]["f"]) and rows[0]["is_null"] is False
    assert rows[1] == {"f": None, "is_null": True}


def test_polars_values_arrive_as_python_values() -> None:
    frame = pl.DataFrame(
        {
            "ts": [dt.datetime(2024, 1, 1, tzinfo=UTC)],
            "d": [dt.date(2024, 1, 1)],
            "amount": [Decimal("19.99")],
        }
    )
    rows = run_mocked("SELECT ts, d, amount FROM t", {"t": frame}, "duckdb")
    assert rows == [
        {
            "ts": dt.datetime(2024, 1, 1, tzinfo=UTC),
            "d": dt.date(2024, 1, 1),
            "amount": Decimal("19.99"),
        }
    ]


def test_an_empty_frame_is_a_mock_with_no_rows() -> None:
    # Its column types are not read from the frame: `types` gives them, as
    # for an empty list.
    frame = pd.DataFrame({"id": pd.Series([], dtype="int64")})
    with pytest.raises(MissingSchemaError):
        run_mocked("SELECT id FROM t", {"t": frame}, "duckdb")
    rows = run_mocked(
        "SELECT id FROM t", {"t": mock_table(frame, types={"id": "INT"})}, "duckdb"
    )
    assert rows == []


def test_repeated_pandas_column_names_are_refused() -> None:
    frame = pd.DataFrame([[1, 2]], columns=["a", "a"])
    with pytest.raises(MockShapeError, match="column names repeat: 'a'"):
        run_mocked("SELECT a FROM t", {"t": frame}, "duckdb")


def test_a_non_string_pandas_column_name_is_refused() -> None:
    with pytest.raises(MockShapeError, match="column name 0"):
        run_mocked("SELECT 1 FROM t", {"t": pd.DataFrame([[1]])}, "duckdb")


def test_a_pandas_series_is_not_a_mock() -> None:
    with pytest.raises(InvalidMocksError, match="not a Series"):
        run_mocked("SELECT a FROM t", _bad({"t": pd.Series([1])}), "duckdb")


def test_a_dict_of_columns_gets_a_hint_that_fits() -> None:
    # Wrapping it in a list, as a single row's hint says, would not help.
    with pytest.raises(InvalidMocksError) as info:
        run_mocked(
            "SELECT user_id FROM t", _bad({"t": {"user_id": [1, 1, 2]}}), "duckdb"
        )
    message = str(info.value)
    assert "a list of values per column" in message
    assert "[{'user_id': 1}, ...]" in message
    assert "Wrap it in a list" not in message


def test_frame_libraries_are_recognised_by_module() -> None:
    assert frame_library(pd.DataFrame()) == "pandas"
    assert frame_library(pl.DataFrame()) == "polars"
    assert frame_library(pl.DataFrame().lazy()) is None
    assert frame_library([{"a": 1}]) is None


# --- expected ----------------------------------------------------------------


def test_a_pandas_frame_is_expected_rows() -> None:
    rows = assert_query_result(
        "SELECT id, name FROM t ORDER BY id",
        {"t": [{"id": 2, "name": "b"}, {"id": 1, "name": "a"}]},
        pd.DataFrame({"id": [1, 2], "name": ["a", "b"]}),
        "duckdb",
    )
    assert rows == [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}]


def test_a_polars_frame_is_expected_rows() -> None:
    assert_query_result(
        "SELECT id, name FROM t ORDER BY id",
        {"t": [{"id": 2, "name": "b"}, {"id": 1, "name": "a"}]},
        pl.DataFrame({"id": [1, 2], "name": ["a", "b"]}),
        "duckdb",
    )


def test_nan_in_a_pandas_expected_matches_null() -> None:
    assert_query_result(
        "SELECT user_id, SUM(gmv) AS gmv FROM t GROUP BY 1 ORDER BY 1",
        {
            "t": mock_table(
                [{"user_id": 1, "gmv": None}, {"user_id": 2, "gmv": 5.0}],
                types={"gmv": "DOUBLE"},
            )
        },
        pd.DataFrame({"user_id": [1, 2], "gmv": [np.nan, 5.0]}),
        "duckdb",
    )


def test_pandas_timestamps_in_expected_match_datetimes() -> None:
    assert_query_result(
        "SELECT ts, ts2 FROM t",
        {
            "t": [
                {
                    "ts": dt.datetime(2024, 1, 1, 12),
                    "ts2": dt.datetime(2024, 1, 1, tzinfo=UTC),
                }
            ]
        },
        pd.DataFrame(
            {
                "ts": pd.to_datetime(["2024-01-01 12:00"]),
                "ts2": pd.to_datetime(["2024-01-01T00:00Z"]),
            }
        ),
        "duckdb",
    )


def test_a_decimal_id_against_an_integer_column_with_a_missing_value() -> None:
    # A DECIMAL result is exact too: no tolerance against a whole float.
    expected = pd.DataFrame({"id": [3000000000, None]})
    with pytest.raises(
        AssertionError,
        match=r"Row 1, 'id': actual Decimal\('3000000040'\), expected 3000000000.0",
    ):
        assert_query_result(
            "SELECT CAST(3000000040 AS DECIMAL(18, 0)) AS id UNION ALL SELECT NULL",
            {},
            expected,
            "duckdb",
        )


def test_an_integer_column_with_a_missing_value_compares_exactly() -> None:
    # pandas makes such a column float64; the float must not match a nearby
    # integer within the float tolerance (#110).
    expected = pd.DataFrame({"user_id": [3_000_000_000, None], "amount": [5, 7]})
    assert expected["user_id"].dtype == "float64"
    mocks = {
        "orders": [
            {"user_id": 3_000_000_040, "amount": 5},
            {"user_id": None, "amount": 7},
        ]
    }
    with pytest.raises(
        AssertionError,
        match=r"Row 1, 'user_id': actual 3000000040, expected 3000000000.0",
    ):
        assert_query_result(
            "SELECT user_id, amount FROM orders", mocks, expected, "duckdb"
        )
    mocks["orders"][0]["user_id"] = 3_000_000_000
    assert_query_result("SELECT user_id, amount FROM orders", mocks, expected, "duckdb")


@pytest.mark.parametrize(
    "expected",
    [
        pd.DataFrame(columns=["wrong"]),
        pl.DataFrame(schema={"wrong": pl.Int64}),
        Rows([], ["wrong"]),
        pd.DataFrame(),
    ],
    ids=["pandas", "polars", "Rows", "pandas-no-columns"],
)
def test_an_empty_expected_frame_still_has_columns(expected: Any) -> None:
    # Its column names are compared with the result's, as when it has rows.
    sql = "SELECT a, b FROM t WHERE a > 5"
    mocks = {"t": [{"a": 1, "b": 2}]}
    with pytest.raises(AssertionError, match=r"Columns: actual has \['a', 'b'\]"):
        assert_query_result(sql, mocks, expected, "duckdb")


@pytest.mark.parametrize(
    "expected",
    [
        pd.DataFrame(columns=["a", "b"]),
        pl.DataFrame(schema={"a": pl.Int64, "b": pl.Int64}),
        Rows([], ["a", "b"]),
        [],
    ],
    ids=["pandas", "polars", "Rows", "list"],
)
def test_an_empty_expected_with_the_right_columns_passes(expected: Any) -> None:
    rows = assert_query_result(
        "SELECT a, b FROM t WHERE a > 5", {"t": [{"a": 1, "b": 2}]}, expected, "duckdb"
    )
    assert rows == [] and rows.columns == ("a", "b")


@pytest.mark.parametrize("expected", [pd.DataFrame(), Rows([])], ids=["pandas", "Rows"])
def test_an_expected_with_no_columns_points_at_an_empty_list(expected: Any) -> None:
    sql = "SELECT a FROM t WHERE a > 5"
    with pytest.raises(AssertionError) as info:
        assert_query_result(sql, {"t": [{"a": 1}]}, expected, "duckdb")
    assert "expected has []. An `expected` DataFrame or `Rows`" in str(info.value)
    assert "pass `expected=[]`" in str(info.value)
    assert_query_result(sql, {"t": [{"a": 1}]}, [], "duckdb")


def test_a_wrong_column_does_not_point_at_an_empty_list() -> None:
    with pytest.raises(AssertionError) as info:
        assert_query_result(
            "SELECT a FROM t WHERE a > 5",
            {"t": [{"a": 1}]},
            pd.DataFrame(columns=["b"]),
            "duckdb",
        )
    assert "expected=[]" not in str(info.value)


def test_an_empty_expected_frame_takes_ignore_col_order() -> None:
    assert_query_result(
        "SELECT a, b FROM t WHERE a > 5",
        {"t": [{"a": 1, "b": 2}]},
        pd.DataFrame(columns=["b", "a"]),
        "duckdb",
        ignore_col_order=True,
    )


@pytest.mark.parametrize(
    "expected",
    [pd.DataFrame(columns=[0, "a"]), pd.DataFrame({0: [1], "a": [1]})],
    ids=["empty", "a-row"],
)
def test_a_non_string_column_name_in_expected_fails_as_a_difference(
    expected: pd.DataFrame,
) -> None:
    # Comparing names in any order must not sort a str against an int.
    for sql in ("SELECT 1 AS a WHERE false", "SELECT 1 AS a, 1 AS b"):
        with pytest.raises(AssertionError, match="Columns: actual has"):
            assert_query_result(sql, {}, expected, "duckdb", ignore_col_order=True)


def test_an_empty_expected_frame_against_rows_names_the_columns() -> None:
    with pytest.raises(AssertionError, match=r"expected has \['x'\]"):
        assert_query_result(
            "SELECT a FROM t", {"t": [{"a": 1}]}, pd.DataFrame(columns=["x"]), "duckdb"
        )


def test_a_frame_that_differs_still_fails() -> None:
    with pytest.raises(AssertionError, match=r"Row 2, 'gmv': actual 5.0, expected"):
        assert_query_result(
            "SELECT gmv FROM t",
            {"t": pd.DataFrame({"gmv": [np.nan, 5.0]})},
            pd.DataFrame({"gmv": [np.nan, 6.0]}),
            "duckdb",
        )


def test_a_failure_with_frame_mocks_shows_the_sql_that_ran() -> None:
    with pytest.raises(AssertionError, match="The rewritten SQL that ran"):
        assert_query_result(
            "SELECT a FROM t",
            {"t": pd.DataFrame({"a": [1]})},
            [{"a": 2}],
            "duckdb",
        )


@pytest.mark.parametrize(
    "expected",
    [pd.Series([1]), 3, None, {1, 2}],
    ids=["Series", "int", "None", "set"],
)
def test_expected_of_another_type_is_a_querytest_error(expected: Any) -> None:
    with pytest.raises(InvalidArgumentError, match="or a pandas or polars") as info:
        assert_query_result("SELECT 1 AS a", {}, expected, "duckdb")
    assert isinstance(info.value, QuerytestError)
    assert isinstance(info.value, TypeError)  # what it raised before
    assert info.value.argument == "expected"


def test_expected_as_a_dict_of_columns_gets_a_hint_that_fits() -> None:
    with pytest.raises(InvalidArgumentError, match="a list of values per column"):
        assert_query_result("SELECT 1 AS a", {}, _bad({"a": [1]}), "duckdb")


def test_repeated_column_names_in_expected_are_refused() -> None:
    frame = pd.DataFrame([[1, 2]], columns=["a", "a"])
    with pytest.raises(InvalidArgumentError, match="column names repeat"):
        assert_query_result("SELECT 1 AS a", {}, frame, "duckdb")


# --- No dependency -----------------------------------------------------------


def test_importing_querytest_imports_no_frame_library() -> None:
    code = (
        "import sys, querytest\n"
        "loaded = [m for m in ('pandas', 'polars', 'numpy') if m in sys.modules]\n"
        "print(','.join(loaded))\n"
    )
    src = Path(__file__).parent.parent / "src"
    done = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "PYTHONPATH": str(src)},
    )
    assert done.stdout.strip() == ""


def test_no_frame_library_is_a_runtime_dependency() -> None:
    pyproject = tomllib.loads(
        (Path(__file__).parent.parent / "pyproject.toml").read_text()
    )
    project = pyproject["project"]
    declared = list(project["dependencies"]) + [
        req
        for reqs in project.get("optional-dependencies", {}).values()
        for req in reqs
    ]
    for library in ("pandas", "polars", "numpy"):
        assert not any(req.startswith(library) for req in declared), library
