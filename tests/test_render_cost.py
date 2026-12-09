"""How much work a render does, as opposed to what it returns."""

from __future__ import annotations

import pytest

import querytest.plan as plan_module
from querytest import analyze, run_mocked

SQL = "WITH paid AS (SELECT a / b AS r FROM t) SELECT r FROM paid"
MOCKS = {"t": [{"a": 7, "b": 2}]}


@pytest.fixture
def generations(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """Records one entry (the `pretty` flag) per full SQL generation."""
    calls: list[bool] = []
    real = plan_module._generate

    def counting(tree, source_dialect, target_dialect, pretty):
        calls.append(pretty)
        return real(tree, source_dialect, target_dialect, pretty)

    monkeypatch.setattr(plan_module, "_generate", counting)
    return calls


def test_gaps_after_a_pretty_render_do_not_render_again(
    generations: list[bool],
) -> None:
    plan = analyze(SQL, MOCKS, source_dialect="postgres")

    plan.to_sql("duckdb", pretty=True)
    gaps = plan.translation_gaps("duckdb")

    assert generations == [True]
    assert gaps == analyze(SQL, MOCKS, "postgres").translation_gaps("duckdb")


def test_gaps_after_a_select_cte_render_still_cover_the_whole_query() -> None:
    # A select_cte render drops the final SELECT, so the gaps sqlglot reports
    # for it must come from a whole-query render, not from that one.
    sql = "WITH c AS (SELECT a FROM t) SELECT a, RANDOM(42) AS r FROM c"
    plan = analyze(sql, MOCKS, source_dialect="snowflake")

    plan.to_sql("duckdb", select_cte="c")

    assert plan.translation_gaps("duckdb") == frozenset(
        {"RANDOM with seed is not supported in DuckDB"}
    )


def test_gaps_are_remembered_per_target_dialect(generations: list[bool]) -> None:
    plan = analyze(SQL, MOCKS, source_dialect="postgres")

    plan.to_sql("duckdb", pretty=True)
    plan.translation_gaps("snowflake")

    assert len(generations) == 2


@pytest.mark.parametrize("strict_translation", [True, False])
def test_translating_run_mocked_renders_once(
    generations: list[bool], strict_translation: bool
) -> None:
    # A translating run_mocked asks for the gaps after rendering: to raise on
    # them (strict_translation) or to warn about them. Neither renders again.
    run_mocked(
        "SELECT a FROM t",
        MOCKS,
        source_dialect="postgres",
        strict_translation=strict_translation,
        pretty=True,
    )

    assert generations == [True]
