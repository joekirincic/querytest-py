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
@pytest.mark.parametrize("schemas", [None, {"t": {"a": "VARCHAR"}}])
def test_a_value_with_no_text_form_is_unsupported(value: Any, schemas: Any) -> None:
    with pytest.raises(UnsupportedColumnError) as excinfo:
        render_mocked(SQL, {"t": [{"a": value}]}, "duckdb", schemas=schemas)

    assert excinfo.value.column == "a"
    assert excinfo.value.column_class == type(value).__name__
    assert "mock table 't' column 'a'" in str(excinfo.value)


def test_unsupported_in_a_large_mock_too() -> None:
    # Large mocks take the text-rendering path.
    rows = [{"a": i} for i in range(100)] + [{"a": b"x"}]

    with pytest.raises(UnsupportedColumnError) as excinfo:
        render_mocked(SQL, {"t": rows}, "duckdb", schemas={"t": {"a": "VARCHAR"}})

    assert excinfo.value.column == "a"


def test_analysis_stays_lazy_over_values() -> None:
    # The error comes when the mock is rendered, not when the plan is made.
    plan = analyze(SQL, {"t": [{"a": b"x"}]}, "duckdb")

    assert plan.mocked == {"t"}
    with pytest.raises(UnsupportedColumnError):
        plan.to_sql()


def test_values_with_a_text_form_still_need_only_a_schema() -> None:
    # A list is ambiguous without a schema, not unsupported: with one, its
    # text is a literal the engine can read.
    with pytest.raises(AmbiguousTypeError):
        render_mocked(SQL, {"t": [{"a": [1, 2]}]}, "duckdb")

    rows = run_mocked(
        SQL, {"t": [{"a": [1, 2]}]}, "duckdb", schemas={"t": {"a": "INT[]"}}
    )
    assert rows == [{"a": [1, 2]}]


# --- A schema column the mock lacks (the R package's wording) ------------------


def test_a_schema_column_the_mock_lacks_suggests_the_column() -> None:
    mocks = {"billing.orders": [{"amount": 1, "order_id": 1, "status": "a"}]}

    with pytest.raises(MockShapeError) as excinfo:
        render_mocked(
            "SELECT amount FROM billing.orders",
            mocks,
            "postgres",
            schemas={"billing.orders": {"amont": "INT"}},
        )

    assert str(excinfo.value) == (
        "`schemas` gives a type for a column that mock `billing.orders` does not "
        "have: `amont` (did you mean `amount`?). Its columns are `amount`, "
        "`order_id`, `status`."
    )
    assert excinfo.value.table == "billing.orders"
    assert excinfo.value.columns == ("amont",)


def test_every_schema_column_the_mock_lacks_is_named() -> None:
    with pytest.raises(MockShapeError) as excinfo:
        render_mocked(
            "SELECT a FROM t",
            {"t": [{"a": 1}]},
            "postgres",
            schemas={"t": {"zzz": "INT", "a": "INT", "yyy": "INT"}},
        )

    assert str(excinfo.value) == (
        "`schemas` gives a type for columns that mock `t` does not have: `zzz`, "
        "`yyy`. Its columns are `a`."
    )
    assert excinfo.value.columns == ("zzz", "yyy")


def test_mock_shape_error_pickles_with_its_attributes() -> None:
    error = MockShapeError("m", table="t", columns=("x",))
    copy = pickle.loads(pickle.dumps(error))

    assert (copy.table, copy.columns, str(copy)) == ("t", ("x",), "m")


# --- schemas ------------------------------------------------------------------


@pytest.mark.parametrize("schemas", [["x"], "orders", 3])
def test_schemas_not_a_dict(schemas: Any) -> None:
    with pytest.raises(InvalidSchemasError, match="`schemas` must be a dict"):
        render_mocked(SQL, MOCKS, "duckdb", schemas=schemas)


def test_a_bad_schema_type_is_an_invalid_schemas_error() -> None:
    with pytest.raises(InvalidSchemasError):
        render_mocked(SQL, MOCKS, "duckdb", schemas={"t": {"a": "NOT A TYPE"}})


def test_a_table_schema_that_is_not_a_dict() -> None:
    with pytest.raises(SchemaTypeError):
        render_mocked(SQL, MOCKS, "duckdb", schemas=_bad({"t": ["INT"]}))


def test_schema_types_are_unchanged() -> None:
    out = render_mocked(SQL, MOCKS, "duckdb", schemas={"t": {"a": QueryTestType.INT}})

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
