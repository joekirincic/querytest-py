from __future__ import annotations

import datetime
import math
from decimal import Decimal
from typing import Any

import duckdb
import pytest
from sqlglot import exp

from querytest import QueryTestType, SchemaTypeError, mock_table, run_mocked


def test_multi_row_typed_column_keeps_type() -> None:
    # Regression: multi-row DECIMAL/DATE/TIMESTAMP mock columns must round-trip
    # as typed values, not strings. Casting only the first UNION branch let
    # DuckDB widen the whole column to VARCHAR when later rows rendered as bare
    # string literals, silently mistyping the mock.
    rows = run_mocked(
        "SELECT a, d FROM t ORDER BY a",
        mocks={
            "t": mock_table(
                [
                    {"a": Decimal("2.5"), "d": datetime.date(2020, 1, 1)},
                    {"a": Decimal("3.5"), "d": datetime.date(2021, 6, 15)},
                ],
                types={"a": QueryTestType.DECIMAL, "d": QueryTestType.DATE},
            )
        },
        source_dialect="duckdb",
    )
    assert rows == [
        {"a": Decimal("2.5"), "d": datetime.date(2020, 1, 1)},
        {"a": Decimal("3.5"), "d": datetime.date(2021, 6, 15)},
    ]


def test_default_connection_groupby() -> None:
    rows = run_mocked(
        "SELECT user_id, COUNT(*) AS n FROM analytics.events "
        "GROUP BY user_id ORDER BY user_id",
        mocks={
            "analytics.events": [
                {"user_id": 1},
                {"user_id": 1},
                {"user_id": 2},
            ],
        },
        source_dialect="duckdb",
    )
    assert rows == [{"user_id": 1, "n": 2}, {"user_id": 2, "n": 1}]


def test_user_provided_connection() -> None:
    conn = duckdb.connect(":memory:")
    rows = run_mocked(
        "SELECT id, name FROM users ORDER BY id",
        mocks={"users": [{"id": 2, "name": "b"}, {"id": 1, "name": "a"}]},
        source_dialect="duckdb",
        connection=conn,
    )
    assert rows == [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}]


def test_join() -> None:
    rows = run_mocked(
        "SELECT u.name, o.amount FROM users u "
        "JOIN orders o ON o.user_id = u.id ORDER BY o.amount",
        mocks={
            "users": [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}],
            "orders": [
                {"user_id": 1, "amount": 10},
                {"user_id": 2, "amount": 20},
            ],
        },
        source_dialect="duckdb",
    )
    assert rows == [{"name": "a", "amount": 10}, {"name": "b", "amount": 20}]


def test_types_pin_type_for_all_null_column() -> None:
    rows = run_mocked(
        "SELECT id, name FROM users",
        mocks={
            "users": mock_table(
                [{"id": 1, "name": None}],
                types={"id": QueryTestType.BIGINT, "name": QueryTestType.TEXT},
            )
        },
        source_dialect="duckdb",
    )
    assert rows == [{"id": 1, "name": None}]


def test_empty_table_with_types() -> None:
    rows = run_mocked(
        "SELECT COUNT(*) AS n FROM users",
        mocks={"users": mock_table([], types={"id": QueryTestType.BIGINT})},
        source_dialect="duckdb",
    )
    assert rows == [{"n": 0}]


def test_subquery() -> None:
    rows = run_mocked(
        "SELECT n FROM (SELECT COUNT(*) AS n FROM events) sub",
        mocks={"events": [{"id": 1}, {"id": 2}, {"id": 3}]},
        source_dialect="duckdb",
    )
    assert rows == [{"n": 3}]


def test_passthrough_when_mocks_empty() -> None:
    rows = run_mocked(
        "SELECT 1 AS one",
        mocks={},
        source_dialect="duckdb",
    )
    assert rows == [{"one": 1}]


def test_existing_cte_not_shadowed() -> None:
    rows = run_mocked(
        "WITH foo AS (SELECT 1 AS x) "
        "SELECT foo.x, e.id FROM foo, events e ORDER BY e.id",
        mocks={"events": [{"id": 10}, {"id": 20}]},
        source_dialect="duckdb",
    )
    assert rows == [{"x": 1, "id": 10}, {"x": 1, "id": 20}]


def test_missing_types_for_empty_table_errors() -> None:
    from querytest.errors import MissingSchemaError

    with pytest.raises(MissingSchemaError):
        run_mocked(
            "SELECT * FROM users",
            mocks={"users": []},
            source_dialect="duckdb",
        )


# --- #8: mock CTE names never collide ---------------------------------------


def test_dotted_and_underscored_names_get_distinct_mock_ctes() -> None:
    # `a.b` and `a__b` both mangled to `__qt_mock__a__b` before #8, which the
    # engine rejected as a duplicate CTE name.
    rows = run_mocked(
        "SELECT x.v AS dotted, y.v AS underscored "
        "FROM a.b AS x JOIN a__b AS y USING (k)",
        mocks={"a.b": [{"k": 1, "v": "dot"}], "a__b": [{"k": 1, "v": "under"}]},
        source_dialect="duckdb",
    )
    assert rows == [{"dotted": "dot", "underscored": "under"}]


def test_mock_cte_does_not_collide_with_a_user_cte_of_the_same_name() -> None:
    rows = run_mocked(
        "WITH __qt_mock__t AS (SELECT 'mine' AS v) "
        "SELECT m.v AS user_cte, x.v AS mock FROM __qt_mock__t AS m, t AS x",
        mocks={"t": [{"v": "mocked"}]},
        source_dialect="duckdb",
    )
    assert rows == [{"user_cte": "mine", "mock": "mocked"}]


def test_mock_cte_does_not_shadow_a_passthrough_table_of_the_same_name() -> None:
    conn = duckdb.connect(":memory:")
    conn.execute("CREATE TABLE __qt_mock__t AS SELECT 'real' AS v")
    rows = run_mocked(
        "SELECT r.v AS passthrough, x.v AS mock FROM __qt_mock__t AS r, t AS x",
        mocks={"t": [{"v": "mocked"}]},
        source_dialect="duckdb",
        connection=conn,
    )
    assert rows == [{"passthrough": "real", "mock": "mocked"}]


def test_quoted_table_name_with_a_space_is_mockable() -> None:
    rows = run_mocked(
        'SELECT k FROM "my table"',
        mocks={'"my table"': [{"k": 1}]},
        source_dialect="duckdb",
    )
    assert rows == [{"k": 1}]


def test_non_finite_floats_round_trip_with_a_type() -> None:
    rows = run_mocked(
        "SELECT i, x FROM t ORDER BY i",
        mocks={
            "t": mock_table(
                [
                    {"i": 1, "x": float("nan")},
                    {"i": 2, "x": float("inf")},
                    {"i": 3, "x": float("-inf")},
                    {"i": 4, "x": 1.5},
                ],
                types={"x": QueryTestType.DOUBLE},
            )
        },
        source_dialect="duckdb",
    )
    xs = [r["x"] for r in rows]
    assert math.isnan(xs[0])
    assert xs[1:] == [math.inf, -math.inf, 1.5]


# --- #11: column references qualified with an unaliased mocked table ---------


def test_column_qualified_with_unaliased_mocked_table() -> None:
    rows = run_mocked(
        "SELECT orders.id FROM orders",
        mocks={"orders": [{"id": 1}]},
        source_dialect="duckdb",
    )
    assert rows == [{"id": 1}]


def test_join_qualifies_columns_with_unaliased_table_names() -> None:
    rows = run_mocked(
        "SELECT orders.id, customers.name FROM orders "
        "JOIN customers ON orders.cid = customers.id ORDER BY orders.id",
        mocks={
            "orders": [{"id": 1, "cid": 10}, {"id": 2, "cid": 20}],
            "customers": [{"id": 10, "name": "a"}, {"id": 20, "name": "b"}],
        },
        source_dialect="duckdb",
    )
    assert rows == [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}]


def test_unaliased_mock_joined_to_passthrough_table() -> None:
    conn = duckdb.connect(":memory:")
    conn.execute("CREATE TABLE customers AS SELECT 10 AS id, 'real' AS name")
    rows = run_mocked(
        "SELECT orders.id, customers.name FROM orders "
        "JOIN customers ON orders.cid = customers.id",
        mocks={"orders": [{"id": 1, "cid": 10}]},
        source_dialect="duckdb",
        connection=conn,
    )
    assert rows == [{"id": 1, "name": "real"}]


@pytest.mark.parametrize("qualifier", ["orders", "analytics.orders"])
def test_schema_qualified_mocked_table_columns(qualifier: str) -> None:
    rows = run_mocked(
        f"SELECT {qualifier}.id FROM analytics.orders WHERE {qualifier}.id > 1",
        mocks={"analytics.orders": [{"id": 1}, {"id": 2}]},
        source_dialect="duckdb",
    )
    assert rows == [{"id": 2}]


def test_catalog_qualified_mocked_table_columns() -> None:
    rows = run_mocked(
        "SELECT wh.analytics.orders.id AS a, analytics.orders.id AS b, "
        "orders.id AS c FROM wh.analytics.orders",
        mocks={"wh.analytics.orders": [{"id": 1}]},
        source_dialect="duckdb",
    )
    assert rows == [{"a": 1, "b": 1, "c": 1}]


def test_same_mocked_table_with_and_without_alias() -> None:
    rows = run_mocked(
        "SELECT orders.id AS a, o.id AS b FROM orders, orders AS o "
        "WHERE orders.id < o.id",
        mocks={"orders": [{"id": 1}, {"id": 2}]},
        source_dialect="duckdb",
    )
    assert rows == [{"a": 1, "b": 2}]


def test_correlated_subquery_on_unaliased_mocked_table() -> None:
    rows = run_mocked(
        "SELECT orders.id FROM orders WHERE EXISTS "
        "(SELECT 1 FROM items WHERE items.oid = orders.id) ORDER BY orders.id",
        mocks={"orders": [{"id": 1}, {"id": 2}], "items": [{"oid": 2}]},
        source_dialect="duckdb",
    )
    assert rows == [{"id": 2}]


# --- #6: mock column names that need quoting --------------------------------

AWKWARD_COLUMNS = {"order id": 1, "1st": 2, "select": 3, "OrderId": 4}


def test_awkward_mock_column_names_run_on_duckdb() -> None:
    rows = run_mocked(
        'SELECT "order id", "1st", "select", OrderId FROM t',
        mocks={"t": [AWKWARD_COLUMNS]},
        source_dialect="duckdb",
    )
    assert rows == [AWKWARD_COLUMNS]


def test_awkward_mock_column_names_in_an_empty_mock() -> None:
    rows = run_mocked(
        'SELECT COUNT("order id") AS n FROM t',
        mocks={
            "t": mock_table(
                [], types={"order id": QueryTestType.INT, "select": QueryTestType.INT}
            )
        },
        source_dialect="duckdb",
    )
    assert rows == [{"n": 0}]


# --- #10: parameterized types in `types` ------------------------------------


@pytest.mark.parametrize(
    ("type_", "value", "expected", "typeof"),
    [
        ("DECIMAL(18,4)", 0.0001, Decimal("0.0001"), "DECIMAL(18,4)"),
        ("DECIMAL(18, 2)", Decimal("1.239"), Decimal("1.24"), "DECIMAL(18,2)"),
        ("numeric(10,3)", "2.5", Decimal("2.500"), "DECIMAL(10,3)"),
        ("varchar(10)", "abc", "abc", "VARCHAR"),
        ("timestamp(3)", "2020-01-01 00:00:00.123", None, "TIMESTAMP_MS"),
        (QueryTestType.BIGINT, 7, 7, "BIGINT"),
    ],
)
def test_given_type_pins_type_and_parameters(type_, value, expected, typeof) -> None:
    rows = run_mocked(
        "SELECT x, typeof(x) AS t FROM t",
        mocks={"t": mock_table([{"x": value}], types={"x": type_})},
        source_dialect="duckdb",
    )
    if expected is not None:
        assert rows[0]["x"] == expected
    if typeof is not None:
        assert rows[0]["t"] == typeof


def test_type_string_is_read_in_the_source_dialect() -> None:
    # `double precision` is Postgres spelling; the CAST is emitted for DuckDB.
    rows = run_mocked(
        "SELECT x FROM t",
        mocks={"t": mock_table([{"x": 1.5}], types={"x": "double precision"})},
        source_dialect="postgres",
    )
    assert rows == [{"x": 1.5}]


def test_a_sqlglot_data_type_is_not_a_schema_type() -> None:
    # `types` takes a type string or a QueryTestType member; the message
    # spells the DataType as the string to write instead.
    dtype: Any = exp.DataType.build("DECIMAL(18,4)")  # no longer a SchemaType
    with pytest.raises(SchemaTypeError, match="write the type as a string, 'DECIMAL"):
        mock_table([{"x": 1}], types={"x": dtype})


def test_two_unaliased_mocks_sharing_a_table_name() -> None:
    # `a.orders` and `b.orders` in one FROM can't both be aliased `orders`
    # (Postgres rejects a repeated alias), so they keep their mock CTE names,
    # and schema-qualified columns are pointed at those.
    rows = run_mocked(
        "SELECT x, a.orders.k AS ka, b.orders.k AS kb "
        "FROM a.orders JOIN b.orders ON a.orders.k < b.orders.k",
        mocks={"a.orders": [{"x": 1, "k": 1}], "b.orders": [{"y": 2, "k": 2}]},
        source_dialect="duckdb",
    )
    assert rows == [{"x": 1, "ka": 1, "kb": 2}]


def test_unaliased_mock_sharing_a_name_with_a_passthrough_table() -> None:
    conn = duckdb.connect(":memory:")
    conn.execute("CREATE SCHEMA b; CREATE TABLE b.orders AS SELECT 2 AS k")
    rows = run_mocked(
        "SELECT a.orders.k AS ka, b.orders.k AS kb FROM a.orders, b.orders",
        mocks={"a.orders": [{"k": 1}]},
        source_dialect="duckdb",
        connection=conn,
    )
    assert rows == [{"ka": 1, "kb": 2}]
