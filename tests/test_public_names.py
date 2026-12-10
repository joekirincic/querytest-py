"""The public names a wrapper needs (#18): querytest.normalize_key, and the
mock CTE names a rewrite used, on the plan."""

from __future__ import annotations

from typing import cast

import pytest
import sqlglot

import querytest
from querytest import MockKeyError, analyze, normalize_key


def test_normalize_key_is_exported() -> None:
    assert "normalize_key" in querytest.__all__
    assert querytest.normalize_key is normalize_key


@pytest.mark.parametrize(
    ("key", "dialect", "expected"),
    [
        ("Analytics.Orders", "postgres", "analytics.orders"),
        ('"Orders"', "postgres", "Orders"),
        ("Orders", "snowflake", "ORDERS"),
        ("`p.d.orders`", "bigquery", "p.d.orders"),
    ],
)
def test_normalize_key_folds_as_the_dialect_does(
    key: str, dialect: str, expected: str
) -> None:
    assert normalize_key(key, dialect) == expected


def test_normalized_keys_are_what_the_plan_reports() -> None:
    plan = analyze(
        "SELECT * FROM Analytics.Orders", {"analytics.ORDERS": [{"a": 1}]}, "postgres"
    )
    assert plan.mocked == frozenset({normalize_key("analytics.ORDERS", "postgres")})


def test_normalize_key_rejects_what_is_not_a_table_name() -> None:
    with pytest.raises(MockKeyError):
        normalize_key("orders AS o", "postgres")


def _injected_ctes(sql: str) -> list[str]:
    with_ = sqlglot.parse_one(sql, read="duckdb").args["with_"]
    return [cte.alias for cte in with_.expressions]


def test_mock_cte_names_are_the_names_the_rewrite_uses() -> None:
    plan = analyze(
        "SELECT * FROM analytics.orders o, a__b x, a.b y, real_t",
        {
            "analytics.orders": [{"x": 1}],
            "a__b": [{"y": 1}],
            "a.b": [{"z": 1}],
            "unused": [{"u": 1}],
        },
        "duckdb",
    )
    assert dict(plan.mock_cte_names) == {
        "analytics.orders": "__qt_mock__analytics__orders",
        "a__b": "__qt_mock__a__b",
        "a.b": "__qt_mock__a__b_2",
    }
    # Exactly the CTEs injected, for the mocked tables only (not the
    # passthrough real_t, not the unused mock).
    assert sorted(_injected_ctes(plan.to_sql())) == sorted(plan.mock_cte_names.values())
    assert set(plan.mock_cte_names) == plan.mocked


def test_a_clash_with_a_query_cte_is_reflected() -> None:
    plan = analyze(
        "WITH __qt_mock__t AS (SELECT 1 AS a) SELECT * FROM t, __qt_mock__t",
        {"t": [{"a": 2}]},
        "duckdb",
    )
    assert plan.mock_cte_names == {"t": "__qt_mock__t_2"}
    assert "__qt_mock__t_2" in _injected_ctes(plan.to_sql())


def test_mock_cte_names_are_read_only() -> None:
    plan = analyze("SELECT * FROM t", {"t": [{"a": 1}]}, "duckdb")
    with pytest.raises(TypeError):
        cast(dict, plan.mock_cte_names)["t"] = "x"
