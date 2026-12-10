"""Suggestions for unused mocks and schemas, strict by default (#28), the
passthrough error with no connection (#45), and the plan's printed form and
`suggestions` (#49). The rules and wording follow the R package."""

from __future__ import annotations

import contextlib
import sqlite3
import sys

import pytest

from querytest import (
    PassthroughError,
    QuerytestError,
    QueryTestType,
    UnmockedTableError,
    UnusedSchemaError,
    analyze,
    render_mocked,
    run_mocked,
)

INVOICES = {"invoices": [{"a": 1}]}


# --- RewritePlan.suggestions --------------------------------------------------


def test_an_unused_mock_suggests_the_table_of_the_same_name() -> None:
    plan = analyze("SELECT * FROM billing.invoices", INVOICES, "postgres")

    assert plan.suggestions == {"invoices": ("billing.invoices",)}


def test_a_case_slip_is_suggested_as_a_key_that_matches() -> None:
    # Postgres keeps a quoted name's case, so the key must be quoted too. As
    # in the R package, every part is quoted when the name doesn't round-trip.
    plan = analyze('SELECT * FROM billing."Invoices"', INVOICES, "postgres")

    assert plan.suggestions == {"invoices": ('"billing"."Invoices"',)}


def test_a_near_spelling_is_suggested() -> None:
    plan = analyze("SELECT * FROM invoices", {"invoice": [{"a": 1}]}, "postgres")

    assert plan.suggestions == {"invoice": ("invoices",)}


def test_every_table_the_first_rule_finds_is_suggested() -> None:
    plan = analyze("SELECT * FROM a.invoices, b.invoices", INVOICES, "postgres")

    assert plan.suggestions == {"invoices": ("a.invoices", "b.invoices")}


def test_short_names_are_not_guessed() -> None:
    # Three letters or fewer: only an exact or case-insensitive match.
    plan = analyze("SELECT * FROM abd", {"abc": [{"a": 1}]}, "postgres")

    assert plan.suggestions == {}


def test_no_suggestion_when_nothing_is_near() -> None:
    plan = analyze("SELECT * FROM orders", INVOICES, "postgres")

    assert plan.unused_mocks == {"invoices"}
    assert plan.suggestions == {}


# --- The printed form ---------------------------------------------------------


def test_repr_of_the_issue_example() -> None:
    plan = analyze("SELECT * FROM billing.invoices", INVOICES, "postgres")

    assert repr(plan) == (
        "<RewritePlan> source dialect: postgres\n"
        "! unused mocks: invoices\n"
        "  These mock keys matched no table in the query. Usually a typo.\n"
        "  mock `invoices` matched no table; did you mean `billing.invoices`?\n"
        "  mocked:       (none)\n"
        "  passthrough:  billing.invoices\n"
        "  CTEs:         (none)"
    )


def test_repr_with_nothing_unused() -> None:
    plan = analyze(
        "WITH b AS (SELECT * FROM t) SELECT * FROM b JOIN u ON b.a = u.a",
        {"t": [{"a": 1}]},
        "duckdb",
    )

    assert repr(plan) == (
        "<RewritePlan> source dialect: duckdb\n"
        "  unused mocks: (none)\n"
        "  mocked:       t\n"
        "  passthrough:  u\n"
        "  CTEs:         b"
    )


def test_repr_lists_unused_schemas_with_suggestions() -> None:
    plan = analyze(
        "SELECT * FROM orders",
        {"orders": [{"id": 1}]},
        "postgres",
        schemas={"ordrs": {"id": QueryTestType.INT}, "zz": {"id": QueryTestType.INT}},
    )

    assert repr(plan) == (
        "<RewritePlan> source dialect: postgres\n"
        "  unused mocks: (none)\n"
        "! unused schemas: ordrs, zz\n"
        "  These `schemas` keys matched no mock, so they do nothing.\n"
        "  `ordrs` (did you mean `orders`?)\n"
        "  mocked:       orders\n"
        "  passthrough:  (none)\n"
        "  CTEs:         (none)"
    )


# --- Strict by default, with suggestions ----------------------------------------


@pytest.mark.parametrize("fn", [render_mocked, run_mocked])
def test_strict_error_suggests_the_table(fn) -> None:
    with pytest.raises(UnmockedTableError) as excinfo:
        fn("SELECT * FROM billing.invoices", INVOICES, "postgres")

    assert str(excinfo.value) == (
        "strict mode: mock keys that matched no table: invoices\n"
        "mock `invoices` matched no table; did you mean `billing.invoices`?\n"
        "With strict=False, unused mocks are allowed, so a shared fixture dict "
        "can be passed whole."
    )
    assert excinfo.value.unused == ("invoices",)


def test_strict_error_without_a_suggestion() -> None:
    with pytest.raises(UnmockedTableError) as excinfo:
        render_mocked(
            "SELECT * FROM a",
            {"a": [{"x": 1}], "zzz": [{"y": 1}], "yyy": [{"y": 1}]},
            "postgres",
        )

    assert str(excinfo.value).startswith(
        "strict mode: mock keys that matched no table: yyy, zzz\nWith strict=False"
    )
    assert excinfo.value.unused == ("yyy", "zzz")


def test_unused_schema_error_suggests_the_mock() -> None:
    with pytest.raises(UnusedSchemaError) as excinfo:
        render_mocked(
            "SELECT * FROM orders",
            {"orders": [{"id": 1}]},
            "postgres",
            schemas={"ordrs": {"id": QueryTestType.INT}},
        )

    assert "`ordrs` (did you mean `orders`?)" in str(excinfo.value)
    assert excinfo.value.unused == ("ordrs",)


# --- No connection: every table must be mocked -----------------------------------


def test_an_unmocked_table_with_no_connection_is_refused() -> None:
    # The issue's example: `u` has no mock.
    with pytest.raises(PassthroughError) as excinfo:
        run_mocked("SELECT * FROM t JOIN u ON t.a = u.a", {"t": [{"a": 1}]}, "postgres")

    assert str(excinfo.value) == (
        "The query reads table(s) with no mock: `u`. With no `connection` the "
        "query runs on an empty in-memory DuckDB database, so every table must be "
        "mocked. Add a mock, or pass a `connection` where the table exists."
    )
    assert excinfo.value.passthrough == ("u",)
    assert isinstance(excinfo.value, QuerytestError)


def test_passthrough_error_names_every_table_and_suggests_mocks() -> None:
    with pytest.raises(PassthroughError) as excinfo:
        run_mocked(
            "SELECT * FROM billing.invoices, z.b, a",
            {"invoices": [{"x": 1}]},
            "postgres",
            strict=False,
        )

    message = str(excinfo.value)
    assert message.startswith(
        "The query reads table(s) with no mock: `a`, `billing.invoices`, `z.b`."
    )
    assert message.endswith(
        "\nmock `invoices` matched no table; did you mean `billing.invoices`?"
    )
    assert excinfo.value.passthrough == ("a", "billing.invoices", "z.b")


def test_strict_error_comes_before_the_passthrough_error() -> None:
    # The unused mock is the likelier mistake, and its error names the table.
    with pytest.raises(UnmockedTableError):
        run_mocked("SELECT * FROM billing.invoices", INVOICES, "postgres")


def test_passthrough_error_is_raised_before_duckdb_is_needed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "duckdb", None)

    with pytest.raises(PassthroughError):
        run_mocked("SELECT * FROM u", {}, "duckdb")


def test_ctes_are_not_passthrough_tables() -> None:
    rows = run_mocked("WITH u AS (SELECT 1 AS a) SELECT a FROM u", {}, "duckdb")

    assert rows == [{"a": 1}]


def test_with_a_connection_passthrough_tables_are_allowed() -> None:
    with contextlib.closing(sqlite3.connect(":memory:")) as conn:
        conn.execute("CREATE TABLE u (a INTEGER, b TEXT)")
        conn.execute("INSERT INTO u VALUES (1, 'real')")

        rows = run_mocked(
            "SELECT t.a, u.b FROM t JOIN u ON t.a = u.a",
            {"t": [{"a": 1}]},
            "sqlite",
            connection=conn,
        )

    assert rows == [{"a": 1, "b": "real"}]


def test_render_mocked_allows_passthrough_tables() -> None:
    # Only run_mocked knows the query will meet an empty database.
    assert "FROM u" in render_mocked("SELECT * FROM u", {}, "duckdb")
