from __future__ import annotations

import pytest
import sqlglot
from sqlglot import exp

from querytest import MockKeyError, QuerytestError
from querytest.matching import (
    normalize_column,
    normalize_key,
    normalize_quoted_column,
    normalize_table,
)


def _table_of(sql: str, dialect: str) -> exp.Table:
    parsed = sqlglot.parse_one(sql, read=dialect)
    table = parsed.find(exp.Table)
    assert table is not None
    return table


def test_postgres_unquoted_lowercases() -> None:
    t = _table_of("SELECT * FROM Users", "postgres")
    assert normalize_table(t, "postgres") == "users"


def test_postgres_quoted_preserves_case() -> None:
    t = _table_of('SELECT * FROM "Users"', "postgres")
    assert normalize_table(t, "postgres") == "Users"


def test_qualified_name_three_parts() -> None:
    t = _table_of("SELECT * FROM proj.dataset.table", "bigquery")
    assert normalize_table(t, "bigquery") == "proj.dataset.table"


def test_normalize_key_round_trip() -> None:
    assert normalize_key("Users", "postgres") == "users"
    assert normalize_key('"Users"', "postgres") == "Users"
    assert normalize_key("a.b", "postgres") == "a.b"


# --- #9: a mock key must be exactly one table name --------------------------


@pytest.mark.parametrize(
    "key",
    [
        "raw orders",  # read as table `raw` aliased `orders`
        "raw.orders AS o",
        "raw.orders, x",
        "raw.orders WHERE 1=1",
        "raw.orders.extra.x",  # four parts: one was silently dropped
        "raw.",
        "",
        "   ",
        "x()",
        "1abc",
        "(SELECT 1)",
    ],
)
def test_malformed_mock_key_raises_quoting_the_key(key: str) -> None:
    with pytest.raises(MockKeyError) as excinfo:
        normalize_key(key, "postgres")
    assert f"mocks key {key!r} is not a valid table name" in str(excinfo.value)


def test_mock_key_error_is_a_value_error() -> None:
    # Malformed keys used to raise ValueError (or sqlglot's ParseError); keep
    # `except ValueError` working.
    assert issubclass(MockKeyError, ValueError)
    assert issubclass(MockKeyError, QuerytestError)


def test_key_error_names_the_argument_given() -> None:
    # For a wrapper whose own argument holds the keys.
    with pytest.raises(MockKeyError, match="fixtures key 'raw orders'"):
        normalize_key("raw orders", "postgres", argument="fixtures")


@pytest.mark.parametrize(
    ("key", "dialect", "expected"),
    [
        ("  raw.orders  ", "postgres", "raw.orders"),
        ('"Raw"."Orders"', "postgres", "Raw.Orders"),
        ('"my table"', "postgres", "my table"),
        ("wh.raw.orders", "duckdb", "wh.raw.orders"),
        ("`my-proj.ds.t`", "bigquery", "my-proj.ds.t"),
        ("RAW.ORDERS", "snowflake", "RAW.ORDERS"),
    ],
)
def test_valid_mock_keys_still_normalize(key: str, dialect: str, expected: str) -> None:
    assert normalize_key(key, dialect) == expected


def test_normalize_key_error_attributes() -> None:
    with pytest.raises(MockKeyError) as excinfo:
        normalize_key("a b", "postgres", argument="fixtures")
    assert (excinfo.value.argument, excinfo.value.keys) == ("fixtures", ("a b",))


# --- #109: mock column names fold as the query's identifiers do -------------


@pytest.mark.parametrize(
    ("name", "dialect", "expected"),
    [
        ("Amount", "postgres", "amount"),
        ('"Amount"', "postgres", "Amount"),
        ("amount", "snowflake", "AMOUNT"),
        ("AMOUNT", "snowflake", "AMOUNT"),
        ('"amount"', "snowflake", "amount"),
        ('"Amount"', "duckdb", "amount"),
        ("Amount", "duckdb, normalization_strategy = case_sensitive", "Amount"),
        ("order id", "postgres", "order id"),
        ('"a""b"', "postgres", 'a"b'),
        # Column names in the MySQL family are case-insensitive, quoted or
        # not, though sqlglot folds its identifiers as case-sensitive.
        ("Amount", "mysql", "amount"),
        ('"Amount"', "mysql", "amount"),
        ("AMOUNT", "doris", "amount"),
        ("AMOUNT", "starrocks", "amount"),
        ("AMOUNT", "singlestore", "amount"),
        ("Amount", "mysql, normalization_strategy = case_sensitive", "amount"),
        # ClickHouse and Fabric keep the case.
        ("Amount", "clickhouse", "Amount"),
        ("Amount", "fabric", "Amount"),
    ],
)
def test_normalize_column(name: str, dialect: str, expected: str) -> None:
    assert normalize_column(name, dialect) == expected


@pytest.mark.parametrize(
    ("name", "dialect", "expected"),
    [
        # The exact name, as information_schema lists it.
        ("createdAt", "postgres", "createdAt"),
        ("amount", "snowflake", "amount"),
        ('"createdAt"', "postgres", "createdAt"),
        ('a"b', "postgres", 'a"b'),
        # Where quoted names fold too, it folds.
        ("createdAt", "duckdb", "createdat"),
        ("createdAt", "mysql", "createdat"),
    ],
)
def test_normalize_quoted_column(name: str, dialect: str, expected: str) -> None:
    assert normalize_quoted_column(name, dialect) == expected
