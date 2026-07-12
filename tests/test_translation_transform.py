"""Integer-division translation transform + strict_translation policy.

Postgres/Redshift integer `/` must become DuckDB `//` (truncating), not stay a
float `/`. The transform rewrites it when both operands are provably integer,
leaves genuine float division alone, and reports a gap when it can't prove
integer-ness (surfaced by strict_translation).
"""

from __future__ import annotations

import pytest

from querytest import (
    SqlglotType,
    UnfaithfulTranslationError,
    analyze,
    render_mocked,
    run_mocked,
)

INT = {"t": {"a": SqlglotType.INT, "b": SqlglotType.INT}}


def _run(sql, mocks, schemas=None, target="duckdb"):
    return run_mocked(
        sql,
        mocks,
        source_dialect="postgres",
        target_dialect=target,
        schemas=schemas or {},
    )


def test_integer_division_rewritten_to_floordiv() -> None:
    out = render_mocked(
        "SELECT a / b AS c FROM t",
        {"t": [{"a": 7, "b": 2}]},
        source_dialect="postgres",
        target_dialect="duckdb",
        schemas=INT,
    )
    assert "//" in out
    assert _run("SELECT a / b AS c FROM t", {"t": [{"a": 7, "b": 2}]}, INT) == [
        {"c": 3}
    ]


def test_integer_division_inferred_from_rows_without_schema() -> None:
    # No schema — integer-ness inferred from the mock CTE literals.
    assert _run("SELECT a / b AS c FROM t", {"t": [{"a": 7, "b": 2}]}) == [{"c": 3}]


def test_integer_division_truncates_toward_zero_on_negatives() -> None:
    # Matches Postgres (and DuckDB //): trunc toward zero, not floor.
    assert _run("SELECT a / b AS c FROM t", {"t": [{"a": -7, "b": 2}]}) == [{"c": -3}]


def test_float_division_not_rewritten() -> None:
    schemas = {"t": {"a": SqlglotType.DOUBLE, "b": SqlglotType.INT}}
    out = render_mocked(
        "SELECT a / b AS c FROM t",
        {"t": [{"a": 7.0, "b": 2}]},
        source_dialect="postgres",
        target_dialect="duckdb",
        schemas=schemas,
    )
    assert "//" not in out
    assert _run("SELECT a / b AS c FROM t", {"t": [{"a": 7.0, "b": 2}]}, schemas) == [
        {"c": 3.5}
    ]


def test_literal_integer_division() -> None:
    assert _run("SELECT 7 / 2 AS c", {}) == [{"c": 3}]


def test_not_rewritten_when_not_translating() -> None:
    # postgres -> postgres: both use integer division, so leave '/' untouched.
    out = render_mocked(
        "SELECT a / b AS c FROM t",
        {"t": [{"a": 7, "b": 2}]},
        source_dialect="postgres",
        target_dialect="postgres",
        schemas=INT,
    )
    assert "//" not in out


def test_provable_integer_division_has_no_gap() -> None:
    plan = analyze(
        "SELECT a / b AS c FROM t",
        {"t": [{"a": 7, "b": 2}]},
        source_dialect="postgres",
        schemas=INT,
    )
    assert plan.translation_gaps("duckdb") == frozenset()


def test_passthrough_division_is_a_gap() -> None:
    # Unknown operand types (passthrough table, no schema) can't be proven
    # integer — recorded as a gap, left as-is by default.
    plan = analyze("SELECT a / b AS c FROM real_table", {}, source_dialect="postgres")
    assert plan.translation_gaps("duckdb")
    assert plan.translation_gaps("postgres") == frozenset()  # no translation, no gap


def test_strict_translation_raises_on_gap() -> None:
    with pytest.raises(UnfaithfulTranslationError):
        render_mocked(
            "SELECT a / b AS c FROM real_table",
            {},
            source_dialect="postgres",
            target_dialect="duckdb",
            strict_translation=True,
        )


def test_strict_translation_passes_when_provable() -> None:
    # No gap -> strict_translation does not raise.
    out = render_mocked(
        "SELECT a / b AS c FROM t",
        {"t": [{"a": 7, "b": 2}]},
        source_dialect="postgres",
        target_dialect="duckdb",
        schemas=INT,
        strict_translation=True,
    )
    assert "//" in out
