from __future__ import annotations

import datetime
from decimal import Decimal

import duckdb
import pytest

from querytest import SqlglotType, run_mocked


def test_multi_row_typed_column_keeps_type() -> None:
    # Regression: multi-row DECIMAL/DATE/TIMESTAMP mock columns must round-trip
    # as typed values, not strings. Casting only the first UNION branch let
    # DuckDB widen the whole column to VARCHAR when later rows rendered as bare
    # string literals, silently mistyping the mock.
    rows = run_mocked(
        "SELECT a, d FROM t ORDER BY a",
        mocks={
            "t": [
                {"a": Decimal("2.5"), "d": datetime.date(2020, 1, 1)},
                {"a": Decimal("3.5"), "d": datetime.date(2021, 6, 15)},
            ]
        },
        schemas={"t": {"a": SqlglotType.DECIMAL, "d": SqlglotType.DATE}},
        source_dialect="duckdb",
    )
    assert rows == [
        {"a": Decimal("2.5"), "d": datetime.date(2020, 1, 1)},
        {"a": Decimal("3.5"), "d": datetime.date(2021, 6, 15)},
    ]


def test_default_connection_groupby() -> None:
    rows = run_mocked(
        "SELECT user_id, COUNT(*) AS n FROM analytics.events "
        "GROUP BY user_id ORDER BY user_id",
        mocks={
            "analytics.events": [
                {"user_id": 1},
                {"user_id": 1},
                {"user_id": 2},
            ],
        },
        source_dialect="duckdb",
    )
    assert rows == [{"user_id": 1, "n": 2}, {"user_id": 2, "n": 1}]


def test_user_provided_connection() -> None:
    conn = duckdb.connect(":memory:")
    rows = run_mocked(
        "SELECT id, name FROM users ORDER BY id",
        mocks={"users": [{"id": 2, "name": "b"}, {"id": 1, "name": "a"}]},
        source_dialect="duckdb",
        connection=conn,
    )
    assert rows == [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}]


def test_join() -> None:
    rows = run_mocked(
        "SELECT u.name, o.amount FROM users u "
        "JOIN orders o ON o.user_id = u.id ORDER BY o.amount",
        mocks={
            "users": [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}],
            "orders": [
                {"user_id": 1, "amount": 10},
                {"user_id": 2, "amount": 20},
            ],
        },
        source_dialect="duckdb",
    )
    assert rows == [{"name": "a", "amount": 10}, {"name": "b", "amount": 20}]


def test_schema_pins_type_for_all_null_column() -> None:
    rows = run_mocked(
        "SELECT id, name FROM users",
        mocks={"users": [{"id": 1, "name": None}]},
        schemas={"users": {"id": SqlglotType.BIGINT, "name": SqlglotType.TEXT}},
        source_dialect="duckdb",
    )
    assert rows == [{"id": 1, "name": None}]


def test_empty_table_with_schema() -> None:
    rows = run_mocked(
        "SELECT COUNT(*) AS n FROM users",
        mocks={"users": []},
        schemas={"users": {"id": SqlglotType.BIGINT}},
        source_dialect="duckdb",
    )
    assert rows == [{"n": 0}]


def test_subquery() -> None:
    rows = run_mocked(
        "SELECT n FROM (SELECT COUNT(*) AS n FROM events) sub",
        mocks={"events": [{"id": 1}, {"id": 2}, {"id": 3}]},
        source_dialect="duckdb",
    )
    assert rows == [{"n": 3}]


def test_passthrough_when_mocks_empty() -> None:
    rows = run_mocked(
        "SELECT 1 AS one",
        mocks={},
        source_dialect="duckdb",
    )
    assert rows == [{"one": 1}]


def test_existing_cte_not_shadowed() -> None:
    rows = run_mocked(
        "WITH foo AS (SELECT 1 AS x) "
        "SELECT foo.x, e.id FROM foo, events e ORDER BY e.id",
        mocks={"events": [{"id": 10}, {"id": 20}]},
        source_dialect="duckdb",
    )
    assert rows == [{"x": 1, "id": 10}, {"x": 1, "id": 20}]


def test_missing_schema_for_empty_table_errors() -> None:
    from querytest.errors import MissingSchemaError

    with pytest.raises(MissingSchemaError):
        run_mocked(
            "SELECT * FROM users",
            mocks={"users": []},
            source_dialect="duckdb",
        )
