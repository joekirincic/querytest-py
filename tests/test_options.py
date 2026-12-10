"""Project-wide defaults (#46): `querytest.options`, the Python form of the R
package's ``querytest.*`` options."""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Iterator

import duckdb
import pytest

import querytest
from querytest import (
    InvalidArgumentError,
    UnfaithfulTranslationError,
    UnmockedTableError,
    analyze,
    render_mocked,
    run_mocked,
)

SQL = "SELECT a / b AS q FROM t"
MOCKS = {"t": [{"a": 7, "b": 2}]}
DEAD = {"t": [{"a": 7, "b": 2}], "typo": [{"x": 1}]}
GAP_SQL = "SELECT RANDOM(42) AS r FROM t"


@pytest.fixture(autouse=True)
def restore_options() -> Iterator[None]:
    # Options are process-wide: put every one back after each test.
    with querytest.options():
        yield


# --- Setting and restoring ---------------------------------------------------


def test_built_in_defaults() -> None:
    assert querytest.options() == {
        "source_dialect": None,
        "strict": True,
        "strict_translation": False,
        "connection": None,
    }


def test_setting_returns_the_previous_values() -> None:
    previous = querytest.options(source_dialect="postgres", strict=False)

    assert previous == {"source_dialect": None, "strict": True}
    assert querytest.options()["source_dialect"] == "postgres"

    querytest.options(**previous)
    assert querytest.options()["source_dialect"] is None
    assert querytest.options()["strict"] is True


def test_as_a_context_manager() -> None:
    with querytest.options(source_dialect="postgres"):
        assert querytest.options()["source_dialect"] == "postgres"
    assert querytest.options()["source_dialect"] is None


def test_the_context_manager_restores_after_an_error() -> None:
    with pytest.raises(RuntimeError):
        with querytest.options(strict=False):
            raise RuntimeError
    assert querytest.options()["strict"] is True


def test_none_resets_to_the_built_in_default() -> None:
    querytest.options(strict=False)
    querytest.options(strict=None)

    assert querytest.options()["strict"] is True


def test_an_unknown_option_suggests_the_name() -> None:
    with pytest.raises(InvalidArgumentError, match="Did you mean `strict`") as e:
        querytest.options(stict=False)

    assert e.value.argument == "stict"


@pytest.mark.parametrize(
    ("setting", "match"),
    [
        ({"source_dialect": "pg"}, 'Did you mean "postgres"'),
        ({"strict": "yes"}, "must be True, False or None"),
        ({"strict_translation": 1}, "must be True, False or None"),
        ({"connection": duckdb.connect}, None),  # callable: fine
        ({"connection": "duckdb"}, "must be a function of no arguments"),
    ],
)
def test_values_are_checked_when_set(setting: dict, match: str | None) -> None:
    if match is None:
        querytest.options(**setting)
        return
    with pytest.raises(InvalidArgumentError, match=match):
        querytest.options(**setting)
    # A refused setting leaves the options as they were.
    assert querytest.options() == {
        "source_dialect": None,
        "strict": True,
        "strict_translation": False,
        "connection": None,
    }


# --- source_dialect ---------------------------------------------------------------


def test_source_dialect_is_required_when_unset() -> None:
    with pytest.raises(InvalidArgumentError) as excinfo:
        run_mocked(SQL, MOCKS)

    assert str(excinfo.value) == (
        "`source_dialect` is required: pass the dialect the SQL is written in, "
        "or set it once for the project with "
        '`querytest.options(source_dialect="postgres")`.'
    )
    assert excinfo.value.argument == "source_dialect"


def test_the_option_supplies_source_dialect() -> None:
    querytest.options(source_dialect="postgres")

    # Postgres integer division, translated for DuckDB.
    assert run_mocked(SQL, MOCKS) == [{"q": 3}]
    assert analyze(SQL, MOCKS).to_sql() == analyze(SQL, MOCKS, "postgres").to_sql()
    assert render_mocked(SQL, MOCKS) == render_mocked(SQL, MOCKS, "postgres")


def test_the_option_works_with_params() -> None:
    # `params` (#61) and an option-supplied dialect on one call.
    querytest.options(source_dialect="postgres")

    rows = run_mocked(
        "SELECT id FROM orders WHERE customer_id = %(customer_id)s",
        {"orders": [{"id": 1, "customer_id": 7}, {"id": 2, "customer_id": 8}]},
        params={"customer_id": 7},
    )

    assert rows == [{"id": 1}]


def test_an_argument_wins_over_the_option() -> None:
    querytest.options(source_dialect="postgres")

    assert run_mocked(SQL, MOCKS, "duckdb") == [{"q": 3.5}]


# --- strict and strict_translation ------------------------------------------------


@pytest.mark.parametrize("fn", [render_mocked, run_mocked])
def test_the_strict_option(fn) -> None:
    with pytest.raises(UnmockedTableError):
        fn(SQL, DEAD, "duckdb")

    querytest.options(strict=False)
    fn(SQL, DEAD, "duckdb")  # allowed now

    with pytest.raises(UnmockedTableError):
        fn(SQL, DEAD, "duckdb", strict=True)  # the argument wins


def test_the_strict_translation_option() -> None:
    mocks = {"t": [{"a": 1}]}
    with pytest.warns(querytest.TranslationGapWarning):
        run_mocked(GAP_SQL, mocks, "snowflake")

    querytest.options(strict_translation=True)
    with pytest.raises(UnfaithfulTranslationError):
        run_mocked(GAP_SQL, mocks, "snowflake")

    with pytest.warns(querytest.TranslationGapWarning):
        run_mocked(GAP_SQL, mocks, "snowflake", strict_translation=False)


# --- connection ----------------------------------------------------------------------


def test_the_connection_factory_opens_the_default_database() -> None:
    made: list[duckdb.DuckDBPyConnection] = []

    def factory() -> duckdb.DuckDBPyConnection:
        conn = duckdb.connect()
        conn.execute("SET VARIABLE answer = 42")
        made.append(conn)
        return conn

    querytest.options(connection=factory)
    rows = run_mocked("SELECT getvariable('answer') AS v FROM t", MOCKS, "duckdb")

    assert rows == [{"v": 42}]
    assert len(made) == 1
    # Called once per call, and closed afterwards.
    with pytest.raises(duckdb.ConnectionException):
        made[0].execute("SELECT 1")


def test_the_factory_must_return_a_duckdb_connection() -> None:
    opened: list[sqlite3.Connection] = []

    def factory() -> sqlite3.Connection:
        opened.append(sqlite3.connect(":memory:"))
        return opened[0]

    querytest.options(connection=factory)
    with pytest.raises(InvalidArgumentError, match="must return a DuckDB connection"):
        run_mocked(SQL, MOCKS, "duckdb")

    # The wrong connection was closed, not leaked.
    with pytest.raises(sqlite3.ProgrammingError):
        opened[0].execute("SELECT 1")


def test_a_connection_you_pass_ignores_the_factory() -> None:
    querytest.options(connection=lambda: pytest.fail("factory called"))

    with contextlib.closing(sqlite3.connect(":memory:")) as conn:
        assert run_mocked(
            "SELECT a FROM t", {"t": [{"a": 1}]}, "sqlite", connection=conn
        ) == [{"a": 1}]
        # ...and it is not closed for you.
        assert conn.execute("SELECT 1").fetchall() == [(1,)]


def test_the_default_database_is_closed_after_each_call() -> None:
    # Two calls, two fresh databases: nothing carries over.
    assert run_mocked("SELECT a FROM t", {"t": [{"a": 1}]}, "duckdb") == [{"a": 1}]
    assert run_mocked("SELECT a FROM t", {"t": [{"a": 2}]}, "duckdb") == [{"a": 2}]
