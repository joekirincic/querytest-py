from __future__ import annotations

import datetime

import pytest
from sqlglot import exp

from querytest import SqlglotType
from querytest.cte import _encode_column, build_cte
from querytest.errors import AmbiguousTypeError

# Shape/schema validation (MockShapeError, MissingSchemaError) is exercised
# against resolve_mock in test_resolve.py. This file covers emission: how
# build_cte renders a resolved shape, and how _encode_column pins types.


def test_enum_has_common_types() -> None:
    assert SqlglotType.BIGINT
    assert SqlglotType.TEXT
    assert SqlglotType.BOOLEAN
    assert SqlglotType.DATE


def test_first_row_cast_per_dialect() -> None:
    cte = build_cte(
        "t",
        [{"id": 1}, {"id": 2}],
        schema={"id": SqlglotType.BIGINT},
    )
    pg = cte.sql(dialect="postgres")
    sl = cte.sql(dialect="sqlite")
    assert "CAST(1 AS BIGINT)" in pg
    # sqlite renders BIGINT as INTEGER
    assert "CAST(1 AS" in sl


def test_unsupported_value_without_schema_raises() -> None:
    import datetime

    with pytest.raises(AmbiguousTypeError):
        build_cte("t", [{"d": datetime.date(2020, 1, 1)}])


def test_unsupported_value_with_schema_works() -> None:
    import datetime

    cte = build_cte(
        "t",
        [{"d": datetime.date(2020, 1, 1)}],
        schema={"d": SqlglotType.DATE},
    )
    sql = cte.sql(dialect="postgres")
    assert "CAST('2020-01-01' AS DATE)" in sql


def test_partial_schema_infers_remaining_columns() -> None:
    cte = build_cte(
        "t",
        [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}],
        schema={"id": SqlglotType.BIGINT},
    )
    sql = cte.sql(dialect="postgres")
    assert "CAST(1 AS BIGINT) AS id" in sql
    assert "'a' AS name" in sql
    assert "'b' AS name" in sql


def test_partial_schema_with_unsupported_value_in_unschemaed_col_errors() -> None:
    import datetime

    with pytest.raises(AmbiguousTypeError):
        build_cte(
            "t",
            [{"id": 1, "d": datetime.date(2020, 1, 1)}],
            schema={"id": SqlglotType.BIGINT},
        )


# --- _encode_column: value rendering + first-row type-pinning ---------------


def test_encode_column_casts_every_row() -> None:
    # Every value is CAST to the target type. Casting only the first row let
    # DuckDB widen the UNION column to VARCHAR when later rows rendered as string
    # literals — see test_run_mocked_duckdb.test_multi_row_typed_column_keeps_type.
    exprs = _encode_column([1, 2, 3], SqlglotType.BIGINT)
    assert all(isinstance(e, exp.Cast) for e in exprs)
    assert exprs[0].sql(dialect="postgres") == "CAST(1 AS BIGINT)"
    assert exprs[1].sql(dialect="postgres") == "CAST(2 AS BIGINT)"


def test_encode_column_no_type_bare_literals() -> None:
    exprs = _encode_column([1, "a", None], None)
    assert not any(isinstance(e, exp.Cast) for e in exprs)
    assert exprs[0].sql() == "1"
    assert exprs[1].sql() == "'a'"
    assert isinstance(exprs[2], exp.Null)


def test_encode_column_bool_not_rendered_as_number() -> None:
    # bool is a subclass of int; it must render as a boolean, not 1/0.
    exprs = _encode_column([True, False], None)
    assert all(isinstance(e, exp.Boolean) for e in exprs)


def test_encode_column_no_type_unrenderable_raises() -> None:
    with pytest.raises(AmbiguousTypeError):
        _encode_column([datetime.date(2020, 1, 1)], None)


def test_encode_column_coerces_wider_inputs_under_type() -> None:
    exprs = _encode_column(
        [datetime.date(2020, 1, 1), datetime.date(2021, 1, 1)], SqlglotType.DATE
    )
    # Both rows CAST — the string literal is pinned to DATE on every branch.
    assert exprs[0].sql(dialect="postgres") == "CAST('2020-01-01' AS DATE)"
    assert exprs[1].sql(dialect="postgres") == "CAST('2021-01-01' AS DATE)"


def test_encode_column_single_none_is_typed_null() -> None:
    # The empty-table cell: one synthetic NULL row, cast to pin the type.
    exprs = _encode_column([None], SqlglotType.DATE)
    assert len(exprs) == 1
    assert exprs[0].sql(dialect="postgres") == "CAST(NULL AS DATE)"


def test_encode_column_empty_values_is_empty() -> None:
    assert _encode_column([], SqlglotType.BIGINT) == []
    assert _encode_column([], None) == []
