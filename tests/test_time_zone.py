"""Time zones and the connection a query runs on (#26).

The default DuckDB connection must give the same rows whatever the machine's
time zone, and a caller's own DuckDB connection must keep its session
settings, including its time zone.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import duckdb
import pytest

import querytest
from querytest import run_mocked

# DuckDB fixes a process's time zone when it first opens a database, so
# setting TZ inside the test process changes nothing. Each zone runs in a fresh
# interpreter instead. The child reports the zone DuckDB itself picked up, and
# the test checks it, so a platform that ignores TZ fails loudly instead of
# passing without having tested anything. The zones are either side of UTC,
# far enough that 23:30 UTC falls on another date.
MACHINE_ZONES = ["UTC", "Asia/Tokyo", "America/Los_Angeles"]

# Runs in the child. It prints one JSON object: what DuckDB took as the
# machine's zone, and what run_mocked returned.
CHILD = r"""
import json

import duckdb

from querytest import run_mocked

def show(rows):
    return [{k: v.isoformat() if hasattr(v, "isoformat") else v
             for k, v in row.items()} for row in rows]

out = {}
zone = duckdb.connect().execute("SELECT current_setting('TimeZone')").fetchone()
out["machine_zone"] = zone[0]

# The reproduction from #26: BigQuery TIMESTAMP is DuckDB TIMESTAMPTZ.
out["bigquery"] = show(run_mocked(
    "SELECT DATE(ts) AS d, EXTRACT(HOUR FROM ts) AS h, ts FROM e",
    {"e": [{"ts": "2024-03-01 23:30:00+00"}]},
    "bigquery",
    target_dialect="duckdb",
    schemas={"e": {"ts": "TIMESTAMP"}},
))
out["postgres"] = show(run_mocked(
    "SELECT date_trunc('day', ts) AS day, ts::date AS d FROM e",
    {"e": [{"ts": "2024-03-01 23:30:00+00"}]},
    "postgres",
    target_dialect="duckdb",
    schemas={"e": {"ts": "TIMESTAMPTZ"}},
))
out["session_zone"] = run_mocked(
    "SELECT current_setting('TimeZone') AS tz FROM t", {"t": [{"a": 1}]}, "duckdb"
)[0]["tz"]

# A caller's own connection keeps the zone the caller set on it.
con = duckdb.connect()
con.execute("SET TimeZone = 'Asia/Kolkata'")
out["own_connection"] = show(run_mocked(
    "SELECT DATE(ts) AS d, EXTRACT(HOUR FROM ts) AS h, ts FROM e",
    {"e": [{"ts": "2024-03-01 23:30:00+00"}]},
    "bigquery",
    target_dialect="duckdb",
    schemas={"e": {"ts": "TIMESTAMP"}},
    connection=con,
))
print(json.dumps(out))
"""


def _run_under(zone: str) -> dict[str, Any]:
    src = str(Path(querytest.__file__).resolve().parent.parent)
    env = {**os.environ, "TZ": zone}
    env["PYTHONPATH"] = os.pathsep.join(
        p for p in [src, os.environ.get("PYTHONPATH")] if p
    )
    done = subprocess.run(
        [sys.executable, "-c", CHILD],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.fixture(scope="module", params=MACHINE_ZONES)
def under_zone(request: pytest.FixtureRequest) -> tuple[str, dict[str, Any]]:
    zone = request.param
    return zone, _run_under(zone)


def test_the_machine_zone_really_differs(
    under_zone: tuple[str, dict[str, Any]],
) -> None:
    zone, out = under_zone
    assert out["machine_zone"] == zone, (
        f"DuckDB did not take TZ={zone} as the machine's zone, so this module "
        "cannot test zone independence on this platform"
    )


def test_default_connection_session_zone_is_utc(
    under_zone: tuple[str, dict[str, Any]],
) -> None:
    _, out = under_zone
    assert out["session_zone"] == "UTC"


def test_default_connection_computes_in_utc(
    under_zone: tuple[str, dict[str, Any]],
) -> None:
    _, out = under_zone
    # Matches BigQuery, whose TIMESTAMP is UTC.
    assert out["bigquery"] == [
        {"d": "2024-03-01", "h": 23, "ts": "2024-03-01T23:30:00+00:00"}
    ]
    assert out["postgres"] == [{"day": "2024-03-01T00:00:00+00:00", "d": "2024-03-01"}]


def test_own_duckdb_connection_keeps_its_zone(
    under_zone: tuple[str, dict[str, Any]],
) -> None:
    _, out = under_zone
    # 23:30 UTC is 05:00 the next day in Kolkata (UTC+05:30).
    assert out["own_connection"] == [
        {"d": "2024-03-02", "h": 5, "ts": "2024-03-02T05:00:00+05:30"}
    ]


def test_default_connection_returns_utc_timestamps() -> None:
    [row] = run_mocked(
        "SELECT ts FROM e",
        {"e": [{"ts": "2024-03-01 23:30:00+00"}]},
        "bigquery",
        target_dialect="duckdb",
        schemas={"e": {"ts": "TIMESTAMP"}},
    )

    assert row["ts"] == dt.datetime(2024, 3, 1, 23, 30, tzinfo=dt.timezone.utc)
    assert row["ts"].utcoffset() == dt.timedelta(0)


def test_own_duckdb_connection_keeps_its_session_settings() -> None:
    con = duckdb.connect()
    con.execute("SET TimeZone = 'Asia/Kolkata'")

    rows = run_mocked(
        "SELECT current_setting('TimeZone') AS tz FROM t",
        {"t": [{"a": 1}]},
        "duckdb",
        connection=con,
    )

    assert rows == [{"tz": "Asia/Kolkata"}]
    # querytest does not change the caller's settings either.
    assert con.execute("SELECT current_setting('TimeZone')").fetchone() == (
        "Asia/Kolkata",
    )


def test_own_duckdb_connection_sees_its_temp_tables() -> None:
    # A TEMP table belongs to one DuckDB connection, so a passthrough table
    # created that way is invisible from connection.cursor().
    con = duckdb.connect()
    con.execute("CREATE TEMP TABLE dim AS SELECT 1 AS k, 'one' AS label")

    rows = run_mocked(
        "SELECT e.k, dim.label FROM e JOIN dim ON e.k = dim.k",
        {"e": [{"k": 1}]},
        "duckdb",
        connection=con,
    )

    assert rows == [{"k": 1, "label": "one"}]


class CursorOnlyConnection:
    """A DB-API connection with nothing but cursor(), like psycopg2's."""

    def __init__(self) -> None:
        self._con = sqlite3.connect(":memory:")
        self.cursors_opened = 0

    def cursor(self) -> sqlite3.Cursor:
        self.cursors_opened += 1
        return self._con.cursor()


def test_other_drivers_still_run_on_a_cursor() -> None:
    con = CursorOnlyConnection()

    rows = run_mocked("SELECT a FROM t", {"t": [{"a": 1}]}, "sqlite", connection=con)

    assert rows == [{"a": 1}]
    assert con.cursors_opened == 1
