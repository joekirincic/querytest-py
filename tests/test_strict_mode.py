from __future__ import annotations

import pytest

from querytest import render_mocked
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


def test_default_does_not_raise_on_dead_mock() -> None:
    out = render_mocked(
        "SELECT * FROM a",
        {"a": [{"x": 1}], "b": [{"y": 1}]},
        source_dialect="postgres",
    )
    assert "__qt_mock__a" in out
