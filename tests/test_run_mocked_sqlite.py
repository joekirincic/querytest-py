from __future__ import annotations

import contextlib
import math
import sqlite3
from collections.abc import Iterator
from typing import Any

import pytest

from querytest import (
    MockTooLargeError,
    QueryTestType,
    analyze,
    mock_table,
    render_mocked,
    run_mocked,
)


@pytest.fixture
def conn() -> Iterator[sqlite3.Connection]:
    # Closed, so its finalizer doesn't warn inside some later test.
    with contextlib.closing(sqlite3.connect(":memory:")) as conn:
        yield conn


def test_sqlite_connection(conn: sqlite3.Connection) -> None:
    rows = run_mocked(
        "SELECT user_id, COUNT(*) AS n FROM events GROUP BY user_id ORDER BY user_id",
        mocks={
            "events": [
                {"user_id": 1},
                {"user_id": 1},
                {"user_id": 2},
            ],
        },
        source_dialect="sqlite",
        connection=conn,
    )
    assert rows == [{"user_id": 1, "n": 2}, {"user_id": 2, "n": 1}]


def test_sqlite_with_types_cast(conn: sqlite3.Connection) -> None:
    rows = run_mocked(
        "SELECT id, name FROM users ORDER BY id",
        mocks={
            "users": mock_table(
                [
                    {"id": 1, "name": "a"},
                    {"id": 2, "name": "b"},
                ],
                types={"id": QueryTestType.INT, "name": QueryTestType.TEXT},
            ),
        },
        source_dialect="sqlite",
        connection=conn,
    )
    assert rows == [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}]


def test_sqlite_infinity_with_types(conn: sqlite3.Connection) -> None:
    rows = run_mocked(
        "SELECT i, x FROM t ORDER BY i",
        mocks={
            "t": mock_table(
                [{"i": 1, "x": float("inf")}, {"i": 2, "x": float("-inf")}],
                types={"x": QueryTestType.DOUBLE},
            )
        },
        source_dialect="sqlite",
        connection=conn,
    )
    assert rows == [{"i": 1, "x": math.inf}, {"i": 2, "x": -math.inf}]


def test_sqlite_awkward_mock_column_names(conn: sqlite3.Connection) -> None:
    # SQLite rejects a reserved word as a bare alias (`1 AS select`), so
    # querytest quotes keywords for a SQLite target.
    row = {"order id": 1, "1st": 2, "select": 3, "order": 4, "OrderId": 5}
    rows = run_mocked(
        'SELECT "order id", "1st", "select", "order", OrderId FROM t',
        mocks={"t": [row]},
        source_dialect="sqlite",
        connection=conn,
    )
    assert rows == [row]


def test_sqlite_every_keyword_works_as_a_mock_column(conn: sqlite3.Connection) -> None:
    from querytest.cte import _SQLITE_KEYWORDS

    row: dict[str, Any] = {
        kw.lower(): i for i, kw in enumerate(sorted(_SQLITE_KEYWORDS))
    }
    rows = run_mocked(
        "SELECT * FROM t", mocks={"t": [row]}, source_dialect="sqlite", connection=conn
    )
    assert rows == [row]


def _count(n: int) -> list[dict]:
    with contextlib.closing(sqlite3.connect(":memory:")) as conn:
        return run_mocked(
            "SELECT COUNT(*) AS n FROM orders",
            mocks={"orders": [{"id": i} for i in range(n)]},
            source_dialect="sqlite",
            connection=conn,
        )


def test_sqlite_takes_a_mock_of_500_rows() -> None:
    assert _count(500) == [{"n": 500}]


def test_sqlite_mock_over_500_rows_is_a_clear_error() -> None:
    # SQLite allows 500 terms in a compound SELECT, and a mock is one term per
    # row. Its own error ("too many terms in compound SELECT") names neither
    # the mock nor the limit.
    with pytest.raises(MockTooLargeError) as excinfo:
        _count(501)

    message = str(excinfo.value)
    assert "'orders'" in message
    assert "501 rows" in message
    assert "500" in message


def test_sqlite_row_limit_applies_whenever_sqlite_is_the_target(
    conn: sqlite3.Connection,
) -> None:
    mocks = {"Orders": [{"id": i} for i in range(501)]}

    with pytest.raises(MockTooLargeError, match="'Orders'"):
        analyze("SELECT * FROM orders", mocks, "duckdb").to_sql("sqlite")
    # A SQLite connection makes SQLite the target, whatever the source.
    with pytest.raises(MockTooLargeError, match="'Orders'"):
        run_mocked(
            "SELECT * FROM orders",
            mocks,
            "duckdb",
            connection=conn,
        )

    # Any other target takes the same mock.
    assert render_mocked("SELECT * FROM orders", mocks, "duckdb")
    assert analyze("SELECT * FROM orders", mocks, "sqlite").to_sql("duckdb")


@pytest.mark.parametrize("source", ["sqlite", "postgres"])
def test_a_timestamp_mock_keeps_its_date_on_sqlite(
    conn: sqlite3.Connection, source: str
) -> None:
    # #29: before sqlglot 30.25.0 a TIMESTAMP rendered for SQLite as
    # CAST(... AS TIMESTAMP), which SQLite reads as the number 2024, so
    # DATE() gave -4707-06-09. pyproject.toml's floor excludes those versions.
    rows = run_mocked(
        "SELECT DATE(event_ts) AS d FROM e",
        mocks={
            "e": mock_table(
                [{"event_ts": "2024-03-01 08:00:00+00:00"}],
                types={"event_ts": "TIMESTAMP"},
            )
        },
        source_dialect=source,
        connection=conn,
        strict_translation=False,
    )
    assert rows == [{"d": "2024-03-01"}]
