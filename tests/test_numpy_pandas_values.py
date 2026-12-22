"""numpy and pandas values in a list of row dicts, as mocks and as `expected`
(#91): the values `df.to_dict("records")` gives.

They are made the Python values they stand for, as in a pandas DataFrame
(#110), except a float NaN, which in a list of rows is a value and not NULL.
"""

from __future__ import annotations

import datetime as dt
import math
import os
import subprocess
import sys
import warnings
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from querytest import (
    AmbiguousTypeError,
    InvalidArgumentError,
    MissingSchemaError,
    QuerytestError,
    QueryTestType,
    UnsupportedColumnError,
    assert_query_result,
    mock_table,
    render_mocked,
    run_mocked,
)
from querytest._frames import pandas_value, python_rows, python_value

UTC = dt.timezone.utc


# --- The issue's reproductions -----------------------------------------------


def test_nat_in_a_row_dict_is_null() -> None:
    rows = run_mocked(
        "SELECT ts, ts IS NULL AS is_null FROM t",
        {"t": [{"ts": pd.NaT}, {"ts": dt.datetime(2024, 1, 1)}]},
        "databricks",
    )
    assert rows == [
        {"ts": None, "is_null": True},
        {"ts": dt.datetime(2024, 1, 1), "is_null": False},
    ]


def test_a_column_of_only_nat_needs_a_type_as_none_does() -> None:
    # It raised a bare ValueError from NaT.utcoffset().
    with pytest.raises(MissingSchemaError, match="column 'ts' is all NULL"):
        run_mocked("SELECT * FROM t", {"t": [{"ts": pd.NaT}]}, "databricks")
    rows = run_mocked(
        "SELECT ts IS NULL AS n FROM t",
        {"t": mock_table([{"ts": pd.NaT}], types={"ts": "TIMESTAMP"})},
        "databricks",
    )
    assert rows == [{"n": True}]


def test_a_numpy_integer_in_a_row_dict_is_an_integer() -> None:
    rows = run_mocked("SELECT * FROM t", {"t": [{"a": np.int64(3)}]}, "databricks")
    assert rows == [{"a": 3}]
    assert type(rows[0]["a"]) is int


def test_a_float_nan_in_a_row_dict_stays_nan() -> None:
    # The decision #91 left open: in a list of rows NaN is a value, as in a
    # polars DataFrame. Pass the pandas DataFrame itself to have its NaN be
    # NULL.
    for nan in (float("nan"), np.nan, np.float64("nan")):
        rows = run_mocked(
            "SELECT a IS NULL AS n, a FROM t", {"t": [{"a": nan}]}, "databricks"
        )
        assert rows[0]["n"] is False
        assert math.isnan(rows[0]["a"])


# --- numpy scalars -----------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (np.int8(-1), -1),
        (np.int16(300), 300),
        (np.int32(4), 4),
        (np.int64(3), 3),
        (np.uint8(255), 255),
        (np.uint64(2**63), 2**63),
        (np.float16(0.5), 0.5),
        (np.float32(1.5), 1.5),
        # The decimal written, not the float32 nearest to it (1.100000023...).
        (np.float32(1.1), 1.1),
        (np.float32(0.1), 0.1),
        (np.float16(0.1), 0.1),
        (np.float64(2.25), 2.25),
        (np.float64(0.1), 0.1),
        (np.bool_(True), True),
        (np.bool_(False), False),
        (np.str_("a"), "a"),
        (np.bytes_(b"a"), b"a"),
        (np.datetime64("2024-01-02"), dt.date(2024, 1, 2)),
        (np.datetime64("2024-01-02T03:04:05"), dt.datetime(2024, 1, 2, 3, 4, 5)),
        (
            np.datetime64("2024-01-02T03:04:05.123456", "us"),
            dt.datetime(2024, 1, 2, 3, 4, 5, 123456),
        ),
        (
            # .item() alone would give an int of nanoseconds.
            np.datetime64("2024-01-02T03:04:05.123456000", "ns"),
            dt.datetime(2024, 1, 2, 3, 4, 5, 123456),
        ),
        (np.datetime64("2024-01-02T03", "h"), dt.datetime(2024, 1, 2, 3)),
        (np.datetime64("NaT", "D"), None),
        (np.datetime64("NaT", "ns"), None),
        (np.timedelta64(90, "s"), dt.timedelta(seconds=90)),
        (np.timedelta64(3, "D"), dt.timedelta(days=3)),
        (np.timedelta64(2_000, "ns"), dt.timedelta(microseconds=2)),
        (np.timedelta64(2, "W"), dt.timedelta(days=14)),
        (
            pd.Timestamp("2024-01-02 03:04:05.123456"),
            dt.datetime(2024, 1, 2, 3, 4, 5, 123456),
        ),
        (pd.Timedelta(2_000, "ns"), dt.timedelta(microseconds=2)),
        (np.timedelta64("NaT", "ns"), None),
        (np.float64("nan"), float("nan")),
    ],
    ids=repr,
)
def test_a_numpy_scalar_becomes_its_python_value(value: Any, expected: Any) -> None:
    got = python_value(value)
    assert type(got) is type(expected)
    if isinstance(expected, float) and math.isnan(expected):
        assert math.isnan(got)
    else:
        assert got == expected


def test_a_numpy_1_bool_becomes_a_python_bool() -> None:
    # numpy 1.x names its bool scalar class `bool_`, numpy 2.x `bool`; CI's
    # older-stack job runs the tests above on numpy 1.26. Here, a stand-in
    # with numpy 1's class names, so that numpy 2 tests the name too.
    generic = type("generic", (), {"__module__": "numpy"})
    bool_ = type(
        "bool_", (generic,), {"__module__": "numpy", "item": lambda self: True}
    )
    assert python_value(bool_()) is True


@pytest.mark.parametrize(
    "value",
    [
        # Finer than a microsecond: a datetime would lose the nanoseconds.
        np.datetime64("2024-01-02T03:04:05.123456789", "ns"),
        np.timedelta64(1_500, "ns"),
        pd.Timestamp("2024-01-02 03:04:05.123456789"),
        pd.Timedelta(1_500, "ns"),
        # Spans, which a date would make their first day.
        np.datetime64("2024-01", "M"),
        np.datetime64("2024", "Y"),
        np.datetime64("2024-01-01", "W"),
        # No fixed length, and beyond the year 9999.
        np.timedelta64(2, "M"),
        np.timedelta64(1, "Y"),
        np.datetime64("10000-01-01", "D"),
        # No Python value means the same.
        np.array([(1, 2.0)], dtype=[("a", "i4"), ("b", "f8")])[0],
        np.longdouble("1.1"),
        np.complex64(1 + 2j),
        np.dtype("int64"),
        np.ma.masked,
        np.array(1),
    ],
    ids=repr,
)
def test_a_value_with_no_python_value_that_means_the_same_is_left(
    value: Any,
) -> None:
    # Under a given type it is then written as its own text, as before #91.
    assert python_value(value) is value


@pytest.mark.parametrize(
    ("value", "expected", "sql_type"),
    [
        (np.int64(3), 3, "INTEGER"),
        (np.int32(4), 4, "INTEGER"),
        (np.uint8(5), 5, "INTEGER"),
        (np.float32(1.5), 1.5, "DOUBLE"),
        (np.float64(2.25), 2.25, "DOUBLE"),
        (np.bool_(True), True, "BOOLEAN"),
        (np.str_("a"), "a", "VARCHAR"),
        (np.datetime64("2024-01-02"), dt.date(2024, 1, 2), "DATE"),
        (
            np.datetime64("2024-01-02T03:04:05.5", "ns"),
            dt.datetime(2024, 1, 2, 3, 4, 5, 500000),
            "TIMESTAMP",
        ),
    ],
    ids=lambda v: type(v).__name__ if not isinstance(v, (str, int, float)) else None,
)
def test_a_numpy_scalar_in_a_mock_runs_as_its_python_value(
    value: Any, expected: Any, sql_type: str
) -> None:
    rows = run_mocked(
        "SELECT x, typeof(x) AS t FROM t", {"t": [{"x": value}]}, "duckdb"
    )
    assert rows == [{"x": expected, "t": sql_type}]
    assert type(rows[0]["x"]) is type(expected)


# --- Values that worked under a given type before #91 still do -----------------


NANOSECONDS = {
    "t": [
        {"ts": pd.Timestamp("2024-01-01 00:00:00.123456789")},
        {"ts": np.datetime64("2024-01-01T00:00:00.000000001", "ns")},
    ]
}


def _typed(mocks: dict[str, Any], types: dict[str, Any]) -> dict[str, Any]:
    """`mocks` with each table's rows wrapped in mock_table with `types`."""
    return {table: mock_table(rows, types=types) for table, rows in mocks.items()}


def test_nanoseconds_are_kept_under_a_nanosecond_type() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # no "Discarding nonzero nanoseconds"
        rows = run_mocked(
            "SELECT ts::VARCHAR AS s FROM t",
            _typed(NANOSECONDS, {"ts": QueryTestType.TIMESTAMP_NS}),
            "duckdb",
        )
        sql = render_mocked(
            "SELECT ts FROM t",
            _typed(NANOSECONDS, {"ts": "TIMESTAMP_NTZ(9)"}),
            "snowflake",
        )
    assert rows == [
        {"s": "2024-01-01 00:00:00.123456789"},
        {"s": "2024-01-01 00:00:00.000000001"},
    ]
    assert "CAST('2024-01-01 00:00:00.123456789' AS TIMESTAMPNTZ(9))" in sql
    assert "CAST('2024-01-01T00:00:00.000000001' AS TIMESTAMPNTZ(9))" in sql


def test_nanoseconds_in_expected_are_not_cut_to_match() -> None:
    # The driver gives microseconds, so the nanoseconds expected show in the
    # diff instead of being dropped to make the rows equal.
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(AssertionError, match=r"expected Timestamp\('2024"):
            assert_query_result(
                "SELECT ts FROM t",
                _typed(NANOSECONDS, {"ts": QueryTestType.TIMESTAMP_NS}),
                [{"ts": NANOSECONDS["t"][0]["ts"]}, {"ts": NANOSECONDS["t"][1]["ts"]}],
                "duckdb",
            )


def test_a_frame_cuts_nanoseconds_to_microseconds_without_a_warning() -> None:
    # As #110 made it: a datetime the driver's rows can equal.
    frame = pd.DataFrame({"ts": pd.to_datetime(["2024-01-01 00:00:00.123456789"])})
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        rows = run_mocked("SELECT ts FROM t", {"t": frame}, "duckdb")
        assert_query_result("SELECT ts FROM t", {"t": frame}, frame, "duckdb")
    assert rows == [{"ts": dt.datetime(2024, 1, 1, 0, 0, 0, 123456)}]


@pytest.mark.parametrize(
    ("value", "sql_type", "expected"),
    [
        (np.float32(1.1), "DOUBLE", 1.1),
        (np.float32(0.1), "DOUBLE", 0.1),
        (np.timedelta64(2, "M"), "INTERVAL", dt.timedelta(days=60)),
        (np.timedelta64(1, "Y"), "INTERVAL", dt.timedelta(days=360)),
        (np.datetime64("10000-01-01", "D"), "VARCHAR", "10000-01-01"),
        (np.datetime64("2024-01", "M"), "VARCHAR", "2024-01"),
        (
            np.array([(1, 2.0)], dtype=[("a", "i4"), ("b", "f8")])[0],
            "STRUCT(a INT, b DOUBLE)",
            {"a": 1, "b": 2.0},
        ),
        (np.dtype("int64"), "VARCHAR", "int64"),
        (np.array(1), "INT", 1),
    ],
    ids=repr,
)
def test_a_value_that_worked_under_a_given_type_still_does(
    value: Any, sql_type: str, expected: Any
) -> None:
    rows = run_mocked(
        "SELECT x FROM t",
        {"t": mock_table([{"x": value}], types={"x": sql_type})},
        "duckdb",
    )
    assert rows == [{"x": expected}]


def test_float32_arithmetic_is_on_the_value_written() -> None:
    for types in ({"x": "DOUBLE"}, None):
        rows = run_mocked(
            "SELECT x, x * 10 = 11 AS eq FROM t",
            {"t": mock_table([{"x": np.float32(1.1)}], types=types)},
            "duckdb",
        )
        assert rows == [{"x": 1.1, "eq": True}]


def test_a_masked_value_still_needs_a_schema() -> None:
    with pytest.raises(AmbiguousTypeError, match="column 'x': masked"):
        run_mocked("SELECT x FROM t", {"t": [{"x": np.ma.masked}]}, "duckdb")


def test_nested_values_in_the_callers_rows_are_not_changed() -> None:
    xs = [np.int64(1), pd.NA]
    s = {"n": np.int32(3)}
    rows = [{"xs": xs, "s": s}]
    run_mocked(
        "SELECT xs, s FROM t",
        {"t": mock_table(rows, types={"xs": "INT[]", "s": "STRUCT(n INT)"})},
        "duckdb",
    )
    assert rows[0]["xs"] is xs and rows[0]["s"] is s
    assert type(xs[0]) is np.int64 and xs[1] is pd.NA
    assert type(s["n"]) is np.int32


def test_a_numpy_timedelta_in_a_mock_needs_a_type_as_a_timedelta_does() -> None:
    rows = run_mocked(
        "SELECT x FROM t",
        {"t": mock_table([{"x": np.timedelta64(90, "s")}], types={"x": "INTERVAL"})},
        "duckdb",
    )
    assert rows == [{"x": dt.timedelta(seconds=90)}]


def test_numpy_bytes_are_refused_as_bytes_are() -> None:
    with pytest.raises(UnsupportedColumnError, match="of type bytes"):
        run_mocked("SELECT x FROM t", {"t": [{"x": np.bytes_(b"a")}]}, "duckdb")


def test_numpy_and_python_integers_in_one_column_are_one_type() -> None:
    rows = run_mocked(
        "SELECT a, typeof(a) AS t FROM t ORDER BY a",
        {"t": [{"a": np.int64(1)}, {"a": 2}, {"a": np.int32(3)}]},
        "duckdb",
    )
    assert rows == [
        {"a": 1, "t": "INTEGER"},
        {"a": 2, "t": "INTEGER"},
        {"a": 3, "t": "INTEGER"},
    ]


def test_numpy_and_python_floats_in_one_column_are_a_double() -> None:
    sql = render_mocked(
        "SELECT a FROM t", {"t": [{"a": np.float64(0.1)}, {"a": 2.5}]}, "duckdb"
    )
    assert "CAST(0.1 AS DOUBLE)" in sql
    assert "CAST(2.5 AS DOUBLE)" in sql


def test_numpy_values_inside_a_nested_value_are_python_values() -> None:
    rows = run_mocked(
        "SELECT xs, s FROM t",
        {
            "t": mock_table(
                [
                    {
                        "xs": [np.int64(1), np.int64(2), pd.NA],
                        "s": {"n": np.int32(3), "seen": pd.NaT},
                    }
                ],
                types={"xs": "INT[]", "s": "STRUCT(n INT, seen TIMESTAMP)"},
            )
        },
        "duckdb",
    )
    assert rows == [{"xs": [1, 2, None], "s": {"n": 3, "seen": None}}]


# --- pandas values -----------------------------------------------------------


def test_nat_in_a_column_of_aware_datetimes_is_null() -> None:
    rows = run_mocked(
        "SELECT ts, typeof(ts) AS t FROM t",
        {"t": [{"ts": pd.Timestamp("2024-03-09T10:30Z")}, {"ts": pd.NaT}]},
        "duckdb",
    )
    assert rows == [
        {
            "ts": dt.datetime(2024, 3, 9, 10, 30, tzinfo=UTC),
            "t": "TIMESTAMP WITH TIME ZONE",
        },
        {"ts": None, "t": "TIMESTAMP WITH TIME ZONE"},
    ]


def test_pd_na_in_a_row_dict_is_null() -> None:
    rows = run_mocked(
        "SELECT COUNT(x) AS n, COUNT(*) FILTER (WHERE x IS NULL) AS nulls FROM t",
        {"t": [{"x": 1}, {"x": pd.NA}]},
        "duckdb",
    )
    assert rows == [{"n": 1, "nulls": 1}]


def test_pandas_timestamps_and_timedeltas_in_row_dicts() -> None:
    rows = run_mocked(
        "SELECT naive, typeof(naive) AS tn, aware, typeof(aware) AS ta, gap FROM t",
        {
            "t": mock_table(
                [
                    {
                        "naive": pd.Timestamp("2024-03-09 10:30"),
                        "aware": pd.Timestamp(
                            "2024-03-09 10:30", tz="America/New_York"
                        ),
                        "gap": pd.Timedelta("1h30min"),
                    }
                ],
                types={"gap": "INTERVAL"},
            )
        },
        "duckdb",
    )
    assert rows == [
        {
            "naive": dt.datetime(2024, 3, 9, 10, 30),
            "tn": "TIMESTAMP",
            "aware": dt.datetime(2024, 3, 9, 15, 30, tzinfo=UTC),
            "ta": "TIMESTAMP WITH TIME ZONE",
            "gap": dt.timedelta(hours=1, minutes=30),
        }
    ]


def _orders() -> pd.DataFrame:
    """A frame with a column of each kind, each with a missing value."""
    return pd.DataFrame(
        {
            "id": [1, 2],
            "qty": pd.array([3, None], dtype="Int64"),
            "price": [9.5, np.nan],
            "status": pd.Series(["paid", None], dtype=object),
            "paid": [True, False],
            "placed": pd.to_datetime(["2024-03-09 10:30", None]),
            "shipped": pd.to_datetime(["2024-03-10T08:00Z", None]),
            "late": pd.to_timedelta(["1h", None]),
        }
    )


def test_rows_from_to_dict_records_are_mocks() -> None:
    orders = _orders()
    records = orders.to_dict("records")
    # A value read out of a frame by label is a numpy scalar.
    records.append({**records[0], "id": orders.loc[0, "id"] + 2})
    rows = run_mocked(
        "SELECT id, qty, price, price IS NULL AS no_price, status, paid, placed,"
        " shipped, late FROM t ORDER BY id",
        {"t": mock_table(records, types={"late": "INTERVAL"})},
        "duckdb",
    )
    assert rows[0] == {
        "id": 1,
        "qty": 3,
        "price": 9.5,
        "no_price": False,
        "status": "paid",
        "paid": True,
        "placed": dt.datetime(2024, 3, 9, 10, 30),
        "shipped": dt.datetime(2024, 3, 10, 8, tzinfo=UTC),
        "late": dt.timedelta(hours=1),
    }
    second = dict(rows[1])
    # pandas' NaN for the missing price stays NaN in a list of rows...
    assert math.isnan(second.pop("price")) and second.pop("no_price") is False
    # ...and every other missing value is NULL.
    assert second == {
        "id": 2,
        "qty": None,
        "status": None,
        "paid": False,
        "placed": None,
        "shipped": None,
        "late": None,
    }
    assert rows[2] == {**rows[0], "id": 3}


def test_nan_for_a_missing_string_is_not_null_either() -> None:
    # pandas marks a missing string with NaN: in pandas 3's string column,
    # and in a pandas 2 object column, as read_csv makes one, and
    # to_dict("records") gives it. In a list of rows it is a float, so the
    # column has no one type. (pandas 2 keeps a None it is given as None.)
    records = pd.DataFrame({"s": ["a", np.nan]}).to_dict("records")
    assert math.isnan(records[1]["s"])
    with pytest.raises(AmbiguousTypeError, match="column 's': nan"):
        run_mocked("SELECT s FROM t", {"t": records}, "duckdb")


def test_the_frame_itself_makes_its_nan_null() -> None:
    rows = run_mocked(
        "SELECT price IS NULL AS no_price FROM t ORDER BY id",
        {"t": mock_table(_orders(), types={"late": "INTERVAL"})},
        "duckdb",
    )
    assert rows == [{"no_price": False}, {"no_price": True}]


# --- expected ----------------------------------------------------------------


def test_numpy_and_pandas_values_in_expected_match() -> None:
    mocks = {
        "t": [
            {
                "n": 3,
                "x": 1.5,
                "b": True,
                "s": "a",
                "d": dt.date(2024, 1, 2),
                "ts": dt.datetime(2024, 1, 2, 3, 4),
                "tz": dt.datetime(2024, 1, 2, tzinfo=UTC),
                "missing": None,
                "gap": dt.timedelta(hours=1),
            }
        ]
    }
    mocks = {
        "t": mock_table(mocks["t"], types={"missing": "TIMESTAMP", "gap": "INTERVAL"})
    }
    assert_query_result(
        "SELECT * FROM t",
        mocks,
        [
            {
                "n": np.int64(3),
                "x": np.float32(1.5),
                "b": np.bool_(True),
                "s": np.str_("a"),
                "d": np.datetime64("2024-01-02"),
                "ts": pd.Timestamp("2024-01-02 03:04"),
                "tz": pd.Timestamp("2024-01-02", tz="UTC"),
                "missing": pd.NaT,
                "gap": pd.Timedelta("1h"),
            }
        ],
        "duckdb",
    )


def test_pd_na_in_expected_matches_null() -> None:
    assert_query_result(
        "SELECT x FROM t ORDER BY x NULLS LAST",
        {"t": [{"x": None}, {"x": 1}]},
        [{"x": np.int64(1)}, {"x": pd.NA}],
        "duckdb",
    )


def test_to_dict_records_in_expected_matches() -> None:
    frame = pd.DataFrame(
        {
            "id": [1, 2],
            "qty": pd.array([3, None], dtype="Int64"),
            "placed": pd.to_datetime(["2024-03-09 10:30", None]),
        }
    )
    assert_query_result(
        "SELECT id, qty, placed FROM t ORDER BY id",
        {"t": frame},
        frame.to_dict("records"),
        "duckdb",
    )


def test_nan_in_a_plain_expected_does_not_match_null() -> None:
    with pytest.raises(AssertionError, match=r"Row 1, 'x': actual None, expected nan"):
        assert_query_result(
            "SELECT x FROM t",
            {"t": mock_table([{"x": None}], types={"x": "DOUBLE"})},
            [{"x": np.nan}],
            "duckdb",
        )


# --- Values with no Python equivalent ----------------------------------------


@pytest.mark.parametrize(
    "value",
    [np.array([1, 2]), np.array([[1], [2]]), np.ma.array([1, 2])],
    ids=["array", "2-d array", "masked array"],
)
def test_a_numpy_array_is_refused(value: Any) -> None:
    # It never worked: as text an array is [1 2].
    for types in (None, {"a": "INT[]"}):
        with pytest.raises(UnsupportedColumnError) as info:
            run_mocked(
                "SELECT a FROM t",
                {"t": mock_table([{"id": 1, "a": value}], types=types)},
                "duckdb",
            )
        message = str(info.value)
        assert message.startswith("mock table 't' row 0 column 'a' holds ")
        assert "a numpy array" in message and "Convert it first" in message
        assert info.value.column == "a"
        assert info.value.column_class == type(value).__name__
        assert isinstance(info.value, QuerytestError)


def test_an_array_cell_says_how_to_make_it_a_list() -> None:
    with pytest.raises(UnsupportedColumnError, match=r"`\.tolist\(\)`"):
        run_mocked("SELECT a FROM t", {"t": [{"a": np.array([1, 2])}]}, "duckdb")


def test_an_array_cell_in_a_frame_is_refused_the_same_way() -> None:
    # It raised a bare ValueError from ndarray.item().
    frame = pd.DataFrame({"a": [np.array([1, 2])]})
    with pytest.raises(UnsupportedColumnError, match="mock table 't' row 0 column"):
        run_mocked("SELECT a FROM t", {"t": frame}, "duckdb")


def test_an_array_inside_a_nested_value_is_refused() -> None:
    with pytest.raises(UnsupportedColumnError) as info:
        run_mocked(
            "SELECT xs FROM t",
            {"t": mock_table([{"xs": [np.array([1, 2])]}], types={"xs": "INT[][]"})},
            "duckdb",
        )
    assert "column 'xs' holds [array([1, 2])], with array([1, 2]) in it" in str(
        info.value
    )
    assert info.value.column == "xs"
    assert info.value.column_class == "ndarray"  # the array, not the list


def test_an_array_in_expected_is_an_invalid_argument() -> None:
    # Rows are numbered from 1, as in the failure's diff.
    with pytest.raises(InvalidArgumentError, match="`expected` row 2 column 'a'") as i:
        assert_query_result(
            "SELECT 1 AS a", {}, [{"a": 1}, {"a": np.array([1, 2])}], "duckdb"
        )
    assert i.value.argument == "expected"


def test_an_array_in_an_expected_frame_is_numbered_from_1_too() -> None:
    frame = pd.DataFrame({"a": [np.array([1, 2])]})
    with pytest.raises(InvalidArgumentError, match="`expected` row 1 column 'a'"):
        assert_query_result("SELECT 1 AS a", {}, frame, "duckdb")


# --- Conversion ----------------------------------------------------------------


def test_rows_of_plain_values_are_not_copied() -> None:
    rows = [{"a": 1, "b": "x", "c": 1.5, "d": None, "e": [1], "f": Decimal("1")}]
    assert python_rows(rows, "t", _unexpected) is rows


def test_only_rows_that_change_are_copied() -> None:
    plain = {"a": 1}
    numpy = {"a": np.int64(2)}
    rows = [plain, numpy]
    got = python_rows(rows, "t", _unexpected)
    assert got == [{"a": 1}, {"a": 2}]
    assert got[0] is plain and numpy == {"a": np.int64(2)}  # left as it was


def test_pandas_value_is_python_value_with_nan_as_null() -> None:
    assert pandas_value(np.float64("nan")) is None
    assert math.isnan(python_value(np.float64("nan")))
    assert pandas_value(np.int64(3)) == 3 == python_value(np.int64(3))


def _unexpected(message: str, column: Any, value: Any) -> Exception:
    raise AssertionError(message)


def test_checking_plain_rows_imports_no_frame_library() -> None:
    code = (
        "import sys, datetime, querytest\n"
        "querytest.assert_query_result(\n"
        "    'SELECT a, b FROM t', {'t': [{'a': 1, 'b': datetime.date(2024, 1, 1)}]},\n"
        "    [{'a': 1, 'b': datetime.date(2024, 1, 1)}], 'duckdb')\n"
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
