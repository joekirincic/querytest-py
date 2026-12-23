from __future__ import annotations

import uuid
from typing import cast

import pytest
import sqlglot
from sqlglot import exp

from querytest import QueryTestType, analyze, mock_table, render_mocked
from querytest._ast import _find_real_tables, _mangle
from querytest.errors import (
    AmbiguousTypeError,
    MissingSchemaError,
    MockShapeError,
    SchemaTypeError,
    UnmockedTableError,
)
from querytest.matching import normalize_table

# A value with no SQL literal and no type querytest infers (#41).
UUID_VALUE = uuid.UUID("12345678-1234-5678-1234-567812345678")


def _parsed(out: str, dialect: str = "postgres") -> tuple[list[str], list[str]]:
    """Return (mock CTE names, remaining real-table names) for rewritten SQL.

    Lets tests assert on structure — which tables became mock CTEs, which
    passed through — instead of grepping the rendered string for the mangled
    prefix. The mangling contract itself is pinned once, in test_ast.py.
    """
    tree = cast(exp.Expression, sqlglot.parse_one(out, read=dialect))
    with_clause = tree.args.get("with_")
    ctes = [c.alias_or_name for c in with_clause.expressions] if with_clause else []
    reals = [normalize_table(t, dialect) for t in _find_real_tables(tree)]
    return ctes, reals


def test_simple_select_postgres() -> None:
    out = render_mocked(
        "SELECT user_id FROM analytics.events",
        {"analytics.events": [{"user_id": 1}, {"user_id": 2}]},
        source_dialect="postgres",
    )
    ctes, reals = _parsed(out)
    assert _mangle("analytics.events") in ctes
    assert "analytics.events" not in reals
    assert "analytics.events" not in out


def test_join_two_mocks() -> None:
    out = render_mocked(
        "SELECT * FROM users u JOIN orders o ON o.user_id = u.id",
        {"users": [{"id": 1}], "orders": [{"user_id": 1}]},
        source_dialect="postgres",
    )
    ctes, _ = _parsed(out)
    assert _mangle("users") in ctes and _mangle("orders") in ctes
    assert "AS u" in out and "AS o" in out  # aliases preserved (public SQL)


def test_existing_cte_not_rewritten() -> None:
    out = render_mocked(
        "WITH foo AS (SELECT 1 AS x) SELECT * FROM foo, bar.baz",
        {"bar.baz": [{"a": 1}]},
        source_dialect="postgres",
    )
    ctes, _ = _parsed(out)
    # Mock CTE is prepended before the existing 'foo' CTE, which is preserved.
    assert ctes == [_mangle("bar.baz"), "foo"]


def test_subquery_rewritten() -> None:
    out = render_mocked(
        "SELECT * FROM (SELECT * FROM raw.events) sub",
        {"raw.events": [{"id": 1}]},
        source_dialect="postgres",
    )
    ctes, _ = _parsed(out)
    assert _mangle("raw.events") in ctes


def test_unmocked_passthrough_default() -> None:
    out = render_mocked(
        "SELECT * FROM a, b",
        {"a": [{"x": 1}]},
        source_dialect="postgres",
    )
    ctes, reals = _parsed(out)
    assert _mangle("a") in ctes  # 'a' mocked
    assert "b" in reals  # 'b' passed through as a real table


def test_strict_mode_raises_on_dead_mock() -> None:
    # A mock key that matches no table (here a typo) is caught in strict mode.
    with pytest.raises(UnmockedTableError):
        render_mocked(
            "SELECT * FROM a",
            {"a": [{"x": 1}], "typo": [{"y": 1}]},
            source_dialect="postgres",
            strict=True,
        )


def test_to_sql_transpiles_to_another_dialect() -> None:
    # Postgres-source rewritten to SQLite, through the plan: render_mocked
    # itself only renders in the source dialect. The mock CTE renders the
    # same; the rest of the query is transpiled.
    out = analyze(
        "SELECT user_id FROM events",
        {"events": [{"user_id": 1}]},
        source_dialect="postgres",
    ).to_sql("sqlite")
    ctes, _ = _parsed(out, dialect="sqlite")
    assert _mangle("events") in ctes


def test_types_emit_cast() -> None:
    out = render_mocked(
        "SELECT * FROM t",
        {"t": mock_table([{"id": 1}], types={"id": QueryTestType.BIGINT})},
        source_dialect="postgres",
    )
    assert "CAST(1 AS BIGINT)" in out


def test_postgres_case_folding_unquoted() -> None:
    # Unquoted "FROM Users" in postgres folds to lowercase users.
    out = render_mocked(
        "SELECT * FROM Users",
        {"users": [{"id": 1}]},
        source_dialect="postgres",
    )
    ctes, _ = _parsed(out)
    assert _mangle("users") in ctes


def test_rendering_is_linear_in_row_count() -> None:
    # Regression for #5: chaining the per-row SELECTs with sqlglot's copying
    # `exp.union` deep-copied the accumulated tree on every row, so rendering
    # was quadratic (1,000 rows took ~2.7 s; 5,000 would take over a minute).
    # Linear rendering does 5,000 rows in well under a second; the bound is
    # loose enough not to flake on a slow machine.
    import time

    rows = [{"a": i, "b": f"s{i}"} for i in range(5_000)]
    start = time.perf_counter()
    out = render_mocked("SELECT * FROM t", {"t": rows}, source_dialect="duckdb")
    elapsed = time.perf_counter() - start
    assert out.count("UNION ALL") == len(rows) - 1
    assert elapsed < 10, f"rendering 5,000 rows took {elapsed:.1f}s"


# --- #3: mock errors name the mock key the user wrote, not the mock CTE ------


# The types-match-nothing error uses the R package's wording, which quotes
# names with backticks; the others quote the key as Python does.
@pytest.mark.parametrize(
    ("mocks", "error", "named"),
    [
        ({"Analytics.Events": [{"x": None}]}, MissingSchemaError, "'Analytics.Events'"),
        ({"Analytics.Events": []}, MissingSchemaError, "'Analytics.Events'"),
        (
            {"Analytics.Events": [{"x": 1}, {"y": 2}]},
            MockShapeError,
            "'Analytics.Events'",
        ),
        (
            {
                "Analytics.Events": mock_table(
                    [{"x": 1}], types={"ghost": QueryTestType.INT}
                )
            },
            MockShapeError,
            "`Analytics.Events`",
        ),
        (
            {"Analytics.Events": [{"x": UUID_VALUE}]},
            AmbiguousTypeError,
            "'Analytics.Events'",
        ),
        (
            {"Analytics.Events": mock_table([{"x": 1}], types={"x": "nope"})},
            SchemaTypeError,
            "'Analytics.Events'",
        ),
    ],
)
def test_mock_errors_name_the_users_mock_key(mocks, error, named) -> None:
    with pytest.raises(error) as excinfo:
        render_mocked(
            "SELECT * FROM analytics.events", mocks, source_dialect="postgres"
        )
    message = str(excinfo.value)
    assert named in message
    assert "__qt_mock__" not in message


def test_ambiguous_type_error_names_the_column() -> None:
    with pytest.raises(AmbiguousTypeError, match="column 'd'"):
        render_mocked(
            "SELECT * FROM t",
            {"t": [{"d": UUID_VALUE}]},
            source_dialect="duckdb",
        )


def test_mock_ctes_differing_only_in_case_do_not_collide_on_postgres() -> None:
    # Postgres folds unquoted names, so `__qt_mock__Orders` and
    # `__qt_mock__orders` would be the same CTE once the engine reads them.
    out = render_mocked(
        'SELECT * FROM "Orders" JOIN orders USING (k)',
        {'"Orders"': [{"k": 1}], "orders": [{"k": 2}]},
        source_dialect="postgres",
    )
    ctes, _ = _parsed(out)
    assert len({c.casefold() for c in ctes}) == 2


def test_plain_mock_cte_names_are_unchanged() -> None:
    # The common case keeps the documented `__qt_mock__<schema>__<table>` shape.
    out = render_mocked(
        "SELECT * FROM analytics.events",
        {"analytics.events": [{"x": 1}]},
        source_dialect="duckdb",
    )
    assert out == (
        "WITH __qt_mock__analytics__events AS (SELECT 1 AS x) "
        "SELECT * FROM __qt_mock__analytics__events AS events"
    )


def test_unaliased_mock_reference_keeps_the_tables_name_as_alias() -> None:
    # #11: the swap to the mock CTE keeps the name the rest of the query uses.
    out = render_mocked(
        'SELECT "Orders".id FROM "Orders"',
        {'"Orders"': [{"id": 1}]},
        source_dialect="postgres",
    )
    assert out.endswith('SELECT "Orders".id FROM __qt_mock__Orders AS "Orders"')


@pytest.mark.parametrize(
    ("dialect", "expected"),
    [
        ("duckdb", '1 AS "order id", 2 AS "1st", 3 AS "select", 4 AS OrderId'),
        ("postgres", '1 AS "order id", 2 AS "1st", 3 AS select, 4 AS OrderId'),
        ("snowflake", '1 AS "order id", 2 AS "1st", 3 AS select, 4 AS OrderId'),
        ("sqlite", '1 AS "order id", 2 AS "1st", 3 AS "select", 4 AS OrderId'),
    ],
)
def test_mock_column_names_are_quoted_only_when_required(
    dialect: str, expected: str
) -> None:
    # #6: a name is quoted when it can't be a bare identifier (a space, a
    # leading digit) or is a keyword the dialect won't take bare. Case is left
    # to the engine's folding, so `OrderId` stays unquoted.
    out = render_mocked(
        "SELECT * FROM t",
        {"t": [{"order id": 1, "1st": 2, "select": 3, "OrderId": 4}]},
        source_dialect=dialect,
    )
    assert f"(SELECT {expected})" in out


# --- #14: pretty ------------------------------------------------------------

PRETTY_SQL = "SELECT a, COUNT(*) AS n FROM t WHERE a > 0 GROUP BY a"
PRETTY_MOCKS = {"t": [{"a": 1}, {"a": 2}]}


def test_pretty_renders_multi_line_sql() -> None:
    out = render_mocked(PRETTY_SQL, PRETTY_MOCKS, source_dialect="duckdb", pretty=True)
    assert out == (
        "WITH __qt_mock__t AS (\n"
        "  SELECT\n"
        "    1 AS a\n"
        "  UNION ALL\n"
        "  SELECT\n"
        "    2 AS a\n"
        ")\n"
        "SELECT\n"
        "  a,\n"
        "  COUNT(*) AS n\n"
        "FROM __qt_mock__t AS t\n"
        "WHERE\n"
        "  a > 0\n"
        "GROUP BY\n"
        "  a"
    )


def test_default_output_is_single_line_and_cache_keys_on_pretty() -> None:
    plan = analyze(PRETTY_SQL, PRETTY_MOCKS, source_dialect="duckdb")
    flat = plan.to_sql()
    assert "\n" not in flat
    assert plan.to_sql(pretty=True) != flat
    assert plan.to_sql() == flat  # the pretty render did not poison the cache
    assert flat == render_mocked(PRETTY_SQL, PRETTY_MOCKS, source_dialect="duckdb")


def test_pretty_is_keyword_only() -> None:
    import inspect

    from querytest import RewritePlan, run_mocked

    for fn in (render_mocked, run_mocked, RewritePlan.to_sql):
        params = list(inspect.signature(fn).parameters.values())
        assert params[-1].name == "pretty"
        assert params[-1].kind is inspect.Parameter.KEYWORD_ONLY
        assert params[-1].default is False


def test_run_mocked_accepts_pretty() -> None:
    from querytest import run_mocked

    rows = run_mocked(
        PRETTY_SQL + " ORDER BY a", PRETTY_MOCKS, source_dialect="duckdb", pretty=True
    )
    assert rows == [{"a": 1, "n": 1}, {"a": 2, "n": 1}]


def test_cross_dialect_rendering_stays_fast_for_large_mocks() -> None:
    # Typing the columns for translation (#17, and integer division) runs
    # sqlglot's qualify/annotate, which is superlinear in a mock's UNION
    # branches. It types a stand-in with one branch per distinct row shape,
    # so 10,000 rows stay well inside the bound (the full union took ~20 s).
    import time

    rows = [{"a": i, "b": f"s{i}", "c": None if i % 2 else 1.5} for i in range(10_000)]
    start = time.perf_counter()
    plan = analyze(
        "SELECT a / 2 AS h, b, c FROM t WHERE a > 1",
        {"t": rows},
        source_dialect="postgres",
    )
    out = plan.to_sql("duckdb")
    elapsed = time.perf_counter() - start
    assert "a // 2" in out  # integer division still proven from the rows
    assert elapsed < 5, f"cross-dialect render of 10,000 rows took {elapsed:.1f}s"
