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


# --- #15: sqlglot's own "may not keep its meaning" messages are gaps --------

RANDOM_GAP = "RANDOM with seed is not supported in DuckDB"
EXTRACT_GAP = (
    "EXTRACT from TIMESTAMPTZ / TIMESTAMPLTZ may produce different results due "
    "to timezone handling differences"
)
EXTRACT_SQL = (
    "SELECT EXTRACT(hour FROM CAST(ts AS TIMESTAMPTZ)) AS h, "
    "EXTRACT(minute FROM CAST(ts AS TIMESTAMPTZ)) AS m FROM t"
)


def test_sqlglot_unsupported_message_is_a_gap() -> None:
    plan = analyze("SELECT RANDOM(42) AS r", {}, source_dialect="snowflake")
    assert plan.translation_gaps("duckdb") == frozenset({RANDOM_GAP})


def test_sqlglot_messages_and_integer_division_gaps_combine_sorted() -> None:
    plan = analyze(
        "SELECT a / b AS q, RANDOM(42) AS r FROM real_t",
        {},
        source_dialect="snowflake",
    )
    # Snowflake `/` is not integer division, so only sqlglot's message here.
    assert plan.translation_gaps("duckdb") == frozenset({RANDOM_GAP})
    with pytest.raises(UnfaithfulTranslationError) as excinfo:
        render_mocked(
            EXTRACT_SQL + " CROSS JOIN (SELECT RANDOM(42) AS r) AS z",
            {"t": [{"ts": "2024-01-01 10:30:00+00"}]},
            source_dialect="snowflake",
            target_dialect="duckdb",
            strict_translation=True,
        )
    assert str(excinfo.value) == (
        "strict translation: constructs not provably faithful to duckdb: "
        f"{EXTRACT_GAP}; {RANDOM_GAP}"
    )


def test_a_repeated_sqlglot_message_is_one_gap() -> None:
    plan = analyze(EXTRACT_SQL, {"t": [{"ts": "x"}]}, source_dialect="snowflake")
    assert plan.translation_gaps("duckdb") == frozenset({EXTRACT_GAP})


def test_sqlglot_messages_returned_as_gaps_are_not_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level("WARNING", logger="sqlglot"):
        render_mocked(
            "SELECT RANDOM(42) AS r",
            {},
            source_dialect="snowflake",
            target_dialect="duckdb",
        )
    assert [r.getMessage() for r in caplog.records] == []


def test_same_dialect_render_has_no_sqlglot_gaps() -> None:
    # Nothing is translated, so sqlglot's DuckDB-generator caveat about EXTRACT
    # is not a Translation gap when DuckDB SQL is rendered as DuckDB.
    plan = analyze(EXTRACT_SQL, {"t": [{"ts": "x"}]}, source_dialect="duckdb")
    assert plan.translation_gaps("duckdb") == frozenset()
    assert plan.translation_gaps() == frozenset()


# --- #17: sqlglot sees the mock columns' types ------------------------------


def test_sqlglot_gap_is_reported_for_a_schema_typed_mock_column() -> None:
    plan = analyze(
        "SELECT EXTRACT(epoch FROM ts) AS e FROM t",
        {"t": [{"ts": "2024-01-01 00:00:00+00"}]},
        source_dialect="postgres",
        schemas={"t": {"ts": "TIMESTAMPTZ"}},
    )
    assert plan.translation_gaps("duckdb") == frozenset({EXTRACT_GAP})


def test_mock_column_gap_matches_the_literal_gap() -> None:
    literal = analyze(
        "SELECT EXTRACT(epoch FROM TIMESTAMPTZ '2024-01-01 00:00:00+00') AS e",
        {},
        source_dialect="postgres",
    )
    mocked = analyze(
        "SELECT EXTRACT(epoch FROM o.ts) AS e FROM (SELECT ts FROM t) AS o",
        {"t": [{"ts": "2024-01-01 00:00:00+00"}]},
        source_dialect="postgres",
        schemas={"t": {"ts": SqlglotType.TIMESTAMPTZ}},
    )
    assert mocked.translation_gaps("duckdb") == literal.translation_gaps("duckdb")


def test_mock_column_without_a_timezone_type_has_no_gap() -> None:
    plan = analyze(
        "SELECT EXTRACT(epoch FROM ts) AS e FROM t",
        {"t": [{"ts": "2024-01-01 00:00:00"}]},
        source_dialect="postgres",
        schemas={"t": {"ts": "TIMESTAMP"}},
    )
    assert plan.translation_gaps("duckdb") == frozenset()


def test_column_typing_does_not_change_the_rendered_sql() -> None:
    plan = analyze(
        "SELECT EXTRACT(epoch FROM ts) AS e FROM t",
        {"t": [{"ts": "2024-01-01 00:00:00+00"}]},
        source_dialect="postgres",
        schemas={"t": {"ts": "TIMESTAMPTZ"}},
    )
    assert plan.to_sql("duckdb") == (
        "WITH __qt_mock__t AS (SELECT CAST('2024-01-01 00:00:00+00' AS TIMESTAMPTZ)"
        " AS ts) SELECT EXTRACT(EPOCH FROM ts) AS e FROM __qt_mock__t AS t"
    )


def test_reduced_typing_keeps_mixed_row_types() -> None:
    # Typing uses one UNION branch per distinct row shape; a later float row
    # must still widen the column, so the division is not proven integer.
    rows = [{"a": i} for i in range(50)] + [{"a": 2.5}]
    plan = analyze("SELECT a / 2 AS h FROM t", {"t": rows}, source_dialect="postgres")
    assert "//" not in plan.to_sql("duckdb")
    ints = analyze(
        "SELECT a / 2 AS h FROM t", {"t": rows[:-1]}, source_dialect="postgres"
    )
    assert "a // 2" in ints.to_sql("duckdb")


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        # Left-nested: `a / b / c` parses as `(a / b) / c`.
        ("SELECT a / b / c AS q FROM t ORDER BY a", [3, 4]),
        ("SELECT (a - c) / b / 1 AS q FROM t ORDER BY a", [3, 3]),
        ("SELECT a / b / c / 1 AS q FROM t ORDER BY a", [3, 4]),
        # Right-nested, and a division inside a function argument.
        ("SELECT a / (b / c) AS q FROM t ORDER BY a", [3, 4]),
        ("SELECT abs(a / b) / c AS q FROM t ORDER BY a", [3, 4]),
        # The aggregate shape that first showed it: 15 / 2 / 2 is 3, not 3.75.
        ("SELECT sum(a) / count(*) / 2 AS q FROM t", [3]),
    ],
)
def test_nested_integer_division_rewrites_every_level(sql, expected) -> None:
    # Every `/` in a chain is integer division on Postgres. Rewriting only the
    # outermost one left the inner as DuckDB float division, silently, with no
    # gap reported — so strict_translation could not catch it either.
    mocks = {"t": [{"a": 7, "b": 2, "c": 1}, {"a": 8, "b": 2, "c": 1}]}
    plan = analyze(sql, mocks, source_dialect="postgres")
    assert plan.translation_gaps("duckdb") == frozenset()
    assert " / " not in plan.to_sql("duckdb").split("SELECT")[-1]
    assert [row["q"] for row in _run(sql, mocks)] == expected
