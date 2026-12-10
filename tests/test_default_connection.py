from __future__ import annotations

import contextlib
import sqlite3
import sys

import pytest

from querytest import analyze, render_mocked, run_mocked

SQL = "SELECT a FROM t"
MOCKS = {"t": [{"a": 1}]}


@pytest.fixture
def no_duckdb(monkeypatch: pytest.MonkeyPatch) -> None:
    # duckdb is the optional `querytest[duckdb]` extra. A None entry in
    # sys.modules makes `import duckdb` fail as it does when not installed.
    monkeypatch.setitem(sys.modules, "duckdb", None)


def test_default_connection_without_duckdb_names_the_fix(no_duckdb: None) -> None:
    with pytest.raises(ModuleNotFoundError) as excinfo:
        run_mocked(SQL, mocks=MOCKS, source_dialect="duckdb")

    assert excinfo.value.name == "duckdb"
    message = str(excinfo.value)
    assert "querytest[duckdb]" in message
    assert "connection=" in message


def test_rewriting_does_not_need_duckdb(no_duckdb: None) -> None:
    assert analyze(SQL, MOCKS, source_dialect="duckdb").mocked == frozenset({"t"})
    assert "SELECT 1 AS a" in render_mocked(SQL, MOCKS, source_dialect="duckdb")


def test_explicit_connection_does_not_need_duckdb(no_duckdb: None) -> None:
    with contextlib.closing(sqlite3.connect(":memory:")) as conn:
        rows = run_mocked(SQL, mocks=MOCKS, source_dialect="sqlite", connection=conn)

    assert rows == [{"a": 1}]
