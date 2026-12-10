from __future__ import annotations

import pytest

from querytest import QueryTestType, analyze, render_mocked, run_mocked
from querytest.errors import UnmockedTableError, UnusedSchemaError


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


def test_default_does_not_raise_on_dead_mock() -> None:
    out = render_mocked(
        "SELECT * FROM a",
        {"a": [{"x": 1}], "b": [{"y": 1}]},
        source_dialect="postgres",
    )
    assert "__qt_mock__a" in out


# --- #13: unused schemas ----------------------------------------------------


def test_plan_reports_unused_schemas() -> None:
    plan = analyze(
        "SELECT * FROM orders",
        {"orders": [{"id": 1}]},
        source_dialect="postgres",
        schemas={
            "orders": {"id": QueryTestType.INT},
            "Ordrs": {"id": QueryTestType.INT},
        },
    )
    assert plan.unused_schemas == frozenset({"ordrs"})
    assert plan.unused_mocks == frozenset()


def test_schema_for_a_mock_that_matched_no_table_is_not_unused() -> None:
    # The mock itself is unused (and strict says so); its schema has a mock.
    plan = analyze(
        "SELECT * FROM a",
        {"a": [{"x": 1}], "b": [{"y": 1}]},
        source_dialect="postgres",
        schemas={"b": {"y": QueryTestType.INT}},
    )
    assert plan.unused_schemas == frozenset()
    assert plan.unused_mocks == frozenset({"b"})


def test_unused_schema_is_allowed_without_strict() -> None:
    out = render_mocked(
        "SELECT * FROM a",
        {"a": [{"x": 1}]},
        source_dialect="postgres",
        schemas={"typo": {"x": QueryTestType.INT}},
    )
    assert "__qt_mock__a" in out


@pytest.mark.parametrize("fn", [render_mocked, run_mocked])
def test_strict_raises_on_unused_schema(fn) -> None:
    with pytest.raises(UnusedSchemaError) as excinfo:
        fn(
            "SELECT * FROM a",
            {"a": [{"x": 1}]},
            source_dialect="duckdb",
            schemas={"typo": {"x": QueryTestType.INT}, "b": {"x": QueryTestType.INT}},
            strict=True,
        )
    assert str(excinfo.value) == (
        "strict mode: schema keys with no mock of that name: b, typo"
    )
