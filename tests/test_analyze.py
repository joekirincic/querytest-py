from __future__ import annotations

from typing import cast

import duckdb
import pytest
import sqlglot
from sqlglot import exp

from querytest import (
    QueryTestType,
    RewritePlan,
    analyze,
    mock_table,
    render_mocked,
    run_mocked,
)
from querytest._ast import _mangle
from querytest.errors import (
    InvalidSchemasError,
    MissingSchemaError,
    MockKeyError,
    MultipleStatementsError,
    SchemaTypeError,
)


def _cte_names(rendered: str, dialect: str = "postgres") -> set[str]:
    tree = cast(exp.Expression, sqlglot.parse_one(rendered, read=dialect))
    with_clause = tree.args.get("with_")
    return {c.alias_or_name for c in with_clause.expressions} if with_clause else set()


def test_plan_splits_mocked_and_passthrough() -> None:
    plan = analyze(
        "SELECT * FROM events e JOIN dim_date d ON e.d = d.d",
        {"events": [{"d": 1}]},
        source_dialect="duckdb",
    )
    assert isinstance(plan, RewritePlan)
    assert plan.mocked == frozenset({"events"})
    assert plan.passthrough == frozenset({"dim_date"})
    assert plan.unused_mocks == frozenset()


def test_plan_unused_mocks_detects_typo() -> None:
    # Correct SQL, typo'd mock key: the real table passes through and the
    # mock is dead. This is the silent-failure case strict now guards.
    plan = analyze(
        "SELECT * FROM analytics.events",
        {"analyitcs.events": [{"id": 1}]},
        source_dialect="postgres",
    )
    assert plan.mocked == frozenset()
    assert plan.passthrough == frozenset({"analytics.events"})
    assert plan.unused_mocks == frozenset({"analyitcs.events"})


def test_mocked_report_matches_spliced_ctes() -> None:
    # The report (`plan.mocked`) and the rewrite (`to_sql`) are now one
    # decision, not two derivations that must be kept in agreement. This query
    # stresses every branch at once: an existing CTE `d` that must NOT be mocked,
    # a mocked table inside a subquery, a preserved alias, and the same mocked
    # table referenced twice. The mock CTEs actually spliced must be exactly the
    # mangled forms of what `plan.mocked` reports.
    plan = analyze(
        "WITH d AS (SELECT 1 AS x) "
        "SELECT e.id FROM (SELECT * FROM events e2) sub "
        "JOIN d ON d.x = sub.id, events e",
        {"events": [{"id": 1}]},
        source_dialect="postgres",
    )
    assert plan.mocked == frozenset({"events"})
    mocked_ctes = {n for n in _cte_names(plan.to_sql()) if n.startswith("__qt_mock__")}
    assert mocked_ctes == {_mangle(q) for q in plan.mocked}


def test_plan_names_are_normalized() -> None:
    # Unquoted postgres identifiers fold to lowercase; the plan reports the
    # normalized form.
    plan = analyze(
        "SELECT * FROM Users",
        {"users": [{"id": 1}]},
        source_dialect="postgres",
    )
    assert plan.mocked == frozenset({"users"})


def test_to_sql_defaults_to_source_dialect() -> None:
    plan = analyze("SELECT * FROM t", {"t": [{"id": 1}]}, source_dialect="postgres")
    assert "__qt_mock__t" in plan.to_sql()


def test_to_sql_target_dialect_and_repeatable() -> None:
    plan = analyze("SELECT * FROM t", {"t": [{"id": 1}]}, source_dialect="postgres")
    # A single plan renders to multiple targets; rendering does not consume it.
    assert "__qt_mock__t" in plan.to_sql("sqlite")
    assert "__qt_mock__t" in plan.to_sql("duckdb")
    assert "__qt_mock__t" in plan.to_sql()


def test_analyze_is_lazy_over_mock_rows() -> None:
    # An empty mock without types can't build a CTE, but analysis only
    # needs matching — so `analyze` succeeds and the error surfaces at to_sql.
    plan = analyze("SELECT * FROM t", {"t": []}, source_dialect="postgres")
    assert plan.mocked == frozenset({"t"})
    with pytest.raises(MissingSchemaError):
        plan.to_sql()


def test_partial_mock_assertion_workflow() -> None:
    # Mock one table, pass another through to a real connection, and assert
    # exactly which was which — the workflow strict alone cannot express.
    conn = duckdb.connect(":memory:")
    conn.execute("CREATE TABLE dim_date (d DATE, is_weekend BOOLEAN)")
    conn.execute(
        "INSERT INTO dim_date VALUES ('2024-01-06', true), ('2024-01-08', false)"
    )

    sql = (
        "SELECT d.is_weekend, COUNT(*) AS n "
        "FROM analytics.events e JOIN dim_date d ON e.event_date = d.d "
        "GROUP BY d.is_weekend ORDER BY d.is_weekend"
    )
    mocks = {
        "analytics.events": mock_table(
            [
                {"event_date": "2024-01-06", "user_id": 1},
                {"event_date": "2024-01-08", "user_id": 2},
            ],
            types={"event_date": QueryTestType.DATE, "user_id": QueryTestType.BIGINT},
        )
    }

    plan = analyze(sql, mocks, source_dialect="duckdb")
    assert plan.mocked == frozenset({"analytics.events"})
    assert plan.passthrough == frozenset({"dim_date"})
    assert not plan.unused_mocks

    rows = run_mocked(sql, mocks, source_dialect="duckdb", connection=conn)
    assert rows == [{"is_weekend": False, "n": 1}, {"is_weekend": True, "n": 1}]


def test_analyze_rejects_a_malformed_mock_key() -> None:
    # Before #9 this reported an unused mock named 'raw', which the user never
    # wrote.
    with pytest.raises(MockKeyError, match="mocks key 'raw orders'"):
        analyze("SELECT * FROM raw.orders", {"raw orders": []}, "postgres")


def test_analyze_rejects_a_malformed_key_of_a_typed_mock() -> None:
    # Types travel with the mock, so their table is the mock key's (#109).
    with pytest.raises(MockKeyError, match="mocks key 'raw.orders AS o'"):
        analyze(
            "SELECT * FROM raw.orders",
            {"raw.orders AS o": mock_table([{"x": 1}], types={"x": "INT"})},
            "postgres",
        )


# --- #2: keys that normalize to the same name -------------------------------


def test_mock_keys_folding_to_one_name_raise() -> None:
    # Before #2 the later key silently won and the earlier one was not even
    # reported as unused, so strict could not catch it.
    mocks = {"Orders": [{"x": 1}], "orders": [{"x": 2}]}
    with pytest.raises(MockKeyError) as excinfo:
        analyze("SELECT * FROM orders", mocks, source_dialect="postgres")
    assert str(excinfo.value) == (
        "mocks keys 'Orders' and 'orders' both normalize to 'orders'; "
        "keep only one of them."
    )


def test_types_names_folding_to_one_column_raise() -> None:
    # Only one of them could apply, so neither silently wins (#109).
    with pytest.raises(InvalidSchemasError) as excinfo:
        analyze(
            "SELECT * FROM a.t",
            {"a.t": mock_table([{"x": 1}], types={"x": "INT", "X": "BIGINT"})},
            source_dialect="duckdb",
        )
    assert str(excinfo.value) == (
        "mock table 'a.t': `types` names 'x' and 'X' are the same column in "
        "duckdb, 'x'; keep only one of them."
    )
    assert not isinstance(excinfo.value, SchemaTypeError)


def test_types_names_distinct_after_quoting_are_not_duplicates() -> None:
    # On Postgres a quoted "X" and a bare x are different columns.
    plan = analyze(
        "SELECT * FROM t",
        {"t": mock_table([{"x": 1, '"X"': 2}], types={"x": "INT", '"X"': "BIGINT"})},
        source_dialect="postgres",
    )
    assert 'CAST(2 AS BIGINT) AS "X"' in plan.to_sql()


def test_keys_distinct_after_quoting_are_not_duplicates() -> None:
    # On postgres a quoted "Orders" and a bare orders are different tables.
    plan = analyze(
        'SELECT * FROM "Orders", orders',
        {'"Orders"': [{"x": 1}], "orders": [{"y": 2}]},
        source_dialect="postgres",
    )
    assert plan.mocked == frozenset({"Orders", "orders"})


# --- #7: one statement only -------------------------------------------------


@pytest.mark.parametrize(
    ("sql", "kinds"),
    [
        ("SELECT 1 FROM t; SELECT 2 FROM t", "SELECT, SELECT"),
        ("CREATE TEMP TABLE x AS SELECT * FROM t; SELECT * FROM x", "CREATE, SELECT"),
        ("SELECT 1 FROM t;; SELECT 2 FROM t", "SELECT, SELECT"),
    ],
)
def test_multiple_statements_raise(sql: str, kinds: str) -> None:
    # Before #7 these came back unrewritten, so they ran against real data.
    with pytest.raises(MultipleStatementsError) as excinfo:
        analyze(sql, {"t": [{"x": 1}]}, source_dialect="duckdb")
    assert str(excinfo.value) == (
        f"querytest rewrites one statement; found 2 ({kinds}). Run setup "
        "statements yourself and pass the query on its own."
    )


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT x FROM t",
        "SELECT x FROM t;",
        "SELECT x FROM t;;",
        ";SELECT x FROM t",
        "SELECT x FROM t; -- a trailing comment",
        "SELECT x FROM t; /* a trailing comment */ ;",
        "-- a leading comment\nSELECT x FROM t;",
    ],
)
def test_one_statement_with_stray_semicolons_and_comments_is_rewritten(
    sql: str,
) -> None:
    plan = analyze(sql, {"t": [{"x": 1}]}, source_dialect="duckdb")
    assert plan.mocked == frozenset({"t"})
    assert duckdb.sql(plan.to_sql()).fetchall() == [(1,)]


# --- #10: types are validated eagerly ---------------------------------------


@pytest.mark.parametrize("value", ["not a type", "nope"])
def test_a_string_that_is_not_a_type_raises_naming_table_column_and_value(
    value: str,
) -> None:
    # Whether a string is a type depends on the source dialect, so it is
    # checked by analyze, which knows the mock's key.
    table = mock_table([{"x": 1}], types={"x": value})
    with pytest.raises(SchemaTypeError) as excinfo:
        analyze("SELECT * FROM t", {"T": table}, source_dialect="postgres")
    assert str(excinfo.value).startswith(
        f"mock table 'T', `types` column 'x': {value!r} is not a SQL type"
    )
    assert issubclass(SchemaTypeError, ValueError)


@pytest.mark.parametrize(
    ("value", "shown"), [("", "''"), ("  ", "'  '"), (42, "42"), (None, "None")]
)
def test_a_value_that_is_not_a_type_raises_from_mock_table(
    value: object, shown: str
) -> None:
    with pytest.raises(SchemaTypeError) as excinfo:
        mock_table([{"x": 1}], types={"x": value})  # ty: ignore[invalid-argument-type]
    assert str(excinfo.value).startswith(
        f"`types` of mock_table, column 'x': {shown} is not a SQL type"
    )


def test_types_that_are_not_a_mapping_raise() -> None:
    with pytest.raises(SchemaTypeError, match="`types` of mock_table must map"):
        mock_table([{"x": 1}], types=["x"])  # ty: ignore[invalid-argument-type]


def test_parameterized_type_renders_verbatim() -> None:
    plan = analyze(
        "SELECT * FROM t",
        {"t": mock_table([{"x": "0.0001"}], types={"x": "NUMERIC(18, 4)"})},
        source_dialect="postgres",
    )
    assert "CAST('0.0001' AS DECIMAL(18, 4))" in plan.to_sql("duckdb")


# --- error attributes: which argument, which keys ---------------------------


def test_mock_key_error_carries_argument_and_keys() -> None:
    with pytest.raises(MockKeyError) as bad:
        analyze("SELECT * FROM t", {"raw orders": []}, source_dialect="postgres")
    assert (bad.value.argument, bad.value.keys) == ("mocks", ("raw orders",))

    with pytest.raises(MockKeyError) as dup:
        analyze(
            "SELECT * FROM t",
            {"Orders": [{"x": 1}], "orders": mock_table([], types={"x": "INT"})},
            source_dialect="postgres",
        )
    assert (dup.value.argument, dup.value.keys) == ("mocks", ("Orders", "orders"))
    assert str(dup.value).startswith("mocks keys 'Orders' and 'orders'")


def test_schema_type_error_carries_key_column_and_value() -> None:
    with pytest.raises(SchemaTypeError) as bad:
        analyze(
            "SELECT * FROM t",
            {"T": mock_table([{"x": 1}], types={"x": "nope"})},
            source_dialect="postgres",
        )
    assert (bad.value.key, bad.value.column, bad.value.value) == ("T", "x", "nope")

    # mock_table checks what it can before there is a key.
    with pytest.raises(SchemaTypeError) as not_a_type:
        mock_table([{"x": 1}], types={"x": 42})  # ty: ignore[invalid-argument-type]
    assert (not_a_type.value.key, not_a_type.value.column) == (None, "x")
    assert not_a_type.value.value == 42

    with pytest.raises(SchemaTypeError) as not_a_dict:
        mock_table([{"x": 1}], types=["x"])  # ty: ignore[invalid-argument-type]
    assert not_a_dict.value.key is None
    assert not_a_dict.value.column is None
    assert not_a_dict.value.value == ["x"]


def test_error_attributes_survive_pickling() -> None:
    import pickle

    err = pickle.loads(pickle.dumps(MockKeyError("m", argument="mocks", keys=("k",))))
    assert (str(err), err.argument, err.keys) == ("m", "mocks", ("k",))
    err2 = pickle.loads(
        pickle.dumps(SchemaTypeError("m", key="t", column="c", value=1))
    )
    assert (str(err2), err2.key, err2.column, err2.value) == ("m", "t", "c", 1)


def test_all_null_columns_report_every_mock_and_type_hint() -> None:
    mocks = {"Orders": [{"id": None, "code": None}], "items": [{"sku": None}]}
    with pytest.raises(MissingSchemaError) as caught:
        render_mocked("SELECT * FROM Orders JOIN items ON 1=1", mocks, "postgres")
    message = str(caught.value)
    assert "'Orders'" in message and "'items'" in message
    assert "'id'" in message and "'code'" in message and "'sku'" in message
    assert (
        "mocks={'Orders': mock_table(rows, types={'id': '<TYPE>', 'code': '<TYPE>'}), "
        "'items': mock_table(rows, types={'sku': '<TYPE>'})}"
    ) in message
    assert caught.value.columns == ("id", "code", "sku")
    assert "schemas=" not in message


def test_all_null_hint_skips_typed_columns_and_unused_mocks() -> None:
    mocks = {
        "t": mock_table([{"a": None, "b": None}], types={"a": "INT"}),
        "unused": [{"c": None}],
    }
    with pytest.raises(MissingSchemaError) as caught:
        render_mocked("SELECT * FROM t", mocks, "postgres", strict=False)
    message = str(caught.value)
    assert "'b'" in message
    assert "'a'" not in message
    assert "'unused'" not in message


def test_all_null_error_preserves_columns_when_pickled() -> None:
    import pickle

    from querytest.cte import resolve_mock

    with pytest.raises(MissingSchemaError) as caught:
        resolve_mock("t", [{"a": None, "b": None}])
    restored = pickle.loads(pickle.dumps(caught.value))
    assert restored.columns == ("a", "b")
    assert str(restored) == str(caught.value)


def test_all_null_error_keeps_the_hint_for_a_later_column() -> None:
    rows = [{"id": 2, "amount": None, "started_at": None}]
    mock = mock_table(rows, types={"id": "INT", "start_at": "DATE"})
    with pytest.raises(MissingSchemaError) as caught:
        render_mocked("SELECT * FROM t", {"t": mock}, "postgres")
    message = str(caught.value)
    assert "'amount'" in message and "'started_at'" in message
    assert "`start_at`" in message
