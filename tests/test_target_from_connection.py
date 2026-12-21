"""`run_mocked` renders in the dialect of the database it runs on (#25).

The connection decides: no `connection` (an in-memory DuckDB database) or a
DuckDB connection renders for DuckDB, a `sqlite3.Connection` for SQLite, and
any other connection is taken to speak `source_dialect`. `render_mocked` only
renders in `source_dialect`; `RewritePlan.to_sql(dialect)` is the one place to
ask for another dialect.
"""

from __future__ import annotations

import contextlib
import gc
import inspect
import sqlite3
import sys
import warnings
from collections.abc import Iterator
from typing import Any

import duckdb
import pytest

from querytest import (
    QuerytestError,
    RewritePlan,
    TranslationGapWarning,
    UnfaithfulTranslationError,
    analyze,
    render_mocked,
    run_mocked,
)

DIV_SQL = "SELECT a / b AS q FROM t"
DIV_MOCKS = {"t": [{"a": 7, "b": 2}]}

NULLS_SQL = "SELECT x FROM t ORDER BY x"
NULLS_MOCKS = {"t": [{"x": 1}, {"x": None}, {"x": 2}]}

# sqlglot reports a seeded RANDOM as untranslatable to DuckDB.
GAP_SQL = "SELECT RANDOM(42) AS r FROM t"
GAP_MOCKS = {"t": [{"a": 1}]}
DUCKDB_GAP = "RANDOM with seed is not supported in DuckDB"

# ...and BigQuery's IGNORE NULLS as untranslatable to SQLite.
SQLITE_GAP_SQL = "SELECT FIRST_VALUE(a IGNORE NULLS) OVER (ORDER BY b) AS r FROM t"
SQLITE_GAP_MOCKS = {"t": [{"a": None, "b": 1}, {"a": 5, "b": 2}]}
SQLITE_GAP = "SQLite does not support IGNORE NULLS."

DUCKDB_SETTINGS = "duckdb, normalization_strategy = case_sensitive"


@contextlib.contextmanager
def _fail_on_warnings() -> Iterator[None]:
    """Fail if the block warns, except with a ResourceWarning.

    A ResourceWarning comes from the finalizer of an object some other test
    left behind (an unclosed sqlite3 connection, say) that the garbage
    collector happened to reach inside the block. querytest never raises one.
    Recording rather than raising matters too: a warning turned into an error
    inside a finalizer becomes an "unraisable exception", which pytest reports
    as a warning of its own, outside this filter's control.
    """
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        yield
    raised = [w for w in caught if not issubclass(w.category, ResourceWarning)]
    assert not raised, [f"{w.category.__name__}: {w.message}" for w in raised]


@pytest.fixture
def no_warnings() -> Iterator[None]:
    with _fail_on_warnings():
        yield


@pytest.fixture
def sqlite_conn() -> Iterator[sqlite3.Connection]:
    with contextlib.closing(sqlite3.connect(":memory:")) as conn:
        yield conn


@pytest.fixture
def duckdb_conn() -> Iterator[duckdb.DuckDBPyConnection]:
    conn = duckdb.connect(":memory:")
    try:
        yield conn
    finally:
        conn.close()


class RecordingConnection:
    """A DB-API connection querytest can't identify: it runs on SQLite, but
    is not a `sqlite3.Connection`. Records the SQL it is given."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self.executed: list[str] = []

    def cursor(self) -> Any:
        outer = self
        cursor = self._conn.cursor()

        class Cursor:
            def execute(self, sql: str) -> None:
                outer.executed.append(sql)
                cursor.execute(sql)

            @property
            def description(self) -> Any:
                return cursor.description

            def fetchall(self) -> list[Any]:
                return cursor.fetchall()

        return Cursor()


def test_no_warnings_ignores_garbage_from_other_tests() -> None:
    # CI on #42: an unclosed sqlite3 connection from another test was
    # collected inside a `no_warnings` test (Python 3.13+ warns on it).
    gc.disable()
    try:
        conn = sqlite3.connect(":memory:")
        cycle: list[object] = [conn]
        cycle.append(cycle)
        del conn, cycle
        with _fail_on_warnings():
            gc.collect()
    finally:
        gc.enable()


def test_no_warnings_still_fails_on_querytest_warnings() -> None:
    with pytest.raises(AssertionError, match="TranslationGapWarning"):
        with _fail_on_warnings():
            run_mocked(GAP_SQL, GAP_MOCKS, "snowflake")


# --- No connection: DuckDB ---------------------------------------------------


def test_issue_reproduction_postgres_integer_division(no_warnings: None) -> None:
    # Postgres integer division: 7 / 2 = 3. Untranslated, DuckDB gave 3.5.
    rows = run_mocked(
        DIV_SQL, DIV_MOCKS, "postgres", strict=True, strict_translation=True
    )

    assert rows == [{"q": 3}]


def test_bigquery_null_ordering(no_warnings: None) -> None:
    # BigQuery sorts NULL first in ascending order; DuckDB's own default puts
    # it last.
    rows = run_mocked(NULLS_SQL, NULLS_MOCKS, "bigquery")

    assert rows == [{"x": None}, {"x": 1}, {"x": 2}]


def test_snowflake_null_ordering(no_warnings: None) -> None:
    # Snowflake sorts NULL last ascending and first descending.
    sql = "SELECT x FROM t ORDER BY x DESC"

    assert run_mocked(sql, NULLS_MOCKS, "snowflake") == [
        {"x": None},
        {"x": 2},
        {"x": 1},
    ]


def test_strict_translation_applies_without_a_connection() -> None:
    with pytest.raises(UnfaithfulTranslationError, match="faithful to duckdb"):
        run_mocked(GAP_SQL, GAP_MOCKS, "snowflake", strict_translation=True)


def test_duckdb_source_is_not_translated(no_warnings: None) -> None:
    # DuckDB's own `/` is float division.
    assert run_mocked(DIV_SQL, DIV_MOCKS, "duckdb") == [{"q": 3.5}]


@pytest.fixture
def rendered_in(monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    """The dialect each `RewritePlan.to_sql` call renders in."""
    targets: list[str | None] = []
    real = RewritePlan.to_sql

    def spy(self: RewritePlan, target_dialect: str | None = None, *a, **kw) -> str:
        targets.append(target_dialect)
        return real(self, target_dialect, *a, **kw)

    monkeypatch.setattr(RewritePlan, "to_sql", spy)
    return targets


def test_duckdb_source_keeps_its_settings(
    rendered_in: list[str | None], duckdb_conn: duckdb.DuckDBPyConnection
) -> None:
    # The source's own dialect string, settings included, not plain "duckdb".
    run_mocked(DIV_SQL, DIV_MOCKS, DUCKDB_SETTINGS)
    run_mocked(DIV_SQL, DIV_MOCKS, DUCKDB_SETTINGS, connection=duckdb_conn)

    assert rendered_in == [DUCKDB_SETTINGS, DUCKDB_SETTINGS]


# --- A DuckDB connection: DuckDB ---------------------------------------------


def test_duckdb_connection_translates(
    no_warnings: None, duckdb_conn: duckdb.DuckDBPyConnection
) -> None:
    rows = run_mocked(DIV_SQL, DIV_MOCKS, "postgres", connection=duckdb_conn)

    assert rows == [{"q": 3}]


def test_duckdb_connection_with_duckdb_source(
    duckdb_conn: duckdb.DuckDBPyConnection,
) -> None:
    rows = run_mocked(DIV_SQL, DIV_MOCKS, "duckdb", connection=duckdb_conn)

    assert rows == [{"q": 3.5}]


# --- A SQLite connection: SQLite ---------------------------------------------


def test_sqlite_connection_translates(
    no_warnings: None, sqlite_conn: sqlite3.Connection
) -> None:
    # Postgres sorts NULL last ascending; SQLite's own default puts it first.
    rows = run_mocked(NULLS_SQL, NULLS_MOCKS, "postgres", connection=sqlite_conn)

    assert rows == [{"x": 1}, {"x": 2}, {"x": None}]


def test_sqlite_connection_with_sqlite_source(
    no_warnings: None, sqlite_conn: sqlite3.Connection
) -> None:
    rows = run_mocked(NULLS_SQL, NULLS_MOCKS, "sqlite", connection=sqlite_conn)

    assert rows == [{"x": None}, {"x": 1}, {"x": 2}]


def test_strict_translation_applies_on_a_sqlite_connection(
    sqlite_conn: sqlite3.Connection,
) -> None:
    with pytest.raises(UnfaithfulTranslationError, match="faithful to sqlite"):
        run_mocked(
            SQLITE_GAP_SQL,
            SQLITE_GAP_MOCKS,
            "bigquery",
            strict_translation=True,
            connection=sqlite_conn,
        )


# --- Any other connection: the source dialect --------------------------------


def test_other_connection_is_taken_to_speak_the_source_dialect(
    no_warnings: None, sqlite_conn: sqlite3.Connection
) -> None:
    conn = RecordingConnection(sqlite_conn)

    rows = run_mocked(NULLS_SQL, NULLS_MOCKS, "postgres", connection=conn)

    assert conn.executed == [render_mocked(NULLS_SQL, NULLS_MOCKS, "postgres")]
    # Nothing translated: SQLite's own NULL ordering, not Postgres's.
    assert rows == [{"x": None}, {"x": 1}, {"x": 2}]


def test_other_connection_without_duckdb_installed(
    monkeypatch: pytest.MonkeyPatch, sqlite_conn: sqlite3.Connection
) -> None:
    monkeypatch.setitem(sys.modules, "duckdb", None)
    conn = RecordingConnection(sqlite_conn)

    assert run_mocked("SELECT 1 AS a", {}, "postgres", connection=conn) == [{"a": 1}]


# --- Translation gaps are announced ------------------------------------------


def test_translation_with_gaps_warns() -> None:
    with pytest.warns(TranslationGapWarning) as caught:
        run_mocked(GAP_SQL, GAP_MOCKS, "snowflake")

    [warning] = [w for w in caught if w.category is TranslationGapWarning]
    message = str(warning.message)
    assert DUCKDB_GAP in message
    assert "from snowflake to duckdb" in message
    assert "in-memory DuckDB" in message
    assert "strict_translation=True" in message
    assert "connection=" in message
    # Attributed to the caller's line, not to querytest's own code.
    assert warning.filename == __file__


def test_translation_with_gaps_warns_on_a_duckdb_connection(
    duckdb_conn: duckdb.DuckDBPyConnection,
) -> None:
    with pytest.warns(TranslationGapWarning, match="your DuckDB connection"):
        run_mocked(GAP_SQL, GAP_MOCKS, "snowflake", connection=duckdb_conn)


def test_translation_with_gaps_warns_on_a_sqlite_connection(
    sqlite_conn: sqlite3.Connection,
) -> None:
    with pytest.warns(TranslationGapWarning) as caught:
        rows = run_mocked(
            SQLITE_GAP_SQL, SQLITE_GAP_MOCKS, "bigquery", connection=sqlite_conn
        )

    [warning] = [w for w in caught if w.category is TranslationGapWarning]
    assert SQLITE_GAP in str(warning.message)
    assert "your SQLite connection" in str(warning.message)
    # The query still ran, and lost its meaning as warned: BigQuery skips the
    # NULL and gives 5 for both rows.
    assert [row["r"] for row in rows] == [None, None]


def test_translation_without_gaps_does_not_warn(no_warnings: None) -> None:
    run_mocked(DIV_SQL, DIV_MOCKS, "postgres")


def test_strict_translation_raises_instead_of_warning(no_warnings: None) -> None:
    with pytest.raises(UnfaithfulTranslationError):
        run_mocked(GAP_SQL, GAP_MOCKS, "snowflake", strict_translation=True)


def test_no_translation_no_warning(
    no_warnings: None, sqlite_conn: sqlite3.Connection
) -> None:
    # Snowflake SQL on a connection querytest can't identify: nothing is
    # translated, so nothing can have been lost in translation.
    conn = RecordingConnection(sqlite_conn)

    run_mocked("SELECT 1 AS r", {}, "snowflake", connection=conn)


def test_translation_gap_warning_is_a_user_warning() -> None:
    assert issubclass(TranslationGapWarning, UserWarning)
    assert not issubclass(TranslationGapWarning, QuerytestError)


# --- No caller-facing target -------------------------------------------------


@pytest.mark.parametrize("fn", [render_mocked, run_mocked])
def test_target_dialect_is_gone(fn: Any) -> None:
    assert "target_dialect" not in inspect.signature(fn).parameters
    with pytest.raises(TypeError, match="target_dialect"):
        fn(DIV_SQL, DIV_MOCKS, "postgres", target_dialect="duckdb")


@pytest.mark.parametrize("fn", [render_mocked, run_mocked])
def test_a_positional_target_fails_loudly(fn: Any) -> None:
    # Every argument after source_dialect is keyword-only, so a 0.2.0 call
    # that passed the target positionally lands in no other parameter.
    with pytest.raises(TypeError, match="positional"):
        fn(DIV_SQL, DIV_MOCKS, "postgres", "duckdb")


def test_render_mocked_has_no_strict_translation() -> None:
    # Rendering in the source dialect translates nothing, so it could never
    # find a translation gap.
    assert "strict_translation" not in inspect.signature(render_mocked).parameters


def test_render_mocked_renders_in_the_source_dialect() -> None:
    plan = analyze(DIV_SQL, DIV_MOCKS, "postgres")

    assert render_mocked(DIV_SQL, DIV_MOCKS, "postgres") == plan.to_sql()
    assert plan.to_sql() == plan.to_sql("postgres")
    assert "//" not in plan.to_sql()


def test_to_sql_is_how_to_ask_for_another_dialect(
    duckdb_conn: duckdb.DuckDBPyConnection,
) -> None:
    sql = analyze(DIV_SQL, DIV_MOCKS, "postgres").to_sql("duckdb")

    assert duckdb_conn.execute(sql).fetchall() == [(3,)]
