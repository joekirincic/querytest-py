"""The database rejecting the rewritten query raises `ExecutionError`, which
carries the SQL (#33), with the R package's name translation and hints."""

from __future__ import annotations

import contextlib
import logging
import pickle
import sqlite3

import duckdb
import pytest

from querytest import (
    ExecutionError,
    QuerytestError,
    mock_table,
    render_mocked,
    run_mocked,
)
from querytest._execution import ExecutionInfo, hints, translate_mock_names


def _info(
    mock_columns: dict[str, list[str]] | None = None,
    passthrough: list[str] | None = None,
) -> ExecutionInfo:
    return ExecutionInfo(
        mock_columns={"t": ["a"]} if mock_columns is None else mock_columns,
        passthrough=[] if passthrough is None else passthrough,
        source_dialect="postgres",
        target_dialect="duckdb",
    )


# --- The error ----------------------------------------------------------------


def test_an_engine_error_carries_the_sql() -> None:
    sql = "SELECT nosuchfn(a) FROM t"
    mocks = {"t": [{"a": 1}]}

    with pytest.raises(ExecutionError) as excinfo:
        run_mocked(sql, mocks, "duckdb")

    error = excinfo.value
    assert isinstance(error, QuerytestError)
    assert error.sql == render_mocked(sql, mocks, "duckdb")
    assert isinstance(error.__cause__, duckdb.Error)
    # The SQL shows in tracebacks and pytest failures, as a note.
    assert error.__notes__ == [f"The rewritten SQL:\n{error.sql}"]


def test_the_message_names_tables_not_mock_ctes() -> None:
    with pytest.raises(ExecutionError) as excinfo:
        run_mocked("SELECT nosuchfn(a) FROM t", {"t": [{"a": 1}]}, "duckdb")

    message = str(excinfo.value)
    assert message.startswith("The database could not run the rewritten query:\n")
    assert message.endswith("\nThe rewritten SQL is in the error's `sql` attribute.")
    assert "__qt_mock__" not in message
    assert "__qt_mock__t" in str(excinfo.value.__cause__)


def test_the_sql_is_the_translated_sql() -> None:
    with pytest.raises(ExecutionError) as excinfo:
        run_mocked("SELECT a::TEXT, nosuchfn(a) FROM t", {"t": [{"a": 1}]}, "postgres")

    assert "CAST(a AS TEXT)" in str(excinfo.value.sql)


def test_the_partial_types_case_from_32() -> None:
    # An empty mock takes its columns from `types`; the query reads one
    # `types` lacks.
    with pytest.raises(ExecutionError) as excinfo:
        run_mocked(
            "SELECT amount_cents FROM t",
            {"t": mock_table([], types={"id": "INT"})},
            "duckdb",
        )

    assert excinfo.value.hint == (
        "No mock has a column `amount_cents`. If the query reads it from a "
        "mocked table, add it to that mock. Mocked: `t` (`id`).",
    )
    assert "\nHint: No mock has a column `amount_cents`." in str(excinfo.value)


def test_unknown_function_hint_names_both_dialects() -> None:
    with pytest.raises(ExecutionError) as excinfo:
        run_mocked("SELECT nosuchfn(a) FROM t", {"t": [{"a": 1}]}, "postgres")

    [hint] = excinfo.value.hint
    assert hint.startswith("`nosuchfn` is not a function in the database")
    assert 'received it as "duckdb" SQL' in hint
    assert 'really written in "postgres"' in hint


def test_conversion_hint() -> None:
    with pytest.raises(ExecutionError) as excinfo:
        run_mocked("SELECT CAST(a AS INT) AS b FROM t", {"t": [{"a": "x"}]}, "duckdb")

    [hint] = excinfo.value.hint
    assert hint.startswith("A value could not be converted to another type.")


def test_a_passthrough_table_missing_from_the_connection() -> None:
    with contextlib.closing(sqlite3.connect(":memory:")) as conn:
        with pytest.raises(ExecutionError) as excinfo:
            run_mocked(
                "SELECT * FROM t JOIN u ON t.a = u.a",
                {"t": [{"a": 1}]},
                "sqlite",
                connection=conn,
            )

    assert excinfo.value.hint == (
        "`u` is a passthrough table (no mock matched it), so it was read from "
        "`connection`, which has no such table. Mock it, or check its name.",
    )
    assert isinstance(excinfo.value.__cause__, sqlite3.OperationalError)


def test_sqlite_missing_column_hint() -> None:
    with contextlib.closing(sqlite3.connect(":memory:")) as conn:
        with pytest.raises(ExecutionError) as excinfo:
            run_mocked("SELECT b FROM t", {"t": [{"a": 1}]}, "sqlite", connection=conn)

    [hint] = excinfo.value.hint
    assert hint.startswith("No mock has a column `b`.")


def test_no_hint_when_querytest_cannot_be_sure() -> None:
    with pytest.raises(ExecutionError) as excinfo:
        run_mocked("SELECT 1/0 AS x, ERROR('boom') AS y", {}, "duckdb")

    assert excinfo.value.hint == ()
    assert "Hint:" not in str(excinfo.value)


def test_opening_the_default_connection_is_not_an_execution_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys

    monkeypatch.setitem(sys.modules, "duckdb", None)

    with pytest.raises(ModuleNotFoundError):
        run_mocked("SELECT 1 AS a", {}, "duckdb")


def test_execution_error_pickles() -> None:
    error = ExecutionError("m", sql="SELECT 1", hint=("h",))
    copy = pickle.loads(pickle.dumps(error))

    assert (type(copy), str(copy), copy.sql, copy.hint) == (
        ExecutionError,
        "m",
        "SELECT 1",
        ("h",),
    )


# --- The DEBUG log --------------------------------------------------------------


def test_the_sql_is_logged_at_debug(caplog: pytest.LogCaptureFixture) -> None:
    sql = "SELECT a FROM t"
    mocks = {"t": [{"a": 1}]}

    with caplog.at_level(logging.DEBUG, logger="querytest"):
        assert run_mocked(sql, mocks, "postgres") == [{"a": 1}]

    [record] = [r for r in caplog.records if r.name == "querytest"]
    assert record.levelno == logging.DEBUG
    assert record.getMessage() == (
        "run_mocked SQL (duckdb):\n" + analyze_to_duckdb(sql, mocks)
    )


def analyze_to_duckdb(sql: str, mocks: dict) -> str:
    from querytest import analyze

    return analyze(sql, mocks, "postgres").to_sql("duckdb")


def test_nothing_is_logged_above_debug(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="querytest"):
        run_mocked("SELECT 1 AS a", {}, "duckdb")

    assert [r for r in caplog.records if r.name == "querytest"] == []


# --- The rules, directly ----------------------------------------------------------


def test_mock_names_are_translated_back() -> None:
    message = 'column "x" not found in __qt_mock__analytics__orders AS o'

    assert translate_mock_names(message, ["analytics.orders"]) == (
        'column "x" not found in analytics.orders AS o'
    )


def test_a_suffixed_mock_name_is_translated_to_its_table() -> None:
    assert translate_mock_names("in __qt_mock__a_2", ["a"]) == "in a"


def test_an_unknown_mock_name_is_decoded_by_the_rule() -> None:
    assert translate_mock_names("in __qt_mock__x__y", ["a"]) == "in x.y"


def test_a_longer_name_is_not_mangled_by_a_shorter_one() -> None:
    message = "__qt_mock__ab and __qt_mock__a"

    assert translate_mock_names(message, ["a", "ab"]) == "ab and a"


def test_missing_column_hint_needs_a_column_no_mock_has() -> None:
    message = 'Referenced column "A" not found'

    assert hints(message, _info(mock_columns={"t": ["a"]})) == ()
    assert hints(message, _info(mock_columns={})) == ()
    assert len(hints(message, _info(mock_columns={"t": ["b"]}))) == 1


def test_missing_table_hint_needs_a_passthrough_table() -> None:
    message = "Catalog Error: Table with name u does not exist!"

    assert hints(message, _info(passthrough=[])) == ()
    assert len(hints(message, _info(passthrough=["u"]))) == 1
    assert len(hints(message, _info(passthrough=["s.u"]))) == 1


@pytest.mark.parametrize(
    "message",
    [
        'relation "u" does not exist',  # Postgres
        "no such table: u",  # SQLite
        "Table with name u does not exist!",  # DuckDB
    ],
)
def test_missing_table_wordings(message: str) -> None:
    assert len(hints(message, _info(passthrough=["u"]))) == 1
