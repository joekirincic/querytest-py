"""Integer-division translation transform + strict_translation policy.

Postgres/Redshift integer `/` must become DuckDB `//` (truncating), not stay a
float `/`. The transform rewrites it when both operands are provably integer,
leaves genuine float division alone, and reports a gap when it can't prove
integer-ness (surfaced by strict_translation).
"""

from __future__ import annotations

import pytest

from querytest import (
    QueryTestType,
    UnfaithfulTranslationError,
    analyze,
    render_mocked,
    run_mocked,
)

INT = {"t": {"a": QueryTestType.INT, "b": QueryTestType.INT}}


def _run(sql, mocks, schemas=None):
    # No connection: run_mocked runs on DuckDB, so it translates to DuckDB.
    return run_mocked(sql, mocks, source_dialect="postgres", schemas=schemas or {})


def test_integer_division_rewritten_to_floordiv() -> None:
    out = analyze(
        "SELECT a / b AS c FROM t",
        {"t": [{"a": 7, "b": 2}]},
        source_dialect="postgres",
        schemas=INT,
    ).to_sql("duckdb")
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
    schemas = {"t": {"a": QueryTestType.DOUBLE, "b": QueryTestType.INT}}
    out = analyze(
        "SELECT a / b AS c FROM t",
        {"t": [{"a": 7.0, "b": 2}]},
        source_dialect="postgres",
        schemas=schemas,
    ).to_sql("duckdb")
    assert "//" not in out
    assert _run("SELECT a / b AS c FROM t", {"t": [{"a": 7.0, "b": 2}]}, schemas) == [
        {"c": 3.5}
    ]


def test_literal_integer_division() -> None:
    assert _run("SELECT 7 / 2 AS c", {}) == [{"c": 3}]


def test_not_rewritten_when_not_translating() -> None:
    # render_mocked renders postgres as postgres: both use integer division,
    # so '/' is left untouched.
    out = render_mocked(
        "SELECT a / b AS c FROM t",
        {"t": [{"a": 7, "b": 2}]},
        source_dialect="postgres",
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
    # Raised before the query runs, so the missing real_table never matters.
    with pytest.raises(UnfaithfulTranslationError):
        run_mocked(
            "SELECT a / b AS c FROM real_table",
            {},
            source_dialect="postgres",
            strict_translation=True,
        )


def test_strict_translation_passes_when_provable() -> None:
    # No gap -> strict_translation does not raise.
    rows = run_mocked(
        "SELECT a / b AS c FROM t",
        {"t": [{"a": 7, "b": 2}]},
        source_dialect="postgres",
        schemas=INT,
        strict_translation=True,
    )
    assert rows == [{"c": 3}]


# --- #15: sqlglot's own "may not keep its meaning" messages are gaps --------

RANDOM_GAP = "RANDOM with seed is not supported in DuckDB"
# A sqlglot message that depends on an operand's type, so it shows whether
# sqlglot could see a column's type.
NANO_GAP = "Parameter NANOSECOND is not supported with TIME type in DuckDB"
NANO_SQL = (
    "SELECT EXTRACT(nanosecond FROM CAST(t AS TIME)) AS a, "
    "EXTRACT(nanosecond FROM CAST(u AS TIME)) AS b FROM x"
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
        run_mocked(
            NANO_SQL + " CROSS JOIN (SELECT RANDOM(42) AS r) AS z",
            {"x": [{"t": "10:30:00", "u": "11:00:00"}]},
            source_dialect="snowflake",
            strict_translation=True,
        )
    assert str(excinfo.value) == (
        "strict translation: constructs not provably faithful to duckdb: "
        f"{NANO_GAP}; {RANDOM_GAP}"
    )


def test_a_repeated_sqlglot_message_is_one_gap() -> None:
    plan = analyze(NANO_SQL, {"x": [{"t": "x", "u": "y"}]}, source_dialect="snowflake")
    assert plan.translation_gaps("duckdb") == frozenset({NANO_GAP})


def test_sqlglot_messages_returned_as_gaps_are_not_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level("WARNING", logger="sqlglot"):
        analyze("SELECT RANDOM(42) AS r", {}, source_dialect="snowflake").to_sql(
            "duckdb"
        )
    assert [r.getMessage() for r in caplog.records] == []


def test_same_dialect_render_has_no_sqlglot_gaps() -> None:
    # Nothing is translated, so sqlglot's DuckDB-generator caveats are not
    # Translation gaps when DuckDB SQL is rendered as DuckDB.
    plan = analyze(NANO_SQL, {"x": [{"t": "x", "u": "y"}]}, source_dialect="duckdb")
    assert plan.translation_gaps("duckdb") == frozenset()
    assert plan.translation_gaps() == frozenset()


# --- #17: sqlglot sees the mock columns' types ------------------------------

NANO_ON_COLUMN = "SELECT EXTRACT(nanosecond FROM t) AS n FROM x"


def test_sqlglot_gap_is_reported_for_a_schema_typed_mock_column() -> None:
    plan = analyze(
        NANO_ON_COLUMN,
        {"x": [{"t": "10:30:00"}]},
        source_dialect="snowflake",
        schemas={"x": {"t": "TIME"}},
    )
    assert plan.translation_gaps("duckdb") == frozenset({NANO_GAP})


def test_mock_column_gap_matches_the_literal_gap() -> None:
    literal = analyze(
        "SELECT EXTRACT(nanosecond FROM CAST('10:30:00' AS TIME)) AS n",
        {},
        source_dialect="snowflake",
    )
    mocked = analyze(
        "SELECT EXTRACT(nanosecond FROM o.t) AS n FROM (SELECT t FROM x) AS o",
        {"x": [{"t": "10:30:00"}]},
        source_dialect="snowflake",
        schemas={"x": {"t": QueryTestType.TIME}},
    )
    assert mocked.translation_gaps("duckdb") == literal.translation_gaps("duckdb")
    assert literal.translation_gaps("duckdb") == frozenset({NANO_GAP})


def test_mock_column_without_the_type_has_no_gap() -> None:
    plan = analyze(
        NANO_ON_COLUMN,
        {"x": [{"t": "2024-01-01 10:30:00"}]},
        source_dialect="snowflake",
        schemas={"x": {"t": "TIMESTAMP"}},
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
