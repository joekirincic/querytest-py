from __future__ import annotations

import datetime

import pytest

from querytest import QueryTestType
from querytest.cte import Column, resolve_mock
from querytest.errors import MissingSchemaError, MockShapeError

# --- shape/schema validation: resolve_mock owns these -----------------------
# These assert coherence failures. They target resolve_mock directly rather
# than build_cte, because the fault is in the mock's shape, not in emitting SQL.


def test_empty_rows_requires_schema() -> None:
    with pytest.raises(MissingSchemaError):
        resolve_mock("t", [])


def test_all_null_column_requires_schema() -> None:
    with pytest.raises(MissingSchemaError):
        resolve_mock("t", [{"id": None}, {"id": None}])


def test_row_shape_mismatch_raises() -> None:
    with pytest.raises(MockShapeError):
        resolve_mock("t", [{"a": 1}, {"a": 2, "b": 3}])


def test_partial_schema_unschemaed_all_null_still_errors() -> None:
    with pytest.raises(MissingSchemaError):
        resolve_mock(
            "t",
            [{"id": 1, "name": None}, {"id": 2, "name": None}],
            schema={"id": QueryTestType.BIGINT},
        )


def test_types_matching_no_column_error() -> None:
    # #109: `types` columns the rows lack are ignored (`schema` holds the
    # matched ones), but when none of them match it is an error.
    with pytest.raises(MockShapeError):
        resolve_mock("t", [{"id": 1}], schema={}, ignored=("ghost",))


def test_types_some_of_which_match_are_fine() -> None:
    cols = resolve_mock(
        "t", [{"id": 1}], schema={"id": QueryTestType.BIGINT}, ignored=("ghost",)
    )
    assert cols == [Column("id", QueryTestType.BIGINT)]


# --- positive resolution: the returned shape --------------------------------
# New coverage: resolve_mock's output was previously only observable indirectly,
# through the SQL build_cte emitted. Now the shape is a value we can assert on.


def test_columns_ordered_from_first_row() -> None:
    cols = resolve_mock("t", [{"b": 1, "a": 2}, {"b": 3, "a": 4}])
    assert cols == [Column("b", None), Column("a", None)]


def test_partial_schema_mixes_typed_and_inferred() -> None:
    cols = resolve_mock(
        "t",
        [{"id": 1, "name": "x"}],
        schema={"id": QueryTestType.BIGINT},
    )
    assert cols == [Column("id", QueryTestType.BIGINT), Column("name", None)]


def test_empty_rows_columns_from_schema_all_typed() -> None:
    cols = resolve_mock(
        "t",
        [],
        schema={"id": QueryTestType.BIGINT, "name": QueryTestType.TEXT},
    )
    assert cols == [
        Column("id", QueryTestType.BIGINT),
        Column("name", QueryTestType.TEXT),
    ]


def test_fully_schemaed_rows_resolve_all_types() -> None:
    # A value that can't render bare (a date) resolves fine — shape is valid;
    # renderability is build_cte's concern, checked elsewhere.
    cols = resolve_mock(
        "t",
        [{"d": datetime.date(2020, 1, 1)}],
        schema={"d": QueryTestType.DATE},
    )
    assert cols == [Column("d", QueryTestType.DATE)]
