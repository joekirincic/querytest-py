"""Mock values and column names: types inferred without `types` (#41),
NULL inside nested values (#34), and quoted column keys (#12)."""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

import pytest

from querytest import AmbiguousTypeError, mock_table, render_mocked, run_mocked

UTC = dt.timezone.utc

# The DB-API paramstyle of the recording connection below: querytest reads a
# connection's paramstyle from its class's module.
paramstyle = "pyformat"


# --- #41: types inferred from values ---------------------------------------------


@pytest.mark.parametrize(
    ("values", "cast"),
    [
        ([dt.date(2024, 3, 9)], "CAST('2024-03-09' AS DATE)"),
        ([dt.datetime(2024, 3, 9, 10, 30)], "CAST('2024-03-09 10:30:00' AS TIMESTAMP)"),
        (
            [dt.datetime(2024, 3, 9, 10, 30, tzinfo=UTC)],
            "CAST('2024-03-09 10:30:00+00:00' AS TIMESTAMPTZ)",
        ),
        ([Decimal("19.99"), Decimal("5"), 100], "CAST('19.99' AS DECIMAL(5, 2))"),
        ([0.1], "CAST(0.1 AS DOUBLE)"),
        ([1, 2.5], "CAST(1 AS DOUBLE)"),
    ],
)
def test_a_column_takes_its_type_from_its_values(values: list, cast: str) -> None:
    sql = render_mocked("SELECT x FROM t", {"t": [{"x": v} for v in values]}, "duckdb")
    assert cast in sql


def test_inferred_values_round_trip() -> None:
    row = {
        "d": dt.date(2024, 3, 9),
        "ts": dt.datetime(2024, 3, 9, 10, 30, 0, 123456),
        "tz": dt.datetime(
            2024, 3, 9, 10, 30, tzinfo=dt.timezone(dt.timedelta(hours=9))
        ),
        "amount": Decimal("19.99"),
        "price": 0.1,
        "n": None,
    }
    rows = run_mocked(
        "SELECT d, ts, tz, amount, price, price * 3 AS p3 FROM t",
        {"t": [row, {**row, "n": 1}]},
        "duckdb",
    )
    got = rows[0]
    assert got["d"] == row["d"] and type(got["d"]) is dt.date
    assert got["ts"] == row["ts"] and got["ts"].tzinfo is None
    assert got["tz"] == row["tz"]  # the same instant, returned in UTC
    assert got["amount"] == Decimal("19.99")
    # A float is a DOUBLE, so arithmetic on it is float arithmetic, as in
    # Python, and not DECIMAL arithmetic.
    assert type(got["price"]) is float and got["p3"] == 0.1 * 3


def test_integers_strings_and_bools_stay_bare_literals() -> None:
    sql = render_mocked(
        "SELECT a, b, c FROM t", {"t": [{"a": 1, "b": "x", "c": True}]}, "duckdb"
    )
    assert "SELECT 1 AS a, 'x' AS b, TRUE AS c" in sql


def test_a_given_type_wins_over_inference() -> None:
    sql = render_mocked(
        "SELECT x FROM t",
        {"t": mock_table([{"x": dt.date(2024, 3, 9)}], types={"x": "TIMESTAMP"})},
        "duckdb",
    )
    assert "CAST('2024-03-09' AS TIMESTAMP)" in sql


def test_every_column_that_needs_a_type_is_named_at_once() -> None:
    mocks = {
        "orders": [{"id": uuid.UUID(int=1), "meta": {"a": 1}, "ok": 1}],
        "events": [
            {"when": dt.datetime(2024, 1, 1), "n": 1},
            {"when": dt.datetime(2024, 1, 1, tzinfo=UTC), "n": 2},
        ],
    }
    with pytest.raises(AmbiguousTypeError) as excinfo:
        render_mocked("SELECT * FROM orders, events", mocks, "duckdb")
    message = str(excinfo.value)
    assert message.startswith("3 mock columns cannot be rendered without a type")
    for where in (
        "'orders' column 'id'",
        "'orders' column 'meta'",
        "'events' column 'when'",
    ):
        assert f"mock table {where}" in message
    assert message.endswith(
        "Give each a type in its mock's `types` (added to any it already has), "
        "for example:\n"
        "  mocks={'orders': mock_table(rows, types={'id': '<TYPE>', 'meta': "
        "'<TYPE>'}), 'events': mock_table(rows, types={'when': '<TYPE>'})}"
    )


def test_a_large_mock_is_inferred_the_same_way() -> None:
    # 20 rows or more are written as text.
    rows = [{"d": dt.date(2024, 3, i + 1), "x": i / 2} for i in range(25)]
    small = render_mocked("SELECT d, x FROM t", {"t": rows[:2]}, "duckdb")
    large = render_mocked("SELECT d, x FROM t", {"t": rows}, "duckdb")
    assert (
        "CAST('2024-03-01' AS DATE)" in small and "CAST('2024-03-01' AS DATE)" in large
    )
    assert "CAST(0.5 AS DOUBLE)" in large


# --- #34: None inside nested values -----------------------------------------------


def test_none_in_an_array_is_null() -> None:
    rows = run_mocked(
        "SELECT tags FROM t",
        {"t": mock_table([{"tags": ["a", None]}], types={"tags": "ARRAY<STRING>"})},
        "bigquery",
    )
    assert rows == [{"tags": ["a", None]}]


GA4 = "ARRAY<STRUCT<key STRING, value STRUCT<string_value STRING, int_value INT64>>>"


@pytest.mark.parametrize("n", [1, 25])  # the tree, and a mock written as text
def test_none_in_a_struct_field_is_null(n: int) -> None:
    row = {
        "event_params": [
            {"key": "page", "value": {"string_value": "/home", "int_value": None}},
            {"key": "n", "value": {"string_value": None, "int_value": 3}},
        ]
    }
    rows = run_mocked(
        "SELECT p.key, p.value.int_value AS i, p.value.string_value AS s "
        "FROM e, UNNEST(event_params) AS p",
        {"e": mock_table([row] * n, types={"event_params": GA4})},
        "bigquery",
    )
    assert rows[:2] == [
        {"key": "page", "i": None, "s": "/home"},
        {"key": "n", "i": 3, "s": None},
    ]


def test_a_nested_value_is_a_typed_literal_for_bigquery() -> None:
    sql = render_mocked(
        "SELECT tags FROM t",
        {"t": mock_table([{"tags": ["a", None]}], types={"tags": "ARRAY<STRING>"})},
        "bigquery",
    )
    assert "ARRAY<STRING>['a', NULL]" in sql
    assert "'None'" not in sql


def test_a_nested_value_still_needs_a_schema() -> None:
    with pytest.raises(AmbiguousTypeError, match="column 'tags'"):
        render_mocked("SELECT tags FROM t", {"t": [{"tags": ["a", None]}]}, "duckdb")


# --- #12: quoted mock column keys ---------------------------------------------------


def test_a_quoted_column_key_is_a_quoted_identifier() -> None:
    sql = render_mocked(
        'SELECT "OrderId", plain FROM t',
        {"t": [{'"OrderId"': 1, "plain": 2, "MixedCase": 3}]},
        "postgres",
    )
    assert '1 AS "OrderId"' in sql
    # Bare keys, mixed case included, are unchanged.
    assert "2 AS plain" in sql and "3 AS MixedCase" in sql


def test_a_doubled_quote_in_a_quoted_key_is_one_quote() -> None:
    sql = render_mocked('SELECT "a""b" FROM t', {"t": [{'"a""b"': 1}]}, "postgres")
    assert '1 AS "a""b"' in sql


def test_a_quoted_column_key_takes_a_type_as_written() -> None:
    rows = run_mocked(
        'SELECT "OrderId" FROM t',
        {"t": mock_table([{'"OrderId"': "7"}], types={'"OrderId"': "INT"})},
        "duckdb",
    )
    assert rows == [{"OrderId": 7}]


def test_a_percent_inside_a_nested_value_is_escaped_for_a_pyformat_driver() -> None:
    # Strings inside an array or struct are literals of their own, so they
    # get the same %-doubling as a top-level string value.
    connection = _RecordingConnection()
    run_mocked(
        "SELECT tags FROM t WHERE id = %(i)s",
        {
            "t": mock_table(
                [{"id": 1, "tags": ["50% off", None]}], types={"tags": "TEXT[]"}
            )
        },
        "postgres",
        params={"i": 1},
        connection=connection,
    )
    ((sql, _),) = connection.calls
    assert "'50%% off'" in sql and "NULL" in sql


class _RecordingCursor:
    """A pyformat DB-API cursor that records what it is asked to run."""

    description = [("tags",)]

    def __init__(self, calls: list) -> None:
        self._calls = calls

    def execute(self, sql: str, params: object = None) -> None:
        self._calls.append((sql, params))

    def fetchall(self) -> list:
        return []


class _RecordingConnection:
    def __init__(self) -> None:
        self.calls: list = []

    def cursor(self) -> _RecordingCursor:
        return _RecordingCursor(self.calls)
