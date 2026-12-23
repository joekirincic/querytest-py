from __future__ import annotations

import pytest

from querytest import QueryTestType, analyze, mock_table, render_mocked, run_mocked
from querytest.errors import UnmockedTableError


def test_strict_raises_on_dead_mock() -> None:
    # 'b' is supplied as a mock but matches no table in the query — a dead
    # mock, usually a typo. Strict mode flags it.
    with pytest.raises(UnmockedTableError):
        render_mocked(
            "SELECT * FROM a",
            {"a": [{"x": 1}], "b": [{"y": 1}]},
            source_dialect="postgres",
            strict=True,
        )


def test_strict_allows_partial_passthrough() -> None:
    # 'b' is a real table left unmocked on purpose. It is not a dead mock,
    # so strict mode permits it — it passes through to the connection.
    out = render_mocked(
        "SELECT * FROM a, b",
        {"a": [{"x": 1}]},
        source_dialect="postgres",
        strict=True,
    )
    assert "__qt_mock__a" in out and ", b" in out


def test_strict_passes_when_all_mocks_used() -> None:
    out = render_mocked(
        "SELECT * FROM a, b",
        {"a": [{"x": 1}], "b": [{"y": 1}]},
        source_dialect="postgres",
        strict=True,
    )
    assert "__qt_mock__a" in out and "__qt_mock__b" in out


def test_strict_is_the_default() -> None:
    # #28: strict by default, as in the R package.
    with pytest.raises(UnmockedTableError):
        render_mocked(
            "SELECT * FROM a",
            {"a": [{"x": 1}], "b": [{"y": 1}]},
            source_dialect="postgres",
        )


def test_strict_false_allows_a_dead_mock() -> None:
    out = render_mocked(
        "SELECT * FROM a",
        {"a": [{"x": 1}], "b": [{"y": 1}]},
        source_dialect="postgres",
        strict=False,
    )
    assert "__qt_mock__a" in out


# --- #13, #109: types travel with their mock --------------------------------
# A `schemas` key could name a table with no mock (UnusedSchemaError). Types
# now go with the mock they describe, so they can't; `strict` governs mocks
# only, and types for columns the rows lack are ignored and reported.


def test_plan_reports_ignored_types() -> None:
    plan = analyze(
        "SELECT * FROM orders",
        {"orders": mock_table([{"id": 1}], types={"id": "INT", "ordr": "INT"})},
        source_dialect="postgres",
    )
    assert dict(plan.ignored_types) == {"orders": ("ordr",)}
    assert plan.unused_mocks == frozenset()


def test_a_typed_mock_that_matched_no_table_is_an_unused_mock() -> None:
    plan = analyze(
        "SELECT * FROM a",
        {"a": [{"x": 1}], "b": mock_table([{"y": 1}], types={"y": QueryTestType.INT})},
        source_dialect="postgres",
    )
    assert plan.unused_mocks == frozenset({"b"})
    assert dict(plan.ignored_types) == {}


def test_an_unused_typed_mock_is_allowed_without_strict() -> None:
    out = render_mocked(
        "SELECT * FROM a",
        {"a": [{"x": 1}], "typo": mock_table([{"x": 1}], types={"x": "INT"})},
        source_dialect="postgres",
        strict=False,
    )
    assert "__qt_mock__a" in out


def test_an_unused_typed_mock_raises_by_default() -> None:
    with pytest.raises(UnmockedTableError) as excinfo:
        render_mocked(
            "SELECT * FROM a",
            {"a": [{"x": 1}], "typo": mock_table([{"x": 1}], types={"x": "INT"})},
            source_dialect="postgres",
        )
    assert excinfo.value.unused == ("typo",)


@pytest.mark.parametrize("fn", [render_mocked, run_mocked])
def test_strict_does_not_raise_on_ignored_types(fn) -> None:
    # The rows decide the columns; types for others are ignored, strict or not.
    fn(
        "SELECT * FROM a",
        {"a": mock_table([{"x": 1}], types={"x": "INT", "y": "INT", "z": "TEXT"})},
        source_dialect="duckdb",
        strict=True,
    )
