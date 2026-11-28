"""A mock of 100,000 rows or more warns: mocks are meant to be small."""

from __future__ import annotations

import warnings

import pytest

from querytest import LargeMockWarning, analyze, render_mocked

LARGE = 100_000


def rows(n: int) -> list[dict[str, int]]:
    return [{"id": i} for i in range(n)]


def large_mock_warnings(
    caught: pytest.WarningsRecorder,
) -> list[warnings.WarningMessage]:
    # Other warnings can surface while a test runs (a ResourceWarning from a
    # connection an earlier test left to the garbage collector).
    return [w for w in caught if issubclass(w.category, LargeMockWarning)]


def test_a_mock_of_100_000_rows_warns_naming_the_mock() -> None:
    with pytest.warns(LargeMockWarning) as caught:
        render_mocked(
            "SELECT COUNT(*) FROM Raw.Orders", {"Raw.Orders": rows(LARGE)}, "duckdb"
        )

    (warning,) = large_mock_warnings(caught)
    message = str(warning.message)
    assert "'Raw.Orders'" in message
    assert "100,000 rows" in message
    # Reported against the caller's line, not a line inside querytest.
    assert warning.filename == __file__


def test_a_mock_just_under_100_000_rows_does_not_warn() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error", LargeMockWarning)
        render_mocked("SELECT COUNT(*) FROM t", {"t": rows(LARGE - 1)}, "duckdb")


def test_a_large_mock_warns_once_per_plan() -> None:
    plan = analyze("SELECT COUNT(*) FROM t", {"t": rows(LARGE)}, "duckdb")

    with pytest.warns(LargeMockWarning) as caught:
        plan.to_sql()
        plan.to_sql(pretty=True)
        plan.to_sql("postgres")

    assert len(large_mock_warnings(caught)) == 1


def test_a_large_mock_the_query_does_not_use_does_not_warn() -> None:
    plan = analyze("SELECT 1 AS x", {"t": rows(LARGE)}, "duckdb")

    with warnings.catch_warnings():
        warnings.simplefilter("error", LargeMockWarning)
        plan.to_sql()


def test_analyze_alone_does_not_warn() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error", LargeMockWarning)
        analyze("SELECT COUNT(*) FROM t", {"t": rows(LARGE)}, "duckdb")
