"""The division-by-zero guard (#27) never evaluates or binds its divisor
twice: a divisor that is safe to repeat is guarded, any other is a gap."""

from __future__ import annotations

import contextlib
import sqlite3
import warnings
from typing import Any

import pytest

from querytest import (
    ExecutionError,
    TranslationGapWarning,
    UnfaithfulTranslationError,
    analyze,
    run_mocked,
)

T = {"t": [{"a": 7, "b": 2}]}
# Floats, so that the quotient is 3.5 on every engine (SQLite, like
# Postgres, divides integers as integers).
F = {"t": [{"a": 7.0, "b": 2.0}]}


def gaps(sql: str) -> frozenset[str]:
    return analyze(sql, T, "postgres").translation_gaps("duckdb")


def division_gap(sql: str) -> list[str]:
    return [g for g in gaps(sql) if g.startswith("division by ")]


# --- Parameters ------------------------------------------------------------------

POSITIONAL_AND_NAMED = [
    ("SELECT a / %s AS q FROM t", [2], 3.5),
    ("SELECT a / %(d)s AS q FROM t", {"d": 2}, 3.5),
    ("SELECT a / (b + %s) AS q FROM t", [5], 1.0),
]
# Numbered ($1) placeholders are tested on DuckDB only: on SQLite main
# renders them as `@1`, which sqlite3 will not bind from a sequence, with or
# without a division.
PARAM_DIVISORS = [*POSITIONAL_AND_NAMED, ("SELECT a / $1 AS q FROM t", [2], 3.5)]


@pytest.mark.parametrize(("sql", "params", "expected"), PARAM_DIVISORS)
def test_a_parameter_divisor_is_bound_once_on_duckdb(
    sql: str, params: Any, expected: float
) -> None:
    rendered = analyze(sql, T, "postgres").to_sql("duckdb")
    assert "ERROR" not in rendered
    with pytest.warns(TranslationGapWarning, match="cannot be tested for zero"):
        rows = run_mocked(sql, F, "postgres", params=params)
    assert rows == [{"q": expected}]


@pytest.mark.parametrize(("sql", "params", "expected"), POSITIONAL_AND_NAMED)
def test_a_parameter_divisor_on_sqlite(sql: str, params: Any, expected: float) -> None:
    # SQLite is not guarded at all: its division by zero gives NULL, and it
    # has no ERROR() to raise with.
    with contextlib.closing(sqlite3.connect(":memory:")) as conn:
        rows = run_mocked(sql, F, "postgres", params=params, connection=conn)
    assert rows == [{"q": expected}]


def test_a_parameter_divisor_is_a_gap_under_strict_translation() -> None:
    with pytest.raises(UnfaithfulTranslationError, match="cannot be tested for zero"):
        run_mocked(
            "SELECT a / %s AS q FROM t",
            T,
            "postgres",
            params=[2],
            strict_translation=True,
        )


# --- Divisors that must not be evaluated twice --------------------------------


def test_a_volatile_divisor_is_not_repeated() -> None:
    sql = "SELECT a / RANDOM() AS q FROM t"
    assert analyze(sql, T, "postgres").to_sql("duckdb").count("RANDOM()") == 1
    assert division_gap(sql) == [
        "division by RANDOM(): a zero divisor raises an error in postgres and "
        "gives NULL or infinity on duckdb, and this divisor cannot be tested for "
        "zero without evaluating it twice"
    ]


def test_a_subquery_divisor_is_not_repeated() -> None:
    sql = "SELECT a / (SELECT MAX(b) FROM t) AS q FROM t"
    assert analyze(sql, T, "postgres").to_sql("duckdb").count("SELECT MAX(b)") == 1
    assert len(division_gap(sql)) == 1


def test_a_window_divisor_is_a_gap() -> None:
    assert len(division_gap("SELECT a / SUM(b) OVER () AS q FROM t")) == 1


# --- Divisors that are guarded ----------------------------------------------------


@pytest.mark.parametrize(
    ("divisor", "b"),
    [
        ("b", 0),
        ("(b - 2)", 2),
        ("CAST(b AS INT)", 0),
        ("ABS(b - 2)", 2),
        ("COALESCE(b, 0)", 0),
    ],
)
def test_a_repeat_safe_divisor_still_raises_on_zero(divisor: str, b: int) -> None:
    sql = f"SELECT a / {divisor} AS q FROM t"
    assert division_gap(sql) == []
    with pytest.raises(ExecutionError, match="division by zero"):
        run_mocked(sql, {"t": [{"a": 7, "b": b}]}, "postgres")


def test_an_aggregate_divisor_is_guarded() -> None:
    sql = "SELECT SUM(a) / COUNT(b) AS q FROM t"
    assert division_gap(sql) == []
    assert "CASE WHEN COUNT(b) = 0" in analyze(sql, T, "postgres").to_sql("duckdb")


def test_the_plain_column_case_raises_and_otherwise_divides() -> None:
    with pytest.raises(ExecutionError, match="division by zero"):
        run_mocked("SELECT a / b AS q FROM t", {"t": [{"a": 7, "b": 0}]}, "postgres")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert run_mocked("SELECT a / b AS q FROM t", T, "postgres") == [{"q": 3}]


@pytest.mark.parametrize("divisor", ["NULLIF(b, 0)", "(NULLIF(b, 0))", "2", "-0.5"])
def test_a_divisor_that_cannot_be_zero_needs_no_guard(divisor: str) -> None:
    sql = f"SELECT a / {divisor} AS q FROM t"
    assert "ERROR" not in analyze(sql, T, "postgres").to_sql("duckdb")
    assert division_gap(sql) == []
