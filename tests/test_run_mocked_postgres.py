"""End-to-end checks against a real Postgres (Docker, via testcontainers).

Marked `postgres`; deselect with `-m "not postgres"`. Skipped when Docker is
not reachable, except in CI, where that fails. On Docker Desktop for macOS,
testcontainers' reaper container may fail to mount the Docker socket; run with
`TESTCONTAINERS_RYUK_DISABLED=true`.
"""

from __future__ import annotations

import math
import os
from collections.abc import Iterator

import pytest

from querytest import QueryTestType, run_mocked

pytestmark = pytest.mark.postgres


@pytest.fixture(scope="module")
def pg_conn() -> Iterator[object]:
    psycopg = pytest.importorskip("psycopg")
    postgres = pytest.importorskip("testcontainers.postgres")
    try:
        container = postgres.PostgresContainer("postgres:16-alpine").start()
    except Exception as exc:  # Docker not running or image unavailable
        if os.environ.get("CI"):  # a skip would pass without testing Postgres
            raise
        pytest.skip(f"Postgres container unavailable: {exc}")
    try:
        url = container.get_connection_url().replace("+psycopg2", "")
        with psycopg.connect(url, autocommit=True) as conn:
            yield conn
    finally:
        container.stop()


def test_non_finite_floats_round_trip(pg_conn: object) -> None:
    rows = run_mocked(
        "SELECT i, x FROM t ORDER BY i",
        mocks={
            "t": [
                {"i": 1, "x": float("nan")},
                {"i": 2, "x": float("inf")},
                {"i": 3, "x": float("-inf")},
            ]
        },
        schemas={"t": {"x": QueryTestType.DOUBLE}},
        source_dialect="postgres",
        connection=pg_conn,
    )
    xs = [r["x"] for r in rows]
    assert math.isnan(xs[0])
    assert xs[1:] == [math.inf, -math.inf]


def test_columns_qualified_with_unaliased_mocked_tables(pg_conn: object) -> None:
    rows = run_mocked(
        "SELECT orders.id, analytics.customers.name FROM orders "
        "JOIN analytics.customers ON orders.cid = customers.id",
        mocks={
            "orders": [{"id": 1, "cid": 10}],
            "analytics.customers": [{"id": 10, "name": "a"}],
        },
        source_dialect="postgres",
        connection=pg_conn,
    )
    assert rows == [{"id": 1, "name": "a"}]


def test_awkward_mock_column_names(pg_conn: object) -> None:
    row = {"order id": 1, "1st": 2, "select": 3, "order": 4}
    rows = run_mocked(
        'SELECT "order id", "1st", "select", "order" FROM t',
        mocks={"t": [row]},
        source_dialect="postgres",
        connection=pg_conn,
    )
    assert rows == [row]


def test_mixed_case_mock_column_folds_like_an_unquoted_name(pg_conn: object) -> None:
    # Known limitation (#6): a mock column name is emitted unquoted when it can
    # be, so Postgres folds `OrderId` to `orderid`, as it would an unquoted
    # name in a CREATE TABLE. The unquoted reference works; `"OrderId"` would
    # not.
    rows = run_mocked(
        "SELECT OrderId FROM t",
        mocks={"t": [{"OrderId": 1}]},
        source_dialect="postgres",
        connection=pg_conn,
    )
    assert rows == [{"orderid": 1}]


def test_two_unaliased_mocks_sharing_a_table_name(pg_conn: object) -> None:
    rows = run_mocked(
        "SELECT x, y, a.orders.k AS ka FROM a.orders JOIN b.orders ON true",
        mocks={"a.orders": [{"x": 1, "k": 1}], "b.orders": [{"y": 2}]},
        source_dialect="postgres",
        connection=pg_conn,
    )
    assert rows == [{"x": 1, "y": 2, "ka": 1}]
