from __future__ import annotations

import math
import sqlite3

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
