"""End-to-end checks against a real Postgres (Docker, via testcontainers).

Marked `postgres`; deselect with `-m "not postgres"`. Skipped when Docker is
not reachable. On Docker Desktop for macOS, testcontainers' reaper container
may fail to mount the Docker socket; run with `TESTCONTAINERS_RYUK_DISABLED=true`.
"""

from __future__ import annotations

import math
from collections.abc import Iterator

import pytest

from querytest import SqlglotType, run_mocked

pytestmark = pytest.mark.postgres


@pytest.fixture(scope="module")
def pg_conn() -> Iterator[object]:
    psycopg = pytest.importorskip("psycopg")
    postgres = pytest.importorskip("testcontainers.postgres")
    try:
        container = postgres.PostgresContainer("postgres:16-alpine").start()
    except Exception as exc:  # Docker not running or image unavailable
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
        schemas={"t": {"x": SqlglotType.DOUBLE}},
        source_dialect="postgres",
        connection=pg_conn,
    )
    xs = [r["x"] for r in rows]
    assert math.isnan(xs[0])
    assert xs[1:] == [math.inf, -math.inf]
