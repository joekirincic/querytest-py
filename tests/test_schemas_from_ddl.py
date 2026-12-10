"""`schemas_from_ddl` reads `schemas` from CREATE TABLE statements (#38)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from querytest import (
    InvalidArgumentError,
    ParseError,
    analyze,
    run_mocked,
    schemas_from_ddl,
)

PG_DUMP = """
SET statement_timeout = 0;
CREATE TYPE order_status AS ENUM ('paid', 'refunded');
CREATE TABLE billing.orders (
    id bigserial PRIMARY KEY,
    amount numeric(12,2) NOT NULL,
    placed_at timestamp with time zone DEFAULT now(),
    status order_status,
    note character varying(200),
    CONSTRAINT positive CHECK (amount > 0)
);
CREATE TABLE billing.customers (id integer, name text);
CREATE INDEX ON billing.orders (placed_at);
COMMENT ON TABLE billing.orders IS 'orders';
CREATE TABLE orders_copy AS SELECT * FROM billing.orders;
"""

ORDERS = {
    "id": "BIGINT",
    "amount": "DECIMAL(12, 2)",
    "placed_at": "TIMESTAMPTZ",
    "note": "VARCHAR(200)",
}


def test_every_table_keyed_as_the_ddl_writes_it() -> None:
    assert schemas_from_ddl(PG_DUMP, "postgres") == {
        "billing.orders": ORDERS,
        "billing.customers": {"id": "INT", "name": "TEXT"},
    }


def test_mocks_get_their_own_keys_and_columns() -> None:
    mocks = {
        "orders": [{"amount": 10, "Note": "x"}],  # a case slip in `note`
        "billing.customers": [{"id": 1, "extra": 2}],  # `extra` isn't in the DDL
    }

    assert schemas_from_ddl(PG_DUMP, "postgres", mocks=mocks) == {
        "orders": {"amount": "DECIMAL(12, 2)", "Note": "VARCHAR(200)"},
        "billing.customers": {"id": "INT"},
    }


def test_a_mock_with_no_rows_takes_every_column() -> None:
    assert schemas_from_ddl(PG_DUMP, "postgres", mocks={"orders": []}) == {
        "orders": ORDERS
    }


def test_the_issue_example_no_longer_truncates() -> None:
    # Production's amount is NUMERIC(12,2): amount / 3 is not integer
    # division. With a bare mock value, querytest infers an integer.
    sql = "SELECT amount / 3 AS q FROM orders"
    mocks = {"orders": [{"amount": 10}]}

    schemas = schemas_from_ddl(PG_DUMP, "postgres", mocks=mocks)
    [row] = run_mocked(sql, mocks, "postgres", schemas=schemas)

    assert row["q"] == pytest.approx(10 / 3)
    assert run_mocked(sql, mocks, "postgres") == [{"q": 3}]


def test_the_result_passes_strict_mode() -> None:
    # No schema without a mock, and no schema column the rows lack.
    mocks = {"orders": [{"id": 1, "amount": "1.50"}]}

    rows = run_mocked(
        "SELECT id, amount FROM orders",
        mocks,
        "postgres",
        schemas=schemas_from_ddl(PG_DUMP, "postgres", mocks=mocks),
    )
    assert rows == [{"id": 1, "amount": Decimal("1.50")}]


def test_user_defined_and_untyped_columns_are_left_out() -> None:
    # `status` is an enum another engine would not know; SQLite's `a` has no
    # type. Their types are inferred from the mock's values.
    assert "status" not in schemas_from_ddl(PG_DUMP, "postgres")["billing.orders"]
    assert schemas_from_ddl("CREATE TABLE t (a, b INTEGER)", "sqlite") == {
        "t": {"b": "INTEGER"}
    }


@pytest.mark.parametrize(
    ("serial", "integer"),
    [("smallserial", "SMALLINT"), ("serial", "INT"), ("bigserial", "BIGINT")],
)
def test_serials_become_integers(serial: str, integer: str) -> None:
    ddl = f"CREATE TABLE t (id {serial})"

    assert schemas_from_ddl(ddl, "postgres") == {"t": {"id": integer}}


def test_quoted_names_stay_quoted() -> None:
    ddl = 'CREATE TABLE "Mixed"."Case" (a int, "B" date)'

    assert schemas_from_ddl(ddl, "postgres") == {
        '"Mixed"."Case"': {"a": "INT", "B": "DATE"}
    }


@pytest.mark.parametrize(
    ("dialect", "ddl", "expected"),
    [
        (
            "bigquery",
            "CREATE TABLE ds.t (a NUMERIC, b TIMESTAMP, c ARRAY<STRING>)",
            {"ds.t": {"a": "NUMERIC", "b": "TIMESTAMP", "c": "ARRAY<STRING>"}},
        ),
        (
            "snowflake",
            "CREATE OR REPLACE TABLE db.s.t (a NUMBER(38,2), b TIMESTAMP_TZ)",
            {"db.s.t": {"a": "DECIMAL(38, 2)", "b": "TIMESTAMPTZ"}},
        ),
        (
            "duckdb",
            "CREATE TABLE IF NOT EXISTS t (a DECIMAL(18,4), b TIMESTAMPTZ)",
            {"t": {"a": "DECIMAL(18, 4)", "b": "TIMESTAMPTZ"}},
        ),
    ],
)
def test_other_dialects(dialect: str, ddl: str, expected: dict) -> None:
    assert schemas_from_ddl(ddl, dialect) == expected


def test_types_read_back_in_the_same_dialect() -> None:
    # Every type string is a valid schema entry for that source dialect.
    schemas = schemas_from_ddl(PG_DUMP, "postgres")
    mocks = {key: [] for key in schemas}

    plan = analyze("SELECT 1", mocks, "postgres", schemas=schemas)
    assert plan.unused_schemas == frozenset()


# --- Errors ---------------------------------------------------------------------


def test_a_mock_whose_table_is_not_in_the_ddl() -> None:
    with pytest.raises(InvalidArgumentError) as excinfo:
        schemas_from_ddl(PG_DUMP, "postgres", mocks={"order": [{"id": 1}]})

    assert str(excinfo.value) == (
        "mock 'order' names no table `ddl` defines; it defines "
        "`billing.customers`, `billing.orders`. Did you mean `orders`? Pass only "
        "the mocks of tables `ddl` defines."
    )
    assert excinfo.value.argument == "mocks"


def test_an_ambiguous_short_name() -> None:
    ddl = "CREATE TABLE a.orders (id int); CREATE TABLE b.orders (id int);"

    with pytest.raises(InvalidArgumentError, match="could be any of `a.orders`"):
        schemas_from_ddl(ddl, "postgres", mocks={"orders": []})


def test_a_table_defined_twice() -> None:
    ddl = "CREATE TABLE t (a int); CREATE TABLE T (b int);"

    with pytest.raises(InvalidArgumentError, match="more than once"):
        schemas_from_ddl(ddl, "postgres")


def test_mocks_of_the_wrong_shape() -> None:
    from querytest import InvalidMocksError

    with pytest.raises(InvalidMocksError):
        schemas_from_ddl(PG_DUMP, "postgres", mocks=["orders"])  # ty: ignore[invalid-argument-type]


def test_unparseable_ddl() -> None:
    with pytest.raises(ParseError, match="`ddl` could not be parsed as postgres"):
        schemas_from_ddl("CREATE TABLE t (a int", "postgres")


def test_unknown_dialect() -> None:
    with pytest.raises(InvalidArgumentError, match='Did you mean "postgres"'):
        schemas_from_ddl(PG_DUMP, "pg")


def test_ddl_not_a_string() -> None:
    with pytest.raises(InvalidArgumentError, match="`ddl` must be a string"):
        schemas_from_ddl(None, "postgres")  # ty: ignore[invalid-argument-type]


def test_no_create_table_gives_nothing() -> None:
    assert schemas_from_ddl("CREATE INDEX i ON t (a);", "postgres") == {}


def test_skipped_statements_do_not_log(caplog: pytest.LogCaptureFixture) -> None:
    schemas_from_ddl(PG_DUMP, "postgres")

    assert [r for r in caplog.records if r.name.startswith("sqlglot")] == []
