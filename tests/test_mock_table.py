"""Column types travel with their mock: `mock_table(rows, types=...)`, and the
`schemas` argument is gone (#109)."""

from __future__ import annotations

import copy
import datetime
import inspect
import pickle
from decimal import Decimal
from typing import Any, cast

import numpy as np
import pandas as pd
import polars as pl
import pytest

import querytest
from querytest import (
    InvalidArgumentError,
    InvalidMocksError,
    InvalidSchemasError,
    MissingSchemaError,
    MockShapeError,
    MockTable,
    QueryTestType,
    SchemaTypeError,
    UnsupportedColumnError,
    analyze,
    assert_query_result,
    mock_table,
    render_mocked,
    run_mocked,
)

# The issue's example: one dict of types for the warehouse.
WAREHOUSE = {
    "sales.orders": {
        "id": "BIGINT",
        "customer_id": "BIGINT",
        "amount": "DECIMAL(12,2)",
        "placed_at": "TIMESTAMP",
        "status": "VARCHAR",
    },
    "crm.customers": {
        "id": "BIGINT",
        "email": "VARCHAR",
        "region": "VARCHAR",
        "is_vip": "BOOLEAN",
    },
}
TOTALS = (
    "SELECT customer_id, SUM(amount) AS total FROM sales.orders GROUP BY customer_id"
)
ORDERS = [{"customer_id": 1, "amount": 10}, {"customer_id": 1, "amount": 5}]


def typed(table: str, rows: Any) -> dict[str, MockTable]:
    """The registry helper the docs recommend."""
    return {table: mock_table(rows, types=WAREHOUSE[table])}


# --- A registry entry for a mock with some of the table's columns -----------


def test_a_full_registry_entry_types_a_mock_with_some_of_its_columns() -> None:
    rows = run_mocked(TOTALS, typed("sales.orders", ORDERS), "postgres")

    assert rows == [{"customer_id": 1, "total": Decimal("15.00")}]
    assert type(rows[0]["total"]) is Decimal


def test_the_registry_helper_combines_with_plain_mocks() -> None:
    sql = (
        "SELECT c.region, SUM(o.amount) AS total FROM sales.orders AS o "
        "JOIN crm.customers AS c ON c.id = o.customer_id GROUP BY c.region"
    )
    mocks = {
        **typed("sales.orders", ORDERS),
        "crm.customers": [{"id": 1, "region": "EU"}],
    }

    assert run_mocked(sql, mocks, "postgres") == [
        {"region": "EU", "total": Decimal("15.00")}
    ]


# --- The behaviour table ------------------------------------------------------


def test_a_column_in_rows_and_types_uses_the_given_type() -> None:
    sql = render_mocked(
        "SELECT a FROM t",
        {"t": mock_table([{"a": 1}], types={"a": "BIGINT"})},
        "duckdb",
    )
    assert "CAST(1 AS BIGINT) AS a" in sql


def test_a_column_in_rows_only_is_inferred() -> None:
    sql = render_mocked(
        "SELECT * FROM t",
        {"t": mock_table([{"a": 1, "b": 0.5}], types={"a": "BIGINT"})},
        "duckdb",
    )
    assert "CAST(1 AS BIGINT) AS a" in sql
    assert "CAST(0.5 AS DOUBLE) AS b" in sql


def test_a_column_in_types_only_is_ignored() -> None:
    plan = analyze(
        "SELECT * FROM t",
        {"t": mock_table([{"a": 1}], types={"a": "BIGINT", "zz": "DATE"})},
        "duckdb",
    )
    sql = plan.to_sql()

    assert "zz" not in sql
    assert dict(plan.ignored_types) == {"t": ("zz",)}
    assert run_mocked("SELECT * FROM t", {"t": mock_table([{"a": 1}])}, "duckdb") == [
        {"a": 1}
    ]


def test_an_empty_mock_takes_every_column_of_its_types() -> None:
    # Deliberately asymmetric: with no rows there is nothing else to take the
    # columns from, so a full registry entry gives the whole table.
    rows = run_mocked(
        "SELECT * FROM sales.orders", typed("sales.orders", []), "postgres"
    )

    assert rows == []
    assert rows.columns == ("id", "customer_id", "amount", "placed_at", "status")


def test_an_empty_mock_is_typed_by_its_types() -> None:
    sql = render_mocked(
        "SELECT * FROM o",
        {"o": mock_table([], types={"amount": "DECIMAL(12, 2)", "id": "INT"})},
        "duckdb",
    )
    assert (
        "SELECT CAST(NULL AS DECIMAL(12, 2)) AS amount, CAST(NULL AS INT) AS id "
        "WHERE FALSE"
    ) in sql


def test_an_all_null_column_with_no_matching_type_needs_one() -> None:
    with pytest.raises(MissingSchemaError, match="column 'note' is all NULL"):
        render_mocked(
            "SELECT * FROM t",
            {"t": mock_table([{"a": 1, "note": None}], types={"a": "INT"})},
            "duckdb",
        )


def test_types_matching_none_of_the_columns_raise() -> None:
    # The wrong table's types.
    with pytest.raises(MockShapeError) as excinfo:
        render_mocked(
            TOTALS,
            {"sales.orders": mock_table(ORDERS, types=WAREHOUSE["crm.customers"])},
            "postgres",
        )

    assert str(excinfo.value).startswith(
        "`types` of mock `sales.orders` names none of its columns: `id`, `email`, "
        "`region`, `is_vip`. Its columns are `customer_id`, `amount`."
    )
    assert excinfo.value.table == "sales.orders"
    assert excinfo.value.columns == ("id", "email", "region", "is_vip")


def test_matching_none_is_not_checked_for_a_mock_with_no_rows() -> None:
    # Its columns come from `types`, so they all match.
    plan = analyze(
        "SELECT * FROM t", {"t": mock_table([], types={"x": "INT"})}, "postgres"
    )
    assert "CAST(NULL AS INT) AS x" in plan.to_sql()


def test_a_misspelled_column_with_values_is_inferred_and_reported() -> None:
    # What the issue gives up: the type is ignored and the value inferred,
    # and analyze() shows it.
    plan = analyze(
        "SELECT amount FROM t",
        {
            "t": mock_table(
                [{"id": 1, "amount": 10}], types={"id": "INT", "amout": "DECIMAL(12,2)"}
            )
        },
        "postgres",
    )
    assert "10 AS amount" in plan.to_sql()
    assert dict(plan.ignored_types) == {"t": ("amout",)}


# --- Identifier folding -------------------------------------------------------


def test_snowflake_upper_case_types_match_lower_case_rows() -> None:
    # A registry copied from Snowflake's information_schema.
    registry = {"ID": "NUMBER(38,0)", "AMOUNT": "NUMBER(12,2)", "STATUS": "VARCHAR"}
    plan = analyze(
        "SELECT SUM(amount) AS total FROM orders",
        {"orders": mock_table([{"amount": "10.5"}, {"amount": "5"}], types=registry)},
        "snowflake",
    )

    assert "CAST('10.5' AS DECIMAL(12, 2)) AS amount" in plan.to_sql()
    # Keyed by normalized name, which Snowflake folds to upper case.
    assert dict(plan.ignored_types) == {"ORDERS": ("ID", "STATUS")}
    assert run_mocked(
        "SELECT SUM(amount) AS total FROM orders",
        {"orders": mock_table([{"amount": "10.5"}, {"amount": "5"}], types=registry)},
        "snowflake",
    ) == [{"total": Decimal("15.50")}]


def test_the_row_key_spelling_is_the_column_name() -> None:
    # `AMOUNT` and `amount` are one column on Postgres; the rows name it.
    sql = render_mocked(
        "SELECT amount FROM t",
        {"t": mock_table([{"amount": 1}], types={"AMOUNT": "BIGINT"})},
        "postgres",
    )
    assert "CAST(1 AS BIGINT) AS amount" in sql


@pytest.mark.parametrize(
    ("dialect", "row_key", "type_name", "matches"),
    [
        # Postgres folds unquoted names to lower case and keeps quoted ones.
        ("postgres", "amount", "AMOUNT", True),
        ("postgres", "amount", '"amount"', True),
        ("postgres", "amount", '"Amount"', False),
        ("postgres", '"Amount"', '"Amount"', True),
        # A name as information_schema lists it types the quoted column.
        ("postgres", '"Amount"', "Amount", True),
        # Snowflake folds to upper case.
        ("snowflake", "amount", "AMOUNT", True),
        ("snowflake", "amount", '"AMOUNT"', True),
        ("snowflake", "amount", '"amount"', False),
        # A case-sensitive dialect setting keeps the case.
        ("duckdb, normalization_strategy = case_sensitive", "amount", "Amount", False),
        ("duckdb, normalization_strategy = case_sensitive", "Amount", "Amount", True),
        # DuckDB matches quoted names case-insensitively too.
        ("duckdb", "amount", '"Amount"', True),
        # A name that can't be bare is quoted, so its case is kept.
        ("postgres", "order id", "Order Id", False),
        ("postgres", "order id", "order id", True),
        # The MySQL family resolves column names case-insensitively, quoted
        # or not, though sqlglot folds its identifiers as case-sensitive.
        ("mysql", "amount", "AMOUNT", True),
        ("mysql", "amount", '"AMOUNT"', True),
        ("mysql", "Amount", "aMOUNT", True),
        ("doris", "amount", "Amount", True),
        ("starrocks", "amount", "AMOUNT", True),
        ("singlestore", "amount", "AMOUNT", True),
        # ClickHouse and Fabric resolve column names by exact case.
        ("clickhouse", "amount", "AMOUNT", False),
        ("clickhouse", "Amount", "Amount", True),
        ("fabric", "amount", "AMOUNT", False),
        ("fabric", "amount", "amount", True),
    ],
)
def test_types_names_match_as_the_dialect_resolves_identifiers(
    dialect: str, row_key: str, type_name: str, matches: bool
) -> None:
    plan = analyze(
        "SELECT * FROM t",
        {
            "t": mock_table(
                [{row_key: 1, "other": 2}],
                types={type_name: "DECIMAL(10, 3)", "other": "BIGINT"},
            )
        },
        dialect,
    )
    # Rendered, so the type is seen to apply or not, not only reported.
    sql = plan.to_sql("duckdb")
    assert "CAST(2 AS BIGINT)" in sql
    if matches:
        assert "CAST(1 AS DECIMAL(10, 3))" in sql
        assert dict(plan.ignored_types) == {}
    else:
        assert "DECIMAL(10, 3)" not in sql
        assert list(plan.ignored_types.values()) == [(type_name,)]


# --- Names as information_schema lists them (review of #109) -----------------


def test_a_registry_name_types_a_quoted_mixed_case_column() -> None:
    # information_schema lists the column `"createdAt"` as createdAt; read
    # bare that folds to createdat on Postgres, but the exact name matches.
    rows = [{'"createdAt"': "2024-01-01 10:00:00", "id": 1}]
    types = {"id": "INT", "createdAt": "TIMESTAMP(3)", "email": "TEXT"}
    mocks = {"users": mock_table(rows, types=types)}
    sql = 'SELECT id, "createdAt" FROM users'

    assert run_mocked(sql, mocks, "postgres") == [
        {"id": 1, "createdAt": datetime.datetime(2024, 1, 1, 10, 0)}
    ]
    assert dict(analyze(sql, mocks, "postgres").ignored_types) == {"users": ("email",)}


BB = {"Bb": "DECIMAL(10, 3)", "bb": "BIGINT", "id": "INT"}


@pytest.mark.parametrize(
    ("row_keys", "expected", "ignored"),
    [
        # Neither column: both names ignored, and no error.
        (["id"], [], ("Bb", "bb")),
        # The quoted column only: `Bb` names it exactly.
        (['"Bb"'], ['CAST(1 AS DECIMAL(10, 3)) AS "Bb"'], ("bb",)),
        # The bare column only: `bb` is written the same way; `Bb` would
        # resolve to it bare, but means the other column quoted.
        (["bb"], ["CAST(1 AS BIGINT) AS bb"], ("Bb",)),
        # Both: each name types its own column.
        (
            ['"Bb"', "bb"],
            ['CAST(1 AS DECIMAL(10, 3)) AS "Bb"', "CAST(1 AS BIGINT) AS bb"],
            (),
        ),
    ],
)
def test_a_postgres_registry_with_columns_differing_in_case(
    row_keys: list[str], expected: list[str], ignored: tuple[str, ...]
) -> None:
    row: dict[str, Any] = dict.fromkeys(row_keys, 1) | {"id": 1}
    plan = analyze("SELECT * FROM t", {"t": mock_table([row], types=BB)}, "postgres")
    sql = plan.to_sql()
    for expected_cast in expected:
        assert expected_cast in sql
    assert sql.count("DECIMAL") == sum("DECIMAL" in c for c in expected)
    assert dict(plan.ignored_types) == ({"t": ignored} if ignored else {})


def test_the_folded_match_wins_over_the_exact_name() -> None:
    # `Bb` read bare is `bb`, which the rows have: that is how the query
    # would read it unquoted, so it goes there, not to `"Bb"`.
    plan = analyze(
        "SELECT * FROM t",
        {"t": mock_table([{'"Bb"': 1, "bb": 2}], types={"Bb": "BIGINT"})},
        "postgres",
    )
    assert "CAST(2 AS BIGINT) AS bb" in plan.to_sql()
    assert '1 AS "Bb"' in plan.to_sql()


def test_an_empty_mock_with_names_folding_together_still_raises() -> None:
    # With no rows both would be emitted as columns, and bare they are one.
    with pytest.raises(InvalidSchemasError) as excinfo:
        analyze("SELECT * FROM t", {"t": mock_table([], types=BB)}, "postgres")
    assert str(excinfo.value) == (
        "mock table 't': `types` names 'Bb' and 'bb' are the same column in "
        "postgres, 'bb'; keep only one of them, or write the one that names a "
        "quoted column in double quotes."
    )
    # Written in double quotes, it is another column.
    quoted = {'"Bb"': "BIGINT", "bb": "INT"}
    sql = render_mocked(
        "SELECT * FROM t", {"t": mock_table([], types=quoted)}, "postgres"
    )
    assert 'CAST(NULL AS BIGINT) AS "Bb", CAST(NULL AS INT) AS bb' in sql


@pytest.mark.parametrize(
    ("row_key", "type_name", "applies"),
    [
        # An upper-case registry types bare rows, which fold to upper case.
        ("amount", "AMOUNT", True),
        # ... but not the quoted lower-case column, a different column.
        ('"amount"', "AMOUNT", False),
        # A lower-case name is the exact name of the quoted column ...
        ('"amount"', "amount", True),
        # ... and bare it folds to AMOUNT, so it types bare rows too.
        ("amount", "amount", True),
        # A name written in quotes is read as it is.
        ('"amount"', '"amount"', True),
        ("amount", '"amount"', False),
        ('"AMOUNT"', "AMOUNT", True),
    ],
)
def test_snowflake_registry_names_against_bare_and_quoted_rows(
    row_key: str, type_name: str, applies: bool
) -> None:
    plan = analyze(
        "SELECT * FROM t",
        {
            "t": mock_table(
                [{row_key: 1, "x": 2}], types={type_name: "BIGINT", "x": "INT"}
            )
        },
        "snowflake",
    )
    assert ("CAST(1 AS BIGINT)" in plan.to_sql()) == applies


@pytest.mark.parametrize(
    "dialect",
    ["postgres", "snowflake", "duckdb", "bigquery", "clickhouse", "tsql", "oracle"],
)
def test_a_type_only_applies_to_a_column_its_name_can_mean(dialect: str) -> None:
    # Whatever the spelling, a `types` name only types a row column that the
    # name, read bare or quoted, resolves to in the dialect, by sqlglot's own
    # identifier folding.
    from sqlglot import exp
    from sqlglot.optimizer.normalize_identifiers import normalize_identifiers

    def resolve(name: str, quoted: bool) -> str:
        ident = exp.to_identifier(name, quoted=quoted)
        normalize_identifiers(ident, dialect=dialect)
        return ident.name

    def readings(key: str) -> set[str]:
        if len(key) > 2 and key[0] == key[-1] == '"':
            return {resolve(key[1:-1], True)}
        return {resolve(key, False), resolve(key, True)}

    def row_reading(key: str) -> str:
        if len(key) > 2 and key[0] == key[-1] == '"':
            return resolve(key[1:-1], True)
        return resolve(key, not exp.SAFE_IDENTIFIER_RE.match(key))

    spellings = ["amount", "AMOUNT", "Amount", '"amount"', '"AMOUNT"', '"Amount"']
    for row_key in spellings:
        for type_name in spellings:
            plan = analyze(
                "SELECT * FROM t",
                {
                    "t": mock_table(
                        [{row_key: 1, "x": 2}],
                        types={type_name: "BIGINT", "x": "INT"},
                    )
                },
                dialect,
            )
            if "CAST(1 AS BIGINT)" in plan.to_sql("duckdb"):
                assert row_reading(row_key) in readings(type_name), (row_key, type_name)


# --- The MySQL family's column names (review of #109) -------------------------


@pytest.mark.parametrize("dialect", ["mysql", "doris", "starrocks", "singlestore"])
def test_mysql_family_types_match_columns_in_any_case(dialect: str) -> None:
    # A `types` name differing only in case was ignored, and an all-upper
    # registry raised a false "names none of its columns".
    rows = [{"id": 1, "amount": "1.50"}]
    for types in (
        {"id": "INT", "AMOUNT": "DECIMAL(12,2)"},
        {"ID": "INT", "AMOUNT": "DECIMAL(12,2)"},
    ):
        mocks = {"t": mock_table(rows, types=types)}
        assert run_mocked("SELECT AMOUNT FROM t", mocks, dialect) == [
            {"amount": Decimal("1.50")}
        ]
        assert dict(analyze("SELECT AMOUNT FROM t", mocks, dialect).ignored_types) == {}


def test_mysql_types_names_differing_in_case_are_one_column() -> None:
    with pytest.raises(InvalidSchemasError, match="are the same column in mysql"):
        analyze(
            "SELECT * FROM t",
            {"t": mock_table([{"a": 1}], types={"a": "INT", "A": "BIGINT"})},
            "mysql",
        )


def test_mysql_table_names_keep_sqlglot_folding() -> None:
    # Only column names are folded differently: table keys are as before.
    plan = analyze("SELECT * FROM Orders", {"orders": [{"a": 1}]}, "mysql")
    assert plan.unused_mocks == frozenset({"orders"})
    assert plan.passthrough == frozenset({"Orders"})


# --- Row keys that resolve to one column ----------------------------------------


def test_a_type_goes_to_the_row_key_spelled_like_it() -> None:
    # Degenerate rows: `id` and `ID` are one column on Postgres. The type
    # applies to the key written as it is, and the other is inferred, as
    # before #109's matching.
    rows = run_mocked(
        "SELECT * FROM t",
        {"t": mock_table([{"id": 1, "ID": None}], types={"ID": "TEXT"})},
        "postgres",
    )
    assert rows == [{"id": 1, "ID_1": None}]
    sql = render_mocked(
        "SELECT * FROM t",
        {"t": mock_table([{"id": 1, "ID": None}], types={"ID": "TEXT"})},
        "postgres",
    )
    assert "1 AS id, CAST(NULL AS TEXT) AS ID" in sql


def test_folding_matches_what_the_query_reads() -> None:
    # The quoted column on Postgres is `Amount`; the query reads it quoted,
    # and the type applies to it.
    rows = run_mocked(
        'SELECT typeof("Amount") AS t FROM t',
        {"t": mock_table([{'"Amount"': 1}], types={'"Amount"': "BIGINT"})},
        "duckdb",
    )
    assert rows == [{"t": "BIGINT"}]


# --- DataFrames -------------------------------------------------------------


def test_mock_table_around_a_pandas_frame() -> None:
    frame = pd.DataFrame({"customer_id": [1, 1], "amount": [10, 5]})
    assert run_mocked(TOTALS, typed("sales.orders", frame), "postgres") == [
        {"customer_id": 1, "total": Decimal("15.00")}
    ]


def test_mock_table_around_a_polars_frame() -> None:
    frame = pl.DataFrame({"customer_id": [1, 1], "amount": [10, 5]})
    assert run_mocked(TOTALS, typed("sales.orders", frame), "postgres") == [
        {"customer_id": 1, "total": Decimal("15.00")}
    ]


@pytest.mark.parametrize(
    "frame",
    [pd.DataFrame({"id": pd.Series([], dtype="int64")}), pl.DataFrame({"id": []})],
    ids=["pandas", "polars"],
)
def test_an_empty_frame_takes_its_columns_from_types(frame: Any) -> None:
    # Not from the frame's dtypes, which are not read.
    rows = run_mocked(
        "SELECT * FROM t", {"t": mock_table(frame, types={"id": "INT"})}, "duckdb"
    )
    assert (rows, rows.columns) == ([], ("id",))


def test_a_pandas_missing_value_is_null_under_a_type() -> None:
    frame = pd.DataFrame({"x": [1.5, float("nan")]})
    rows = run_mocked(
        "SELECT COUNT(x) AS n FROM t",
        {"t": mock_table(frame, types={"x": "DECIMAL(4, 1)"})},
        "duckdb",
    )
    assert rows == [{"n": 1}]


def test_a_mock_value_may_be_rows_a_frame_or_a_mock_table() -> None:
    sql = "SELECT a.x, b.x AS y, c.x AS z FROM a, b, c"
    rows = run_mocked(
        sql,
        {
            "a": [{"x": 1}],
            "b": pd.DataFrame({"x": [2]}),
            "c": mock_table(pl.DataFrame({"x": [3]}), types={"x": "BIGINT"}),
        },
        "duckdb",
    )
    assert rows == [{"x": 1, "y": 2, "z": 3}]


# --- MockTable ------------------------------------------------------------------


def test_mock_table_is_immutable() -> None:
    table = mock_table([{"a": 1}], types={"a": "INT"})

    with pytest.raises(AttributeError):
        cast(Any, table).rows = ()
    with pytest.raises(AttributeError):
        cast(Any, table).types = {}
    with pytest.raises(AttributeError):
        cast(Any, table).extra = 1
    with pytest.raises(AttributeError):
        del cast(Any, table).rows
    with pytest.raises(TypeError):
        cast(Any, table.types)["a"] = "BIGINT"
    with pytest.raises(TypeError):
        cast(Any, table.rows[0])["a"] = 2
    with pytest.raises(TypeError):
        hash(table)


def test_mock_table_keeps_a_copy_of_its_input() -> None:
    rows = [{"a": 1}]
    types = {"a": "INT"}
    frame = pd.DataFrame({"a": [1]})
    table = mock_table(rows, types=types)
    from_frame = mock_table(frame)

    rows[0]["a"] = 2
    rows.append({"a": 3})
    types["a"] = "TEXT"
    frame.loc[0, "a"] = 9

    assert [dict(r) for r in table.rows] == [{"a": 1}]
    assert dict(table.types) == {"a": "INT"}
    assert [dict(r) for r in from_frame.rows] == [{"a": 1}]


def test_mock_table_is_made_only_by_mock_table() -> None:
    with pytest.raises(TypeError, match="mock_table"):
        MockTable()
    # The reference page shows no constructor arguments.
    assert list(inspect.signature(MockTable).parameters) == []


def test_mock_table_values_compare_print_pickle_and_copy() -> None:
    table = mock_table([{"a": 1}], types={"a": "INT"})

    assert table == mock_table([{"a": 1}], types={"a": "INT"})
    assert table != mock_table([{"a": 1}], types={"a": QueryTestType.INT})
    assert table != mock_table([{"a": 1}])
    assert repr(table) == "mock_table([{'a': 1}], types={'a': 'INT'})"
    assert repr(mock_table([])) == "mock_table([])"
    for other in (pickle.loads(pickle.dumps(table)), copy.copy(table)):
        assert other == table and isinstance(other, MockTable)


def test_equal_mock_tables_have_their_columns_in_the_same_order() -> None:
    # `SELECT *` renders the columns in order, so order is part of the value.
    assert mock_table([{"a": 1, "b": 2}]) != mock_table([{"b": 2, "a": 1}])
    assert mock_table([], types={"a": "INT", "b": "INT"}) != mock_table(
        [], types={"b": "INT", "a": "INT"}
    )
    assert mock_table([{"a": 1}], types={"a": "INT", "z": "INT"}) != mock_table(
        [{"a": 1}], types={"z": "INT", "a": "INT"}
    )


def test_nested_values_are_copied_too() -> None:
    rows: list[dict[str, Any]] = [{"a": [1, 2], "b": {"x": 1}, "c": ([1],)}]
    types = {"a": "INT[]", "b": "STRUCT(x INT)", "c": "INT[][]"}
    table = mock_table(rows, types=types)
    before = render_mocked("SELECT * FROM t", {"t": table}, "duckdb")

    rows[0]["a"].append(3)
    rows[0]["b"]["x"] = 2
    rows[0]["c"][0].append(2)

    assert dict(table.rows[0]) == {"a": [1, 2], "b": {"x": 1}, "c": ([1],)}
    assert render_mocked("SELECT * FROM t", {"t": table}, "duckdb") == before


@pytest.mark.parametrize("types", [None, {}])
def test_no_types_is_the_same_as_plain_rows(types: Any) -> None:
    table = mock_table([{"a": 1}], types=types)

    assert dict(table.types) == {}
    assert render_mocked("SELECT a FROM t", {"t": table}, "duckdb") == render_mocked(
        "SELECT a FROM t", {"t": [{"a": 1}]}, "duckdb"
    )
    with pytest.raises(MissingSchemaError, match="zero rows"):
        render_mocked("SELECT a FROM t", {"t": mock_table([], types=types)}, "duckdb")


def test_a_mock_table_cannot_wrap_another() -> None:
    inner = mock_table([{"a": 1}], types={"a": "INT"})
    with pytest.raises(
        InvalidMocksError, match="Give the rows or DataFrame it was made from"
    ):
        mock_table(cast(Any, inner), types={"b": "INT"})


@pytest.mark.parametrize(
    ("rows", "error", "message"),
    [
        ("abc", InvalidMocksError, "must be a list of row dicts or a DataFrame"),
        ({"a": [1, 2]}, InvalidMocksError, "one dict per row"),
        ([1], InvalidMocksError, "row 0 must be a dict"),
        ([{1: 1}], MockShapeError, "non-empty strings"),
    ],
)
def test_mock_table_checks_its_rows(
    rows: Any, error: type[Exception], message: str
) -> None:
    with pytest.raises(error, match=message) as excinfo:
        mock_table(rows)
    assert "the rows given to mock_table" in str(excinfo.value)


@pytest.mark.parametrize("type_", ["tsvector", "my_enum", "public.mood", "NOT A TYPE"])
def test_a_type_querytest_cannot_read_in_an_ignored_entry_does_no_harm(
    type_: str,
) -> None:
    # Enums and extension types are real column types sqlglot can't read.
    # Only the entries that apply are parsed, so one such column doesn't
    # make the table's whole registry entry unusable.
    table = mock_table([{"a": 1}], types={"a": "INT", "other": type_})
    plan = analyze("SELECT a FROM t", {"t": table}, "postgres")
    assert "CAST(1 AS INT) AS a" in plan.to_sql()
    assert dict(plan.ignored_types) == {"t": ("other",)}
    assert run_mocked("SELECT a FROM t", {"t": table}, "postgres") == [{"a": 1}]


def test_a_type_querytest_cannot_read_raises_when_it_applies() -> None:
    table = mock_table([{"a": 1, "mood": "ok"}], types={"a": "INT", "MOOD": "my_enum"})
    with pytest.raises(SchemaTypeError) as excinfo:
        analyze("SELECT a FROM t", {"t": table}, "postgres")
    assert str(excinfo.value) == (
        "mock table 't', `types` column 'MOOD': 'my_enum' is not a SQL type "
        "querytest can read in the postgres dialect. Give a QueryTestType member "
        "or a type string such as 'DECIMAL(18, 2)', or leave 'MOOD' out of the "
        "rows if the query doesn't read it."
    )
    assert (excinfo.value.key, excinfo.value.column) == ("t", "MOOD")


def test_an_empty_mock_says_why_every_type_must_be_readable() -> None:
    # With no rows every `types` entry is a column, so each must be read.
    table = mock_table([], types={"a": "INT", "mood": "my_enum"})
    with pytest.raises(SchemaTypeError) as excinfo:
        analyze("SELECT a FROM t", {"t": table}, "postgres")
    assert str(excinfo.value).endswith(
        "The mock has no rows, so every `types` entry is one of its columns and "
        "needs a type querytest can write: give the mock rows, or leave 'mood' "
        "out of its `types`."
    )


def test_an_ignored_type_makes_no_translation_gap() -> None:
    # Types for columns the rows lack never reach the SQL, so they cannot
    # make a translation gap.
    sql = "SELECT a FROM t"
    lean = analyze(sql, {"t": [{"a": 1}]}, "snowflake")
    registry = {"a": "INT", "ts": "TIMESTAMP_TZ", "n": "NUMERIC"}
    full = analyze(sql, {"t": mock_table([{"a": 1}], types=registry)}, "snowflake")
    assert full.translation_gaps("duckdb") == lean.translation_gaps("duckdb")
    # While the same type on a column the rows have is one.
    zoned = mock_table([{"a": 1, "ts": "2024-01-01 00:00:00+00"}], types=registry)
    assert analyze(sql, {"t": zoned}, "snowflake").translation_gaps("duckdb")


# --- ignored_types on the plan --------------------------------------------------


def test_ignored_types_is_per_mock_by_normalized_name_and_read_only() -> None:
    plan = analyze(
        "SELECT * FROM Sales.Orders, crm.customers",
        {
            "Sales.Orders": mock_table(ORDERS, types=WAREHOUSE["sales.orders"]),
            "crm.customers": mock_table([{"id": 1}], types={"id": "INT"}),
        },
        "postgres",
    )
    assert dict(plan.ignored_types) == {"sales.orders": ("id", "placed_at", "status")}
    with pytest.raises(TypeError):
        cast(Any, plan.ignored_types)["x"] = ()


def test_ignored_types_cover_unused_mocks_too() -> None:
    plan = analyze(
        "SELECT * FROM a",
        {"a": [{"x": 1}], "b": mock_table([{"y": 1}], types={"y": "INT", "z": "INT"})},
        "postgres",
    )
    assert plan.unused_mocks == frozenset({"b"})
    assert dict(plan.ignored_types) == {"b": ("z",)}


# --- `schemas` is gone ------------------------------------------------------------

SCHEMAS = {"sales.orders": {"amount": "DECIMAL(12,2)"}}
MOCKS = {"sales.orders": ORDERS}


@pytest.mark.parametrize(
    "call",
    [
        lambda **kw: run_mocked(TOTALS, MOCKS, "postgres", **kw),
        lambda **kw: render_mocked(TOTALS, MOCKS, "postgres", **kw),
        lambda **kw: analyze(TOTALS, MOCKS, "postgres", **kw),
        lambda **kw: assert_query_result(TOTALS, MOCKS, [], "postgres", **kw),
    ],
    ids=["run_mocked", "render_mocked", "analyze", "assert_query_result"],
)
@pytest.mark.parametrize("schemas", [SCHEMAS, None, {}])
def test_schemas_raises_naming_the_replacement(call: Any, schemas: Any) -> None:
    with pytest.raises(InvalidArgumentError) as excinfo:
        call(schemas=schemas)

    message = str(excinfo.value)
    assert "no longer takes `schemas`" in message
    assert "mock_table(rows, types=" in message
    assert excinfo.value.argument == "schemas"
    # Also a TypeError, which an unknown keyword raises in Python.
    assert isinstance(excinfo.value, TypeError)


def test_the_message_names_the_tables_to_wrap() -> None:
    with pytest.raises(InvalidArgumentError) as excinfo:
        run_mocked(TOTALS, MOCKS, "postgres", **cast(Any, {"schemas": SCHEMAS}))

    assert str(excinfo.value) == (
        "run_mocked() no longer takes `schemas`: a table's column types now go "
        "with its mock, as `mock_table(rows, types=...)`. Write `mocks={'orders': "
        "mock_table(rows, types={'amount': 'DECIMAL(12, 2)'})}` where you wrote "
        "`mocks={'orders': rows}, schemas={'orders': {'amount': "
        "'DECIMAL(12, 2)'}}`, importing mock_table from querytest. Here, that is "
        "the mock of 'sales.orders': wrap it in mock_table, with its `schemas` "
        "entry as `types`. A dict of types for many tables is looked up per "
        "mock: `mock_table(rows, types=registry['orders'])`."
    )


def test_schemas_as_the_fourth_positional_argument_of_analyze() -> None:
    with pytest.raises(InvalidArgumentError, match="analyze\\(\\) no longer takes"):
        cast(Any, analyze)(TOTALS, MOCKS, "postgres", SCHEMAS)


@pytest.mark.parametrize(
    "fn", [run_mocked, render_mocked, analyze, assert_query_result]
)
def test_schemas_is_not_a_parameter(fn: Any) -> None:
    assert "schemas" not in inspect.signature(fn).parameters


def test_unused_schema_names_are_gone() -> None:
    assert not hasattr(querytest, "UnusedSchemaError")
    assert "UnusedSchemaError" not in querytest.__all__
    assert not hasattr(querytest.errors, "UnusedSchemaError")
    plan = analyze("SELECT * FROM t", {"t": [{"a": 1}]}, "duckdb")
    assert not hasattr(plan, "unused_schemas")


def test_mock_table_is_exported() -> None:
    assert {"mock_table", "MockTable"} <= set(querytest.__all__)
    assert isinstance(mock_table([]), querytest.MockTable)


# --- numpy and pandas values (#91) in a mock_table ------------------------------


def test_mock_table_keeps_its_values_as_given_until_the_mock_is_used() -> None:
    # Converted where the mock is used, by the rules plain rows get, so that
    # a message can name the mock's key.
    table = mock_table([{"n": np.int64(3)}])
    assert type(table.rows[0]["n"]) is np.int64
    assert run_mocked("SELECT n FROM t", {"t": table}, "duckdb") == [{"n": 3}]


def test_numpy_and_pandas_values_in_mock_table_rows_are_python_values() -> None:
    row = {
        "n": np.int64(3),
        "f": np.float32(1.1),
        "b": np.bool_(True),
        "d": np.datetime64("2024-01-02"),
        "ts": pd.Timestamp("2024-01-02 03:04"),
        "gap": pd.Timedelta("1h30min"),
        "missing": pd.NaT,
        "na": pd.NA,
        "xs": [np.int64(1), pd.NA],
        "s": {"n": np.int32(3), "seen": pd.NaT},
    }
    types = {
        "gap": "INTERVAL",
        "missing": "TIMESTAMP",
        "na": "INT",
        "xs": "INT[]",
        "s": "STRUCT(n INT, seen TIMESTAMP)",
    }
    sql = "SELECT * FROM t"
    typed_rows = run_mocked(sql, {"t": mock_table([row], types=types)}, "duckdb")
    assert typed_rows == [
        {
            "n": 3,
            "f": 1.1,
            "b": True,
            "d": datetime.date(2024, 1, 2),
            "ts": datetime.datetime(2024, 1, 2, 3, 4),
            "gap": datetime.timedelta(hours=1, minutes=30),
            "missing": None,
            "na": None,
            "xs": [1, None],
            "s": {"n": 3, "seen": None},
        }
    ]
    # The same rows given plainly render the same.
    plain = {"t": [row]}
    with pytest.raises(MissingSchemaError):
        run_mocked(sql, plain, "duckdb")  # the NULL columns need types
    assert render_mocked(
        sql, {"t": mock_table([row], types=types)}, "duckdb"
    ) == render_mocked(sql, {"t": mock_table([dict(row)], types=types)}, "duckdb")


def test_a_value_with_no_exact_equivalent_is_kept_in_a_mock_table() -> None:
    # As in plain rows: a timestamp with nanoseconds keeps them, and a type
    # given for it writes it as its own text.
    ts = pd.Timestamp("2024-01-01 00:00:00.123456789")
    rows = run_mocked(
        "SELECT ts::VARCHAR AS s FROM t",
        {"t": mock_table([{"ts": ts}], types={"ts": QueryTestType.TIMESTAMP_NS})},
        "duckdb",
    )
    assert rows == [{"s": "2024-01-01 00:00:00.123456789"}]


def test_a_dataframe_in_a_mock_table_keeps_the_dataframe_rules() -> None:
    frame = pd.DataFrame(
        {
            "x": [1.5, float("nan")],
            "ts": [
                pd.Timestamp("2024-01-01 00:00:00.123456789"),
                pd.Timestamp("2024-01-02"),
            ],
        }
    )
    sql = "SELECT COUNT(x) AS n, MIN(ts)::VARCHAR AS first FROM t"
    types = {"x": "DOUBLE", "ts": QueryTestType.TIMESTAMP_NS}
    # NaN is NULL, and nanoseconds are cut to microseconds, as for the frame
    # given directly.
    expected = [{"n": 1, "first": "2024-01-01 00:00:00.123456"}]
    assert run_mocked(sql, {"t": mock_table(frame, types=types)}, "duckdb") == expected
    # Its records, a list of rows, follow the list rules.
    records = frame.to_dict("records")
    assert run_mocked(sql, {"t": mock_table(records, types=types)}, "duckdb") == [
        {"n": 2, "first": "2024-01-01 00:00:00.123456789"}
    ]


def test_a_polars_frame_in_a_mock_table_keeps_its_nan() -> None:
    frame = pl.DataFrame({"x": [1.5, float("nan"), None]})
    rows = run_mocked(
        "SELECT COUNT(x) AS n FROM t",
        {"t": mock_table(frame, types={"x": "DOUBLE"})},
        "duckdb",
    )
    assert rows == [{"n": 2}]


def test_an_array_in_a_mock_table_names_the_mock_key_and_row() -> None:
    table = mock_table([{"a": 1}, {"a": np.array([1, 2])}], types={"a": "INT[]"})
    with pytest.raises(UnsupportedColumnError) as info:
        run_mocked("SELECT a FROM orders", {"orders": table}, "duckdb")
    message = str(info.value)
    assert message.startswith("mock table 'orders' row 1 column 'a' holds ")
    assert "a numpy array" in message and "Convert it first" in message
    assert (info.value.column, info.value.column_class) == ("a", "ndarray")

    frame = pd.DataFrame({"a": [None, np.array([1, 2])]})
    with pytest.raises(UnsupportedColumnError, match="mock table 'f' row 1 column 'a'"):
        run_mocked("SELECT a FROM f", {"f": mock_table(frame)}, "duckdb")


def test_a_frame_in_a_mock_table_pickles_with_its_rules() -> None:
    table = mock_table(pd.DataFrame({"x": [1.5, float("nan")]}), types={"x": "DOUBLE"})
    copied = pickle.loads(pickle.dumps(table))
    sql = "SELECT COUNT(x) AS n FROM t"
    assert run_mocked(sql, {"t": copied}, "duckdb") == [{"n": 1}]
    # The same rows as a list are another mock: their NaN is a value.
    as_list = mock_table([dict(r) for r in table.rows], types={"x": "DOUBLE"})
    assert run_mocked(sql, {"t": as_list}, "duckdb") == [{"n": 2}]
    frame = mock_table(pd.DataFrame({"x": [1.5]}))
    assert frame == pickle.loads(pickle.dumps(frame))
    assert frame != mock_table([{"x": 1.5}])
