"""Malformed input raises querytest's own errors (#32), in classes that match
the R package's (#48): `ParseError`, `InvalidArgumentError`,
`InvalidMocksError`, `InvalidSchemasError` and `UnsupportedColumnError`.
"""

from __future__ import annotations

import pickle
import sqlite3
from typing import Any

import pytest
import sqlglot.errors

from querytest import (
    AmbiguousTypeError,
    InvalidArgumentError,
    InvalidMocksError,
    InvalidSchemasError,
    MockShapeError,
    ParseError,
    QuerytestError,
    QueryTestType,
    SchemaTypeError,
    UnsupportedColumnError,
    analyze,
    mock_table,
    render_mocked,
    run_mocked,
)

SQL = "SELECT a FROM t"
MOCKS = {"t": [{"a": 1}]}


def _bad(value: Any) -> Any:
    """Pass `value` where the signature wants another type, on purpose."""
    return value


class NoText:
    """A class with neither __str__ nor __repr__ of its own."""


# --- Every new class is a QuerytestError -------------------------------------


@pytest.mark.parametrize(
    "cls",
    [
        ParseError,
        InvalidArgumentError,
        InvalidMocksError,
        InvalidSchemasError,
        UnsupportedColumnError,
    ],
)
def test_new_classes_are_querytest_errors(cls: type) -> None:
    assert issubclass(cls, QuerytestError)


def test_classes_keep_the_exceptions_raised_before() -> None:
    # What 0.2.0 raised for the same input still catches it.
    assert issubclass(ParseError, sqlglot.errors.ParseError)
    assert issubclass(InvalidArgumentError, ValueError)  # unknown dialect
    assert issubclass(InvalidArgumentError, TypeError)  # wrong type
    assert issubclass(SchemaTypeError, InvalidSchemasError)
    assert issubclass(SchemaTypeError, ValueError)


# --- #32's table, row by row --------------------------------------------------


def test_rows_given_as_one_dict() -> None:
    with pytest.raises(InvalidMocksError, match=r"mock table 't' .*not a dict"):
        render_mocked(SQL, _bad({"t": {"a": 1}}), "duckdb")


@pytest.mark.parametrize("mocks", [[{"a": 1}], ("t",), None, 3])
def test_mocks_not_a_dict(mocks: Any) -> None:
    with pytest.raises(InvalidMocksError, match="`mocks` must be a dict"):
        render_mocked(SQL, mocks, "duckdb")


def test_mocks_given_as_a_list_of_rows_says_how_to_key_them() -> None:
    with pytest.raises(InvalidMocksError, match="Key the rows by table name"):
        render_mocked(SQL, _bad([{"a": 1}]), "duckdb")


def test_rows_given_as_tuples() -> None:
    with pytest.raises(InvalidMocksError, match=r"row 0 .*not a tuple"):
        render_mocked(SQL, _bad({"t": [(1,)]}), "duckdb")


def test_rows_given_as_a_string() -> None:
    with pytest.raises(InvalidMocksError, match="not a str"):
        render_mocked(SQL, _bad({"t": "a"}), "duckdb")


def test_rows_may_be_any_sequence_of_mappings() -> None:
    # The annotations promise any Sequence of Mappings (#31), not just a list.
    from collections import UserList
    from types import MappingProxyType

    rows = UserList([MappingProxyType({"a": 1})])

    assert run_mocked(SQL, {"t": rows}, "duckdb") == [{"a": 1}]


def test_sql_and_mocks_swapped() -> None:
    with pytest.raises(InvalidArgumentError, match="swap `sql` and `mocks`") as e:
        render_mocked(MOCKS, SQL, "duckdb")  # ty: ignore[invalid-argument-type]
    assert e.value.argument == "sql"


def test_sql_not_a_string() -> None:
    with pytest.raises(InvalidArgumentError, match="`sql` must be a string"):
        analyze(None, MOCKS, "duckdb")  # ty: ignore[invalid-argument-type]


def test_syntax_error_is_a_parse_error_without_colour_codes() -> None:
    with pytest.raises(ParseError) as excinfo:
        render_mocked("SELEC a FROM t", {}, "duckdb")

    message = str(excinfo.value)
    assert "\x1b" not in message
    assert message.startswith("`sql` could not be parsed as duckdb SQL:")
    assert "SELEC a FROM t" in message
    # The original stays reachable, with its colour codes.
    cause = excinfo.value.__cause__
    assert isinstance(cause, sqlglot.errors.ParseError)
    assert "\x1b[4m" in str(cause)
    assert excinfo.value.errors == cause.errors


def test_a_tokenizer_error_is_a_parse_error() -> None:
    with pytest.raises(ParseError) as excinfo:
        analyze("SELECT 'unterminated FROM t", {}, "duckdb")

    assert isinstance(excinfo.value.__cause__, sqlglot.errors.TokenError)


def test_empty_sql_is_a_parse_error() -> None:
    with pytest.raises(ParseError):
        analyze("", {}, "duckdb")


def test_parse_error_is_still_a_sqlglot_parse_error() -> None:
    with pytest.raises(sqlglot.errors.ParseError):
        analyze("SELEC a FROM t", {}, "duckdb")


@pytest.mark.parametrize(
    ("given", "suggested"),
    [
        ("pg", '"postgres"'),  # an alias
        ("postgresql", '"postgres"'),
        ("mssql", '"tsql"'),
        ("sqlserver", '"tsql"'),
        ("Postgres", '"postgres"'),  # a case slip
        ("DuckDB", '"duckdb"'),
        ("postgress", '"postgres"'),  # a close spelling
        ("snowflak", '"snowflake"'),
    ],
)
def test_unknown_dialect_suggests_the_nearest_name(given: str, suggested: str) -> None:
    with pytest.raises(InvalidArgumentError) as excinfo:
        render_mocked(SQL, MOCKS, given)

    message = str(excinfo.value)
    assert message.startswith(
        f'`source_dialect` is "{given}", which is not a dialect name querytest '
        "knows. "
        f"Did you mean {suggested}"
    )
    assert excinfo.value.argument == "source_dialect"
    assert excinfo.value.dialect == given


def test_unknown_dialect_points_at_the_list_of_names() -> None:
    with pytest.raises(InvalidArgumentError) as excinfo:
        analyze(SQL, MOCKS, "pg")

    assert str(excinfo.value).endswith(
        " The accepted names are listed at "
        "https://joekirincic.github.io/querytest-py/user-guide/dialects.html"
        "#dialect-names."
    )
    assert "sqlglot" not in str(excinfo.value)


def test_unknown_setting_points_at_the_list_of_settings() -> None:
    with pytest.raises(InvalidArgumentError) as excinfo:
        analyze(SQL, MOCKS, "duckdb, bogus = 1")

    assert str(excinfo.value).endswith("dialects.html#settings.")


def test_unknown_dialect_with_nothing_near_suggests_nothing() -> None:
    with pytest.raises(InvalidArgumentError) as excinfo:
        analyze(SQL, MOCKS, "zzzzzzzzzz")

    assert "Did you mean" not in str(excinfo.value)


def test_unknown_dialect_setting() -> None:
    with pytest.raises(InvalidArgumentError, match="bogus") as excinfo:
        analyze(SQL, MOCKS, "duckdb, bogus = 1")

    assert isinstance(excinfo.value.__cause__, ValueError)
    assert excinfo.value.argument == "source_dialect"


def test_dialect_not_a_string() -> None:
    with pytest.raises(InvalidArgumentError, match="must be a dialect name"):
        analyze(SQL, MOCKS, 3)  # ty: ignore[invalid-argument-type]


def test_a_sqlglot_dialect_object_is_still_accepted() -> None:
    from sqlglot.dialects.duckdb import DuckDB

    assert analyze(SQL, MOCKS, DuckDB).mocked == {"t"}  # ty: ignore[invalid-argument-type]


def test_unknown_dialect_on_run_mocked_is_caught_before_the_connection() -> None:
    with pytest.raises(InvalidArgumentError, match='Did you mean "postgres"'):
        run_mocked(SQL, MOCKS, "pg")


@pytest.mark.parametrize("method", ["to_sql", "translation_gaps"])
def test_unknown_target_dialect_on_the_plan(method: str) -> None:
    plan = analyze(SQL, MOCKS, "postgres")

    with pytest.raises(InvalidArgumentError, match='Did you mean "tsql"') as excinfo:
        getattr(plan, method)("mssql")

    assert excinfo.value.argument == "target_dialect"


def test_valid_names_and_settings_still_work() -> None:
    plan = analyze(SQL, MOCKS, "duckdb, normalization_strategy = case_sensitive")

    assert plan.to_sql("postgres")
    assert plan.translation_gaps("sqlite") == frozenset()


# --- Mock column names and values ---------------------------------------------


@pytest.mark.parametrize("name", [1, ""])
def test_a_column_name_that_is_not_a_non_empty_string(name: Any) -> None:
    with pytest.raises(MockShapeError, match="non-empty strings"):
        render_mocked(SQL, {"t": [{name: 1}]}, "duckdb")


@pytest.mark.parametrize(
    "value", [b"x", bytearray(b"x"), {1, 2}, frozenset({1}), object(), NoText()]
)
@pytest.mark.parametrize("types", [None, {"a": "VARCHAR"}])
def test_a_value_with_no_text_form_is_unsupported(value: Any, types: Any) -> None:
    with pytest.raises(UnsupportedColumnError) as excinfo:
        render_mocked(SQL, {"t": mock_table([{"a": value}], types=types)}, "duckdb")

    assert excinfo.value.column == "a"
    assert excinfo.value.column_class == type(value).__name__
    assert "mock table 't' column 'a'" in str(excinfo.value)


def test_unsupported_in_a_large_mock_too() -> None:
    # Large mocks take the text-rendering path.
    rows = [{"a": i} for i in range(100)] + [{"a": b"x"}]

    with pytest.raises(UnsupportedColumnError) as excinfo:
        render_mocked(SQL, {"t": mock_table(rows, types={"a": "VARCHAR"})}, "duckdb")

    assert excinfo.value.column == "a"


def test_analysis_stays_lazy_over_values() -> None:
    # The error comes when the mock is rendered, not when the plan is made.
    plan = analyze(SQL, {"t": [{"a": b"x"}]}, "duckdb")

    assert plan.mocked == {"t"}
    with pytest.raises(UnsupportedColumnError):
        plan.to_sql()


def test_values_with_a_text_form_still_need_only_a_type() -> None:
    # A list is ambiguous without a type, not unsupported: with one, its
    # text is a literal the engine can read.
    with pytest.raises(AmbiguousTypeError):
        render_mocked(SQL, {"t": [{"a": [1, 2]}]}, "duckdb")

    rows = run_mocked(
        SQL, {"t": mock_table([{"a": [1, 2]}], types={"a": "INT[]"})}, "duckdb"
    )
    assert rows == [{"a": [1, 2]}]


# --- `types` columns the mock lacks (#109) -------------------------------------


def test_types_matching_no_column_of_the_rows_raise() -> None:
    # Before #109 any `schemas` column the rows lacked raised. Now the rows
    # decide the columns and the rest are ignored, unless none match: then
    # they are likely another table's types.
    rows = [{"amount": 1, "order_id": 1, "status": "a"}]

    with pytest.raises(MockShapeError) as excinfo:
        render_mocked(
            "SELECT amount FROM billing.orders",
            {"billing.orders": mock_table(rows, types={"amont": "INT", "id": "INT"})},
            "postgres",
        )

    assert str(excinfo.value) == (
        "`types` of mock `billing.orders` names none of its columns: `amont`, "
        "`id`. Its columns are `amount`, `order_id`, `status`. Check that these "
        "are this table's types, and that each name is one the source dialect "
        "resolves to the column, case included."
    )
    assert excinfo.value.table == "billing.orders"
    assert excinfo.value.columns == ("amont", "id")


def test_types_columns_the_mock_lacks_are_ignored() -> None:
    plan = analyze(
        "SELECT a FROM t",
        {
            "t": mock_table(
                [{"a": 1}], types={"zzz": "INT", "a": "BIGINT", "yyy": "INT"}
            )
        },
        "postgres",
    )

    assert "CAST(1 AS BIGINT) AS a" in plan.to_sql()
    assert dict(plan.ignored_types) == {"t": ("zzz", "yyy")}


def test_mock_shape_error_pickles_with_its_attributes() -> None:
    error = MockShapeError("m", table="t", columns=("x",))
    copy = pickle.loads(pickle.dumps(error))

    assert (copy.table, copy.columns, str(copy)) == ("t", ("x",), "m")


# --- types ------------------------------------------------------------------


@pytest.mark.parametrize("schemas", [["x"], "orders", 3])
def test_schemas_of_any_shape_is_the_removed_argument(schemas: Any) -> None:
    # Before #109 a malformed `schemas` was an InvalidSchemasError; now any
    # `schemas` is an argument that no longer exists.
    with pytest.raises(InvalidArgumentError, match="no longer takes `schemas`"):
        render_mocked(SQL, MOCKS, "duckdb", **{"schemas": schemas})


def test_a_bad_type_is_an_invalid_schemas_error() -> None:
    table = mock_table([{"a": 1}], types={"a": "NOT A TYPE"})
    with pytest.raises(InvalidSchemasError):
        render_mocked(SQL, {"t": table}, "duckdb")


@pytest.mark.parametrize("types", [["INT"], "INT", 3])
def test_types_that_are_not_a_dict(types: Any) -> None:
    with pytest.raises(SchemaTypeError):
        mock_table([{"a": 1}], types=_bad(types))


@pytest.mark.parametrize("name", [1, ""])
def test_a_types_column_name_that_is_not_a_non_empty_string(name: Any) -> None:
    with pytest.raises(MockShapeError, match="non-empty strings"):
        mock_table([], types=_bad({name: "INT"}))


def test_types_are_unchanged() -> None:
    out = render_mocked(
        SQL, {"t": mock_table([{"a": 1}], types={"a": QueryTestType.INT})}, "duckdb"
    )

    assert "CAST(1 AS INT)" in out


# --- Attributes survive pickling (pytest-xdist, multiprocessing) --------------


@pytest.mark.parametrize(
    "error",
    [
        InvalidArgumentError("m", argument="source_dialect", dialect="pg"),
        UnsupportedColumnError("m", column="a", column_class="bytes"),
        InvalidMocksError("m"),
        InvalidSchemasError("m"),
    ],
)
def test_pickling_keeps_message_and_attributes(error: Exception) -> None:
    copy = pickle.loads(pickle.dumps(error))

    assert type(copy) is type(error)
    assert str(copy) == "m"
    assert vars(copy) == vars(error)


def test_parse_error_pickles() -> None:
    with pytest.raises(ParseError) as excinfo:
        analyze("SELEC a FROM t", {}, "duckdb")

    copy = pickle.loads(pickle.dumps(excinfo.value))
    assert type(copy) is ParseError
    assert str(copy) == str(excinfo.value)


# --- Nothing runs on bad input --------------------------------------------------


def test_bad_input_is_refused_before_anything_runs() -> None:
    executed: list[str] = []
    conn = sqlite3.connect(":memory:")
    conn.set_trace_callback(executed.append)
    try:
        with pytest.raises(InvalidMocksError):
            run_mocked(SQL, _bad({"t": {"a": 1}}), "sqlite", connection=conn)
    finally:
        conn.close()

    assert executed == []
