from __future__ import annotations

import pytest

from querytest import analyze, render_mocked, run_mocked
from querytest.errors import UnknownCTEError

# A three-stage pipeline: raw_orders (mocked) -> staging -> agg -> final SELECT.
PIPELINE = """
WITH staging AS (SELECT id, amount FROM raw_orders),
     agg AS (SELECT id, amount * 2 AS doubled FROM staging)
SELECT * FROM agg
"""
ORDERS = {"raw_orders": [{"id": 1, "amount": 10}, {"id": 2, "amount": 20}]}


def test_cte_names_reports_top_level_ctes_in_order() -> None:
    plan = analyze(PIPELINE, ORDERS, source_dialect="duckdb")
    assert plan.cte_names == ("staging", "agg")


def test_cte_names_excludes_injected_mock_ctes() -> None:
    # The __qt_mock__ CTE is spliced in at render time; it is never selectable.
    plan = analyze(PIPELINE, ORDERS, source_dialect="duckdb")
    assert not any(name.startswith("__qt_mock__") for name in plan.cte_names)


def test_cte_names_empty_when_no_ctes() -> None:
    plan = analyze("SELECT * FROM raw_orders", ORDERS, source_dialect="duckdb")
    assert plan.cte_names == ()


def test_select_cte_returns_intermediate_rows() -> None:
    rows = run_mocked(PIPELINE, ORDERS, "duckdb", select_cte="staging")
    assert rows == [{"id": 1, "amount": 10}, {"id": 2, "amount": 20}]


def test_select_later_cte_returns_its_rows() -> None:
    rows = run_mocked(PIPELINE, ORDERS, "duckdb", select_cte="agg")
    assert rows == [{"id": 1, "doubled": 20}, {"id": 2, "doubled": 40}]


def test_default_still_returns_final_select() -> None:
    rows = run_mocked(PIPELINE, ORDERS, "duckdb")
    assert rows == [{"id": 1, "doubled": 20}, {"id": 2, "doubled": 40}]


def test_select_cte_keeps_all_cte_definitions() -> None:
    # Selecting `staging` must keep `agg` in the emitted SQL (Option A: a pure
    # output swap, not a truncation of the chain).
    out = render_mocked(PIPELINE, ORDERS, "duckdb", select_cte="staging")
    assert "agg AS" in out
    assert out.rstrip().endswith("SELECT * FROM staging")


def test_select_cte_folds_case_like_other_identifiers() -> None:
    # Postgres lowercases unquoted identifiers, so `STAGING` matches `staging`.
    rows = run_mocked(PIPELINE, ORDERS, "postgres", select_cte="STAGING")
    assert rows == [{"id": 1, "amount": 10}, {"id": 2, "amount": 20}]


def test_select_quoted_cte_preserves_case() -> None:
    sql = 'WITH "MixedCase" AS (SELECT 1 AS v) SELECT * FROM "MixedCase"'
    rows = run_mocked(sql, {}, "duckdb", select_cte="MixedCase")
    assert rows == [{"v": 1}]


def test_select_quoted_cte_in_folding_dialect() -> None:
    # Postgres preserves a quoted CTE's case, so `cte_names` is ('MixedCase',).
    # Selecting it needs the quoted string, exactly like matching a quoted mock
    # key — an unquoted 'MixedCase' would fold to 'mixedcase' and not match.
    sql = 'WITH "MixedCase" AS (SELECT 1 AS v) SELECT * FROM "MixedCase"'
    plan = analyze(sql, {}, source_dialect="postgres")
    assert plan.cte_names == ("MixedCase",)
    assert plan.to_sql(select_cte='"MixedCase"').rstrip().endswith('FROM "MixedCase"')
    with pytest.raises(UnknownCTEError):
        plan.to_sql(select_cte="MixedCase")  # folds to mixedcase, no match


def test_select_cte_out_of_union_top_query() -> None:
    sql = (
        "WITH a AS (SELECT 1 x), b AS (SELECT 2 x) "
        "SELECT * FROM a UNION ALL SELECT * FROM b"
    )
    assert run_mocked(sql, {}, "duckdb", select_cte="b") == [{"x": 2}]


def test_unknown_cte_raises_and_lists_available() -> None:
    with pytest.raises(UnknownCTEError) as exc:
        render_mocked(PIPELINE, ORDERS, "duckdb", select_cte="nope")
    msg = str(exc.value)
    assert "nope" in msg
    assert "staging" in msg and "agg" in msg


def test_select_cte_on_query_without_ctes_raises() -> None:
    with pytest.raises(UnknownCTEError) as exc:
        render_mocked("SELECT * FROM raw_orders", ORDERS, "duckdb", select_cte="x")
    assert "(none)" in str(exc.value)


def test_select_cte_is_pure_output_rewrite_gaps_unchanged() -> None:
    # A translation gap living in an *unselected* CTE is still reported: policy
    # covers the whole query regardless of select_cte.
    sql = """
    WITH good AS (SELECT 1 AS v),
         risky AS (SELECT a / b AS q FROM some_table)
    SELECT * FROM good
    """
    plan = analyze(sql, {}, source_dialect="postgres")
    gaps_default = plan.translation_gaps("duckdb")
    # translation_gaps takes no select_cte and is unaffected by selecting a CTE.
    assert plan.to_sql("duckdb", select_cte="good")
    assert plan.translation_gaps("duckdb") == gaps_default


def test_plan_renders_multiple_ctes_independently() -> None:
    # One analyze; render different CTEs off the same plan.
    plan = analyze(PIPELINE, ORDERS, source_dialect="duckdb")
    staging_sql = plan.to_sql(select_cte="staging")
    agg_sql = plan.to_sql(select_cte="agg")
    assert staging_sql.rstrip().endswith("FROM staging")
    assert agg_sql.rstrip().endswith("FROM agg")
