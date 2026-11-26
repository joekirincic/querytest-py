from __future__ import annotations

import math
import sqlite3
from typing import Any

from querytest import SqlglotType, run_mocked


def test_sqlite_connection() -> None:
    conn = sqlite3.connect(":memory:")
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


def test_sqlite_with_schema_cast() -> None:
    conn = sqlite3.connect(":memory:")
    rows = run_mocked(
        "SELECT id, name FROM users ORDER BY id",
        mocks={
            "users": [
                {"id": 1, "name": "a"},
                {"id": 2, "name": "b"},
            ],
        },
        schemas={
            "users": {"id": SqlglotType.INT, "name": SqlglotType.TEXT},
        },
        source_dialect="sqlite",
        connection=conn,
    )
    assert rows == [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}]


def test_sqlite_infinity_with_schema() -> None:
    conn = sqlite3.connect(":memory:")
    rows = run_mocked(
        "SELECT i, x FROM t ORDER BY i",
        mocks={"t": [{"i": 1, "x": float("inf")}, {"i": 2, "x": float("-inf")}]},
        schemas={"t": {"x": SqlglotType.DOUBLE}},
        source_dialect="sqlite",
        connection=conn,
    )
    assert rows == [{"i": 1, "x": math.inf}, {"i": 2, "x": -math.inf}]


def test_sqlite_awkward_mock_column_names() -> None:
    # SQLite rejects a reserved word as a bare alias (`1 AS select`), so
    # querytest quotes keywords for a SQLite target.
    conn = sqlite3.connect(":memory:")
    row = {"order id": 1, "1st": 2, "select": 3, "order": 4, "OrderId": 5}
    rows = run_mocked(
        'SELECT "order id", "1st", "select", "order", OrderId FROM t',
        mocks={"t": [row]},
        source_dialect="sqlite",
        connection=conn,
    )
    assert rows == [row]


def test_sqlite_every_keyword_works_as_a_mock_column() -> None:
    from querytest.cte import _SQLITE_KEYWORDS

    conn = sqlite3.connect(":memory:")
    row: dict[str, Any] = {
        kw.lower(): i for i, kw in enumerate(sorted(_SQLITE_KEYWORDS))
    }
    rows = run_mocked(
        "SELECT * FROM t", mocks={"t": [row]}, source_dialect="sqlite", connection=conn
    )
    assert rows == [row]
