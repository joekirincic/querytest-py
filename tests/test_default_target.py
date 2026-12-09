"""`target_dialect` defaults to the engine querytest knows the SQL will meet.

With no `connection`, `run_mocked` runs on an in-memory DuckDB database, so a
query in another dialect is translated to DuckDB (#25). `render_mocked`,
`RewritePlan.to_sql` and `run_mocked` with the caller's connection don't know
the engine, so they keep rendering in `source_dialect`.
"""

from __future__ import annotations

import contextlib
import gc
import sqlite3
import sys
import warnings
from collections.abc import Iterator

import duckdb
import pytest

from querytest import (
    DialectMismatchError,
    QuerytestError,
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


# --- No connection: translate to DuckDB -------------------------------------


def test_issue_reproduction_postgres_integer_division(no_warnings: None) -> None:
    # Postgres integer division: 7 / 2 = 3. Untranslated, DuckDB gave 3.5.
    rows = run_mocked(
        DIV_SQL, DIV_MOCKS, "postgres", strict=True, strict_translation=True
    )

    assert rows == [{"q": 3}]


def test_default_matches_explicit_duckdb_target() -> None:
    default = run_mocked(DIV_SQL, DIV_MOCKS, "postgres")
    explicit = run_mocked(DIV_SQL, DIV_MOCKS, "postgres", target_dialect="duckdb")

    assert default == explicit == [{"q": 3}]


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


def test_strict_translation_applies_on_the_default_path() -> None:
    with pytest.raises(UnfaithfulTranslationError, match="duckdb"):
        run_mocked(GAP_SQL, GAP_MOCKS, "snowflake", strict_translation=True)


def test_duckdb_source_is_unchanged(no_warnings: None) -> None:
    # DuckDB's own `/` is float division: nothing is translated.
    assert run_mocked(DIV_SQL, DIV_MOCKS, "duckdb") == [{"q": 3.5}]


def test_duckdb_source_with_settings_is_not_translated() -> None:
    source = "duckdb, normalization_strategy = case_sensitive"

    assert run_mocked(DIV_SQL, DIV_MOCKS, source) == [{"q": 3.5}]


# --- No connection: gaps are announced ---------------------------------------


def test_default_translation_with_gaps_warns() -> None:
    with pytest.warns(TranslationGapWarning) as caught:
        run_mocked(GAP_SQL, GAP_MOCKS, "snowflake")

    assert len(caught) == 1
    warning = caught[0]
    message = str(warning.message)
    assert "RANDOM" in message
    assert "snowflake" in message
    assert "strict_translation=True" in message
    # Attributed to the caller's line, not to querytest's own code.
    assert warning.filename == __file__


def test_explicit_duckdb_target_does_not_warn(no_warnings: None) -> None:
    # Naming the target says the translation is intended: the gaps are
    # reported by translation_gaps / strict_translation, as before.
    run_mocked(GAP_SQL, GAP_MOCKS, "snowflake", target_dialect="duckdb")


def test_default_translation_without_gaps_does_not_warn(no_warnings: None) -> None:
    run_mocked(DIV_SQL, DIV_MOCKS, "postgres")


def test_translation_gap_warning_is_a_user_warning() -> None:
    assert issubclass(TranslationGapWarning, UserWarning)
    assert not issubclass(TranslationGapWarning, QuerytestError)


# --- No connection: a non-DuckDB target is refused ---------------------------


def test_no_connection_with_non_duckdb_target_raises() -> None:
    with pytest.raises(DialectMismatchError) as excinfo:
        run_mocked(DIV_SQL, DIV_MOCKS, "postgres", target_dialect="postgres")

    message = str(excinfo.value)
    assert "'postgres'" in message
    assert "connection=" in message
    assert "DuckDB" in message


def test_dialect_mismatch_error_is_a_value_error() -> None:
    assert issubclass(DialectMismatchError, QuerytestError)
    assert issubclass(DialectMismatchError, ValueError)


def test_no_connection_with_duckdb_target_and_settings_is_allowed() -> None:
    rows = run_mocked(
        DIV_SQL,
        DIV_MOCKS,
        "postgres",
        target_dialect="duckdb, normalization_strategy = case_sensitive",
    )

    assert rows == [{"q": 3}]


def test_mismatch_is_raised_before_duckdb_is_needed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "duckdb", None)

    with pytest.raises(DialectMismatchError):
        run_mocked(DIV_SQL, DIV_MOCKS, "postgres", target_dialect="postgres")


# --- The caller's connection: the caller owns the dialect --------------------


def test_duckdb_connection_with_foreign_source_and_no_target_raises() -> None:
    conn = duckdb.connect(":memory:")

    with pytest.raises(DialectMismatchError, match="target_dialect='duckdb'"):
        run_mocked(DIV_SQL, DIV_MOCKS, "postgres", connection=conn)


def test_duckdb_connection_with_duckdb_target_translates() -> None:
    conn = duckdb.connect(":memory:")

    rows = run_mocked(
        DIV_SQL, DIV_MOCKS, "postgres", target_dialect="duckdb", connection=conn
    )

    assert rows == [{"q": 3}]


def test_duckdb_connection_with_explicit_foreign_target_is_honoured() -> None:
    # The escape hatch: running another dialect's SQL on DuckDB untranslated
    # is possible, but only by asking for it with a connection you own.
    conn = duckdb.connect(":memory:")

    rows = run_mocked(
        DIV_SQL, DIV_MOCKS, "postgres", target_dialect="postgres", connection=conn
    )

    assert rows == [{"q": 3.5}]


def test_duckdb_connection_with_duckdb_source_needs_no_target() -> None:
    conn = duckdb.connect(":memory:")

    assert run_mocked(DIV_SQL, DIV_MOCKS, "duckdb", connection=conn) == [{"q": 3.5}]


def test_other_connection_keeps_the_source_dialect(no_warnings: None) -> None:
    # Not a DuckDB connection: querytest doesn't know the engine, so nothing
    # is translated and nothing is refused.
    with contextlib.closing(sqlite3.connect(":memory:")) as conn:
        rows = run_mocked(
            "SELECT a FROM t", {"t": [{"a": 1}]}, "postgres", connection=conn
        )

    assert rows == [{"a": 1}]


def test_other_connection_without_duckdb_installed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "duckdb", None)

    with contextlib.closing(sqlite3.connect(":memory:")) as conn:
        rows = run_mocked(
            "SELECT a FROM t", {"t": [{"a": 1}]}, "postgres", connection=conn
        )

    assert rows == [{"a": 1}]


# --- No engine: render_mocked and to_sql keep the source dialect -------------


def test_render_mocked_defaults_to_the_source_dialect() -> None:
    default = render_mocked(DIV_SQL, DIV_MOCKS, "postgres")

    assert default == render_mocked(
        DIV_SQL, DIV_MOCKS, "postgres", target_dialect="postgres"
    )
    assert default != render_mocked(
        DIV_SQL, DIV_MOCKS, "postgres", target_dialect="duckdb"
    )


def test_to_sql_defaults_to_the_source_dialect() -> None:
    plan = analyze(DIV_SQL, DIV_MOCKS, "postgres")

    assert plan.to_sql() == plan.to_sql("postgres")
    assert plan.translation_gaps() == frozenset()
