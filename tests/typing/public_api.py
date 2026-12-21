"""Type-checked, never run: the public API as a type checker sees it (#31).

CI's `ty check` covers this file. It fails if querytest's annotations stop
accepting these ordinary calls, or stop giving their results a useful type.
"""

from collections.abc import Mapping, Sequence
from typing import Any, TypedDict, assert_type

import pandas as pd
import polars as pl

from querytest import (
    MockTable,
    QueryTestType,
    RewritePlan,
    Rows,
    SchemaType,
    analyze,
    assert_query_result,
    mock_table,
    render_mocked,
    run_mocked,
)


class Order(TypedDict):
    id: int
    amount: str


ORDERS: list[Order] = [{"id": 1, "amount": "19.99"}]
TYPES: dict[str, SchemaType] = {"id": QueryTestType.INT, "amount": "NUMERIC(18, 2)"}
REGISTRY: dict[str, dict[str, SchemaType]] = {"orders": TYPES}
READ_ONLY: Mapping[str, Sequence[Mapping[str, object]]] = {"orders": ORDERS}


def check() -> None:
    rows = run_mocked("SELECT id FROM orders", {"orders": ORDERS}, "postgres")
    assert_type(rows, Rows)
    # A Rows is a list of row dicts: code annotated for one still accepts it.
    as_list: list[dict[str, Any]] = rows
    assert_type(as_list[0], dict[str, Any])
    assert_type(rows[:1], Rows)
    assert_type(rows.columns, tuple[str, ...])

    sql = render_mocked("SELECT id FROM orders", READ_ONLY, "postgres")
    assert_type(sql, str)

    plan = analyze("SELECT id FROM orders", READ_ONLY, source_dialect="postgres")
    assert_type(plan, RewritePlan)
    assert_type(plan.to_sql("duckdb"), str)


def check_data_frames() -> None:
    # DataFrames go in as mocks and as `expected`, and come out of a result.
    rows = run_mocked("SELECT id FROM orders", {"orders": pd.DataFrame()}, "postgres")
    plan = analyze("SELECT id FROM orders", {"orders": pl.DataFrame()}, "postgres")
    assert_type(plan, RewritePlan)
    checked = assert_query_result(
        "SELECT id FROM orders", {"orders": ORDERS}, pl.DataFrame(), "postgres"
    )
    assert_type(checked, Rows)
    assert_type(rows.to_pandas(), pd.DataFrame)
    assert_type(rows.to_polars(dtypes={"id": pl.Int64}), pl.DataFrame)


def check_mock_table() -> None:
    # Types go with the mock; rows, frames and typed mocks mix in one dict.
    typed = mock_table(ORDERS, types=TYPES)
    assert_type(typed, MockTable)
    assert_type(typed.rows, tuple[Mapping[str, Any], ...])
    assert_type(typed.types, Mapping[str, SchemaType])
    mock_table(pd.DataFrame(), types=REGISTRY["orders"])
    mock_table(pl.DataFrame())
    mock_table([], types={"id": "INT"})
    mocks = {
        "orders": typed,
        "customers": [{"id": 1}],
        "events": pl.DataFrame(),
    }
    assert_type(run_mocked("SELECT 1", mocks, "postgres"), Rows)
    assert_type(render_mocked("SELECT 1", {"orders": typed}, "postgres"), str)
    plan = analyze("SELECT 1", {"orders": typed}, "postgres")
    assert_type(plan.ignored_types, Mapping[str, tuple[str, ...]])
    assert_query_result("SELECT 1", {"orders": typed}, [], "postgres")
