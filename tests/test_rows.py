"""`Rows`, the result of `run_mocked` and `assert_query_result` (#110): a list
of row dicts that knows its columns and converts to pandas and polars."""

from __future__ import annotations

import contextlib
import copy
import datetime as dt
import pickle
import sqlite3
import sys
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pandas as pd
import polars as pl
import pytest

import querytest
from querytest import InvalidArgumentError, Rows, assert_query_result, run_mocked

SQL = "SELECT id, name FROM t ORDER BY id"
MOCKS = {"t": [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}, {"id": 3, "name": "c"}]}
EMPTY = "SELECT id, name FROM t WHERE id > 10"


@pytest.fixture
def rows() -> Rows:
    return run_mocked(SQL, MOCKS, "duckdb")


@pytest.fixture
def empty() -> Rows:
    return run_mocked(EMPTY, MOCKS, "duckdb")


@pytest.fixture
def conn() -> Iterator[sqlite3.Connection]:
    with contextlib.closing(sqlite3.connect(":memory:")) as conn:
        yield conn


# --- A list of dicts ---------------------------------------------------------


def test_is_exported() -> None:
    assert "Rows" in querytest.__all__
    assert querytest.Rows is Rows


def test_is_a_list_equal_to_a_plain_list(rows: Rows) -> None:
    plain = [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}, {"id": 3, "name": "c"}]
    assert isinstance(rows, Rows) and isinstance(rows, list)
    assert rows == plain
    assert plain == rows
    assert repr(rows) == repr(plain)
    assert type(rows[0]) is dict


def test_carries_its_columns(rows: Rows) -> None:
    assert rows.columns == ("id", "name")


def test_an_empty_result_keeps_its_columns(empty: Rows) -> None:
    assert empty == []
    assert empty.columns == ("id", "name")


def test_assert_query_result_returns_rows() -> None:
    got = assert_query_result(EMPTY, MOCKS, [], "duckdb")
    assert isinstance(got, Rows)
    assert got.columns == ("id", "name")


def test_select_cte_gives_the_cte_columns() -> None:
    rows = run_mocked(
        "WITH a AS (SELECT id AS x FROM t) SELECT * FROM t",
        MOCKS,
        "duckdb",
        select_cte="a",
    )
    assert rows.columns == ("x",)


def test_a_sqlite_result_carries_its_columns(conn: sqlite3.Connection) -> None:
    rows = run_mocked(SQL, MOCKS, "sqlite", connection=conn)
    assert isinstance(rows, Rows)
    assert rows.columns == ("id", "name")
    empty = run_mocked(EMPTY, MOCKS, "sqlite", connection=conn)
    assert empty == [] and empty.columns == ("id", "name")
    assert list(empty.to_pandas().columns) == ["id", "name"]


def test_a_name_returned_twice_is_refused() -> None:
    # A row dict would hold one of the two values, and a test could pass on
    # it (#110).
    with pytest.raises(
        InvalidArgumentError, match="more than one column with the same name: `a`\\."
    ) as info:
        run_mocked("SELECT 1 AS a, 2 AS b, 3 AS a", {}, "duckdb")
    assert info.value.argument == "sql"
    assert "with `AS`" in str(info.value)
    assert "columns are `a`, `b`, `a`." in str(info.value)


def test_select_star_of_a_join_with_a_shared_name_is_refused() -> None:
    mocks = {
        "orders": [{"id": 100, "user_id": 1, "amount": 5}],
        "users": [{"id": 1, "name": "ann"}],
    }
    sql = "SELECT * FROM orders o JOIN users u ON o.user_id = u.id"
    for check in (
        lambda: run_mocked(sql, mocks, "postgres"),
        lambda: assert_query_result(
            sql,
            mocks,
            [{"id": 1, "user_id": 1, "amount": 5, "name": "ann"}],
            "postgres",
        ),
    ):
        with pytest.raises(InvalidArgumentError, match="the same name: `id`\\."):
            check()


def test_a_name_returned_twice_on_a_dbapi_connection_is_refused(
    conn: sqlite3.Connection,
) -> None:
    with pytest.raises(InvalidArgumentError, match="the same name: `x`\\."):
        run_mocked(
            "SELECT a AS x, b AS x FROM t",
            {"t": [{"a": 1, "b": 2}]},
            "sqlite",
            connection=conn,
        )


def test_names_that_differ_in_case_are_two_columns() -> None:
    rows = run_mocked('SELECT 1 AS "X", 2 AS "x"', {}, "duckdb")
    assert rows == [{"X": 1, "x": 2}] and rows.columns == ("X", "x")


@pytest.mark.parametrize(
    "index",
    [slice(None, 1), slice(None, None, 2), slice(0, 0), slice(-2, None)],
    ids=["[:1]", "[::2]", "[:0]", "[-2:]"],
)
def test_a_slice_keeps_the_columns(rows: Rows, index: slice) -> None:
    part = rows[index]
    assert isinstance(part, Rows)
    assert part.columns == ("id", "name")
    assert part == list(rows)[index]


def test_an_index_gives_a_dict(rows: Rows) -> None:
    assert rows[0] == {"id": 1, "name": "a"}
    assert type(rows[-1]) is dict


def test_new_lists_are_plain_lists(rows: Rows) -> None:
    # As for any list subclass; the docstring says so.
    assert type(rows + []) is list
    assert type(sorted(rows, key=lambda r: r["id"])) is list
    assert type([r for r in rows]) is list


def test_changing_the_list_keeps_the_columns(rows: Rows) -> None:
    rows.append({"other": 1})
    assert rows.columns == ("id", "name")


@pytest.mark.parametrize("method", ["to_pandas", "to_polars"])
@pytest.mark.parametrize(
    "change, message",
    [
        (lambda r: r[0].update(extra=5), r"row 0 has the extra key 'extra'\."),
        (
            lambda r: r.__setitem__(1, {"ID": 2, "NAME": "b"}),
            r"row 1 has extra keys 'ID', 'NAME' and lacks 'id', 'name'\.",
        ),
        (lambda r: r[2].pop("name"), r"row 2 lacks 'name'\."),
        (lambda r: r.append({"other": 1}), r"row 3 has the extra key 'other' and"),
    ],
    ids=["extra", "renamed", "missing", "appended"],
)
def test_a_row_whose_keys_are_not_the_columns_is_refused(
    rows: Rows, method: str, change: Any, message: str
) -> None:
    # pandas and polars would drop the extra key or blank the row (#110).
    changed = copy.deepcopy(rows)
    change(changed)
    with pytest.raises(InvalidArgumentError, match=message) as info:
        getattr(changed, method)()
    assert f"Rows.{method}() needs every row" in str(info.value)


@pytest.mark.parametrize("method", ["to_pandas", "to_polars"])
def test_a_row_with_its_keys_in_another_order_converts(method: str) -> None:
    rows = Rows([{"a": 1, "b": 2}, {"b": 4, "a": 3}])
    frame = getattr(rows, method)()
    assert list(frame.columns) == ["a", "b"]
    assert list(frame["a"]) == [1, 3]


def test_copy_keeps_the_columns(rows: Rows) -> None:
    for copied in (rows.copy(), copy.copy(rows), copy.deepcopy(rows)):
        assert isinstance(copied, Rows)
        assert copied == rows and copied is not rows
        assert copied.columns == ("id", "name")


@pytest.mark.parametrize("protocol", range(pickle.HIGHEST_PROTOCOL + 1))
def test_pickling_keeps_the_columns(rows: Rows, empty: Rows, protocol: int) -> None:
    for result in (rows, empty):
        back = pickle.loads(pickle.dumps(result, protocol=protocol))
        assert isinstance(back, Rows)
        assert back == result
        assert back.columns == ("id", "name")


def test_columns_default_to_the_first_rows_keys() -> None:
    assert Rows([{"a": 1, "b": 2}]).columns == ("a", "b")
    assert Rows().columns == ()
    assert Rows([{"a": 1}], columns=["b"]).columns == ("b",)


# --- to_pandas ---------------------------------------------------------------


def test_to_pandas(rows: Rows) -> None:
    frame = rows.to_pandas()
    assert isinstance(frame, pd.DataFrame)
    assert list(frame.columns) == ["id", "name"]
    assert frame.to_dict("records") == rows
    assert frame["id"].dtype == "int64"


def test_to_pandas_with_dtypes(rows: Rows) -> None:
    frame = rows.to_pandas(dtypes={"id": "float64"})
    assert frame["id"].dtype == "float64"
    assert frame["id"].tolist() == [1.0, 2.0, 3.0]


def test_to_pandas_of_an_empty_result(empty: Rows) -> None:
    frame = empty.to_pandas()
    assert list(frame.columns) == ["id", "name"] and len(frame) == 0
    typed = empty.to_pandas(dtypes={"id": "int64", "name": "string"})
    assert typed["id"].dtype == "int64"
    assert typed["name"].dtype == "string"


def test_to_pandas_of_an_all_null_column() -> None:
    rows = run_mocked(
        "SELECT CAST(NULL AS DOUBLE) AS amt, CAST(NULL AS TIMESTAMP) AS ts, "
        "CAST(NULL AS BIGINT) AS n",
        {},
        "duckdb",
    )
    assert rows.to_pandas()["amt"].dtype == object
    frame = rows.to_pandas(
        dtypes={"amt": "float64", "ts": "datetime64[ns]", "n": "Int64"}
    )
    assert frame.dtypes.astype(str).to_dict() == {
        "amt": "float64",
        "ts": "datetime64[ns]",
        "n": "Int64",
    }


BIG = 9007199254740993  # 2**53 + 1, the first integer a float64 can't hold


def test_to_pandas_keeps_an_integer_column_with_a_null_exact() -> None:
    rows = run_mocked(f"SELECT * FROM (VALUES ({BIG}), (NULL)) v(id)", {}, "duckdb")
    frame = rows.to_pandas()
    assert frame["id"].dtype == "Int64"
    assert frame["id"].tolist() == [BIG, pd.NA]
    # A dtype builds the column from the values, not from floats (#110).
    assert rows.to_pandas(dtypes={"id": "Int64"})["id"].tolist() == [BIG, pd.NA]
    assert rows.to_pandas(dtypes={"id": "float64"})["id"].dtype == "float64"


def test_to_pandas_of_integers_beyond_int64_with_a_null() -> None:
    rows = Rows([{"u": 2**64 - 1, "h": 2**100}, {"u": None, "h": None}])
    frame = rows.to_pandas()
    assert frame["u"].dtype == "UInt64"
    assert frame["u"].tolist() == [2**64 - 1, pd.NA]
    assert frame["h"].dtype == object
    assert frame["h"].tolist() == [2**100, None]


@pytest.mark.parametrize(
    "values, dtype",
    [
        ([1, 2], "int64"),
        ([True, None], "object"),
        ([1, 2.5, None], "float64"),
        ([None, None], "object"),
    ],
    ids=["ints", "bools", "mixed", "nulls"],
)
def test_to_pandas_infers_other_columns_as_pandas_does(
    values: list[Any], dtype: str
) -> None:
    frame = Rows([{"a": v} for v in values]).to_pandas()
    assert str(frame["a"].dtype) == dtype


def test_a_null_integer_column_needs_the_nullable_int64() -> None:
    # The docs advise the nullable "Int64" for an all-NULL integer column:
    # numpy's "int64" has no missing value, and the error says so.
    rows = run_mocked("SELECT CAST(NULL AS BIGINT) AS n", {}, "duckdb")
    assert rows.to_pandas(dtypes={"n": "Int64"})["n"].dtype == "Int64"
    with pytest.raises(InvalidArgumentError) as info:
        rows.to_pandas(dtypes={"n": "int64"})
    assert isinstance(info.value, TypeError)  # what pandas raised before
    assert info.value.argument == "dtypes"
    message = str(info.value)
    assert "column 'n' the type 'int64', which has no missing value" in message
    assert "holds a NULL (row 0)" in message
    assert '"Int64"' in message


@pytest.mark.parametrize(
    "values, dtype, pandas_says",
    [
        (["a", "b"], "int64", "invalid literal for int()"),
        ([1.5], "int64", "Trying to coerce float values to integers"),
        ([1], "not-a-dtype", "not understood"),
        (["a", None], "int64", "invalid literal for int()"),
    ],
    ids=["str", "fraction", "unknown", "str-and-null"],
)
def test_a_dtypes_entry_pandas_cannot_build_names_the_column(
    values: list[Any], dtype: str, pandas_says: str
) -> None:
    rows = Rows([{"id": 1, "x": v} for v in values])
    with pytest.raises(InvalidArgumentError) as info:
        rows.to_pandas(dtypes={"x": dtype})
    message = str(info.value)
    assert f"column 'x' the type {dtype!r}, which pandas could not build" in message
    assert pandas_says in message  # pandas' own message is kept
    assert info.value.__cause__ is not None


def test_a_time_zone_dtype_for_a_naive_timestamp() -> None:
    # As the docs of `dtypes` say: pandas reads the naive value as a
    # wall-clock time in the zone, polars as UTC.
    rows = run_mocked("SELECT TIMESTAMP '2024-01-01 12:00:00' AS t", {}, "duckdb")
    zone = "America/New_York"
    in_pandas = rows.to_pandas(dtypes={"t": f"datetime64[us, {zone}]"})["t"][0]
    assert in_pandas == pd.Timestamp("2024-01-01 12:00", tz=zone)
    in_polars = rows.to_polars(dtypes={"t": pl.Datetime("us", zone)})["t"][0]
    assert in_polars == dt.datetime(2024, 1, 1, 12, tzinfo=dt.timezone.utc)
    assert in_polars.hour == 7  # shown in New York time


def test_to_pandas_keeps_decimals_exact() -> None:
    rows = run_mocked("SELECT CAST('19.99' AS DECIMAL(5, 2)) AS amt", {}, "duckdb")
    frame = rows.to_pandas()
    assert frame["amt"].dtype == object
    assert frame["amt"].tolist() == [Decimal("19.99")]
    assert rows.to_pandas(dtypes={"amt": "float64"})["amt"].tolist() == [19.99]


# --- to_polars ---------------------------------------------------------------


def test_to_polars(rows: Rows) -> None:
    frame = rows.to_polars()
    assert isinstance(frame, pl.DataFrame)
    assert frame.columns == ["id", "name"]
    assert frame.to_dicts() == rows
    assert frame.schema["id"] == pl.Int64


def test_to_polars_with_dtypes(rows: Rows) -> None:
    frame = rows.to_polars(dtypes={"id": pl.Int64})
    assert frame.schema == pl.Schema({"id": pl.Int64, "name": pl.String})


def test_to_polars_of_an_empty_result(empty: Rows) -> None:
    frame = empty.to_polars()
    assert frame.columns == ["id", "name"] and frame.height == 0
    typed = empty.to_polars(dtypes={"id": pl.Int64, "name": pl.String})
    assert typed.schema == pl.Schema({"id": pl.Int64, "name": pl.String})


def test_to_polars_of_an_all_null_column() -> None:
    rows = run_mocked(
        "SELECT CAST(NULL AS DOUBLE) AS amt, CAST(NULL AS TIMESTAMP) AS ts",
        {},
        "duckdb",
    )
    assert rows.to_polars().schema["amt"] == pl.Null
    frame = rows.to_polars(dtypes={"amt": pl.Float64, "ts": pl.Datetime})
    assert frame.schema["amt"] == pl.Float64
    assert frame.schema["ts"] == pl.Datetime("us")


def test_to_polars_reads_every_row_for_a_type() -> None:
    # polars infers from the first 100 rows unless told otherwise.
    rows = Rows([{"a": None}] * 150 + [{"a": 2}])
    assert rows.to_polars().schema["a"] == pl.Int64


def test_to_polars_makes_decimals_a_decimal_column() -> None:
    rows = run_mocked("SELECT CAST('19.99' AS DECIMAL(5, 2)) AS amt", {}, "duckdb")
    frame = rows.to_polars()
    assert isinstance(frame.schema["amt"], pl.Decimal)
    assert frame["amt"].to_list() == [Decimal("19.99")]


# --- Checks ------------------------------------------------------------------


@pytest.mark.parametrize("method", ["to_pandas", "to_polars"])
def test_an_unknown_dtypes_column_is_refused(rows: Rows, method: str) -> None:
    with pytest.raises(InvalidArgumentError) as info:
        getattr(rows, method)(dtypes={"namee": "x", "ID": "x", "zzz": "x"})
    message = str(info.value)
    assert "`namee` (did you mean `name`?)" in message
    assert "`ID` (did you mean `id`?)" in message
    assert "`zzz`," not in message and "`zzz`." in message
    assert "Its columns are `id`, `name`." in message
    assert info.value.argument == "dtypes"


@pytest.mark.parametrize("method", ["to_pandas", "to_polars"])
def test_dtypes_must_be_a_mapping(rows: Rows, method: str) -> None:
    with pytest.raises(InvalidArgumentError, match="`dtypes` must be a dict"):
        getattr(rows, method)(dtypes=["id"])


@pytest.mark.parametrize(
    ("method", "library"), [("to_pandas", "pandas"), ("to_polars", "polars")]
)
def test_a_missing_library_says_how_to_install_it(
    rows: Rows, method: str, library: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # None in sys.modules makes `import <library>` fail, as if not installed.
    monkeypatch.setitem(sys.modules, library, None)
    with pytest.raises(ModuleNotFoundError, match=f"needs {library}") as info:
        getattr(rows, method)()
    assert f"pip install {library}" in str(info.value)
    assert info.value.name == library
