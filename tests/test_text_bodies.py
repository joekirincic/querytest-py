"""Large mocks are written as text (`querytest._body`), not built as a tree.

The text must be the SQL the tree path produces, character for character, so
most tests here render the same statement both ways and compare.
"""

from __future__ import annotations

import contextlib
import datetime
import logging
import math
import sqlite3
from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Any

import pytest
from sqlglot import exp
from sqlglot.dialects.dialect import Dialect

import querytest._body as body_module
import querytest.cte as cte_module
import querytest.plan as plan_module
from querytest import AmbiguousTypeError, analyze, run_mocked
from querytest._body import MOCK_BODY, TEXT_BODY_MIN_ROWS, encode_body
from querytest.cte import build_cte

ALL_DIALECTS = sorted(name for name in Dialect.classes if name)

# Dialects for which the text path is known not to reproduce sqlglot's output,
# so every render falls back to the tree. Athena hands a statement to a
# different generator depending on its kind.
FALLS_BACK = {"athena"}

STRINGS = [
    "plain",
    "it's",
    'say "hi"',
    "back\\slash",
    "line\nbreak",
    "ünï-çødé ✓",
    "",
    "NULL",
    "100%",
    "tab\there",
]


def awkward_rows(n: int = 37) -> list[dict[str, Any]]:
    """Rows that hold every kind of value a mock can, in columns that mix
    them, with column names that need quoting."""
    utc = datetime.timezone.utc
    return [
        {
            "id": i - 5,
            "amount": [1.5, -2.25, 1e-7, 1e20, 0.0, -0.0][i % 6],
            "name": STRINGS[i % len(STRINGS)],
            "flag": i % 3 == 0,
            "maybe": None if i % 4 == 0 else i * 1000,
            # One kind for the first thirty rows, every kind after.
            "mixed": [1, "x", None, 2.5, True, -3][i % 6] if i > 30 else 7,
            "Order Id": i,
            "select": i % 2,
            "day": datetime.date(2024, 1, 1) + datetime.timedelta(days=i % 9),
            "ts": datetime.datetime(2024, 1, 1, 12, 0, i % 60, 250000, tzinfo=utc),
            "price": [
                Decimal("1"),
                Decimal("1.0"),
                Decimal("1.00"),
                Decimal("-12.34"),
            ][i % 4],
            "ratio": [0.5, math.inf, -math.inf, 1.0, 1, True, "2.5", None][i % 8],
            "big": 2**40 + i,
            "code": "ab" if i % 2 else None,
        }
        for i in range(n)
    ]


AWKWARD_SCHEMA = {
    "mixed": "VARCHAR",
    "day": "DATE",
    "ts": "TIMESTAMP",
    "price": "DECIMAL(18, 2)",
    "ratio": "DOUBLE",
    "big": "BIGINT",
    "code": "VARCHAR(10)",
}

QUERIES = [
    ("SELECT * FROM t", None),
    (
        "WITH c AS (SELECT id, amount / 2 AS h FROM t WHERE flag) "
        "SELECT c.h, u.id FROM c JOIN t AS u ON u.id = c.id",
        None,
    ),
    ("WITH c AS (SELECT id FROM t) SELECT COUNT(*) AS n FROM c", "c"),
]


@pytest.fixture
def text_renders(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """Records each attempt to write mock bodies as text: True when it was
    used, False when the render fell back to the tree."""
    attempts: list[bool] = []
    real = plan_module.render_text_bodies

    def recording(tree, generator):
        rendered = real(tree, generator)
        attempts.append(rendered is not None)
        return rendered

    monkeypatch.setattr(plan_module, "render_text_bodies", recording)
    return attempts


Outcome = tuple[str, Any, Any]
Render = Callable[..., Outcome]


@pytest.fixture
def render() -> Iterator[Render]:
    """Render a statement, as text bodies by default or as a tree
    (``as_tree=True``). Returns the SQL and gaps, or the error raised."""
    threshold = cte_module.TEXT_BODY_MIN_ROWS

    def go(
        sql: str,
        mocks: dict[str, list[dict[str, Any]]],
        source: str,
        target: str | None = None,
        *,
        schemas: dict[str, dict[str, Any]] | None = None,
        select_cte: str | None = None,
        pretty: bool = False,
        as_tree: bool = False,
    ) -> Outcome:
        cte_module.TEXT_BODY_MIN_ROWS = 10**9 if as_tree else threshold
        try:
            plan = analyze(sql, mocks, source, schemas=schemas)
            out = plan.to_sql(target, select_cte=select_cte, pretty=pretty)
            return ("ok", out, plan.translation_gaps(target))
        except Exception as error:
            return ("error", type(error).__name__, str(error))
        finally:
            cte_module.TEXT_BODY_MIN_ROWS = threshold

    yield go
    cte_module.TEXT_BODY_MIN_ROWS = threshold


@pytest.mark.parametrize("target", ALL_DIALECTS)
def test_text_and_tree_renders_agree_in_every_dialect(
    target: str, render: Render, text_renders: list[bool]
) -> None:
    mocks = {"t": awkward_rows()}
    schemas = {"t": AWKWARD_SCHEMA}
    for source in ("duckdb", target):
        for sql, select_cte in QUERIES:
            for pretty in (False, True):
                case: dict[str, Any] = {
                    "schemas": schemas,
                    "select_cte": select_cte,
                    "pretty": pretty,
                }
                as_text = render(sql, mocks, source, target, **case)
                as_tree = render(sql, mocks, source, target, as_tree=True, **case)
                assert as_text == as_tree, (source, target, sql, pretty)

    # Not a correctness check: a dialect that stops taking the text path is
    # still right, only slow. This is here so that is noticed.
    used = any(text_renders)
    assert used == (target not in FALLS_BACK)


@pytest.mark.parametrize("pretty", [False, True])
def test_a_large_mock_agrees_across_dialects_and_layouts(
    pretty: bool, render: Render, text_renders: list[bool]
) -> None:
    mocks = {"t": awkward_rows(3000), "analytics.users": awkward_rows(25)}
    schemas = {"t": AWKWARD_SCHEMA, "analytics.users": AWKWARD_SCHEMA}
    sql = (
        "SELECT t.id, u.name FROM t "
        "JOIN analytics.users AS u ON u.id = t.id WHERE t.amount / t.id > 1"
    )
    for source, target in [("duckdb", None), ("postgres", "duckdb")]:
        case: dict[str, Any] = {"schemas": schemas, "pretty": pretty}
        as_text = render(sql, mocks, source, target, **case)
        assert as_text[0] == "ok"
        assert as_text == render(sql, mocks, source, target, as_tree=True, **case)
    assert text_renders and all(text_renders)


def test_only_mocks_at_the_threshold_are_rendered_as_text() -> None:
    rows = [{"a": i} for i in range(TEXT_BODY_MIN_ROWS)]

    small = build_cte("m", rows[:-1], text_body=True)
    large = build_cte("m", rows, text_body=True)
    plain = build_cte("m", rows)

    assert MOCK_BODY not in small.meta
    assert MOCK_BODY in large.meta
    assert MOCK_BODY not in plain.meta
    # The tree holds only what type inference needs: one row per row shape.
    assert isinstance(large.this, exp.Select)


def test_the_result_is_right_when_executed() -> None:
    rows: list[dict[str, Any]] = [
        {"id": i, "day": datetime.date(2024, 1, 1 + i % 28), "v": i / 4}
        for i in range(200)
    ]
    sql = "SELECT day, SUM(v) AS total, COUNT(*) AS n FROM t GROUP BY day ORDER BY day"
    expected: dict[datetime.date, list[float]] = {}
    for row in rows:
        expected.setdefault(row["day"], []).append(row["v"])

    out = run_mocked(sql, {"t": rows}, "duckdb", schemas={"t": {"day": "DATE"}})

    assert [(r["day"], r["total"], r["n"]) for r in out] == [
        (day, sum(vs), len(vs)) for day, vs in sorted(expected.items())
    ]

    with contextlib.closing(sqlite3.connect(":memory:")) as conn:
        count = run_mocked(
            "SELECT COUNT(*) AS n, SUM(id) AS s FROM t",
            {"t": [{"id": row["id"], "v": row["v"]} for row in rows]},
            "sqlite",
            connection=conn,
        )
    assert count == [{"n": 200, "s": sum(range(200))}]


def test_an_unrenderable_value_raises_as_on_the_tree_path(render: Render) -> None:
    rows: list[dict[str, Any]] = [{"id": i, "day": i} for i in range(40)]
    rows[33]["day"] = datetime.date(2024, 1, 1)  # needs a schema

    as_text = render("SELECT * FROM t", {"t": rows}, "duckdb")

    assert as_text[:2] == ("error", AmbiguousTypeError.__name__)
    assert "column 'day'" in as_text[2]
    assert as_text == render("SELECT * FROM t", {"t": rows}, "duckdb", as_tree=True)


def test_gaps_on_mocked_columns_are_still_reported(render: Render) -> None:
    # sqlglot reports EXTRACT(nanosecond ...) on a TIME only when it can see
    # the column's type, which it gets from the mock's schema.
    rows = [{"t": datetime.time(10, 30), "n": i} for i in range(60)]
    case: dict[str, Any] = {"schemas": {"t": {"t": "TIME"}}}
    sql = "SELECT EXTRACT(nanosecond FROM t) AS ns, n / 2 AS half FROM t"

    as_text = render(sql, {"t": rows}, "snowflake", "duckdb", **case)

    assert as_text[0] == "ok"
    assert (
        "Parameter NANOSECOND is not supported with TIME type in DuckDB" in (as_text[2])
    )
    assert as_text == render(
        sql, {"t": rows}, "snowflake", "duckdb", as_tree=True, **case
    )


def test_a_mismatch_falls_back_to_the_tree(
    render: Render,
    text_renders: list[bool],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    rows = [{"a": i, "b": str(i)} for i in range(50)]
    as_tree = render("SELECT * FROM t", {"t": rows}, "duckdb", as_tree=True)
    real = body_module._rows_text

    def wrong(*args: Any, **kwargs: Any) -> str:
        return real(*args, **kwargs).replace(" AS b", " AS  b")

    monkeypatch.setattr(body_module, "_rows_text", wrong)
    with caplog.at_level(logging.DEBUG, logger="querytest._body"):
        as_text = render("SELECT * FROM t", {"t": rows}, "duckdb")

    assert text_renders == [False]
    assert as_text == as_tree
    assert "tree instead of text" in caplog.text


def _encode(columns: dict[str, tuple[list[Any], exp.DataType | None]]):
    def literal(value: Any) -> Any:
        return exp.convert(value)

    return encode_body(
        [exp.to_identifier(name) for name in columns],
        [(values, literal, cast) for values, cast in columns.values()],
    )


def test_each_distinct_value_is_encoded_once() -> None:
    body = _encode({"a": ([1, 2, 1, 1, 2] * 8, None)})

    assert [cell.sql() for cell in body.distinct[0]] == ["1", "2"]
    assert body.codes[0] == [0, 1, 0, 0, 1] * 8


def test_values_that_render_differently_are_kept_apart() -> None:
    values = [1, 1.0, True, "1", Decimal("1"), Decimal("1.0"), 0.0, -0.0, None]
    body = _encode({"a": (values * 4, exp.DataType.build("VARCHAR"))})

    assert len(body.distinct[0]) == len(values)


def test_type_rows_are_one_per_row_shape_in_order_of_appearance() -> None:
    a = [1, 2, None, 3, "x", None] * 5
    body = _encode({"a": (a, None), "b": (list(range(30)), None)})

    assert body.type_rows == [0, 2, 4]


def test_the_check_covers_every_shape_of_value_in_every_column() -> None:
    n = 400
    ints = list(range(n))
    cast: list[Any] = ["a"] * n
    cast[137] = 5  # a number among strings, under a CAST
    cast[301] = None
    bare: list[Any] = [1.5] * n
    bare[222] = -1.5  # a negative number is a different node

    body = _encode(
        {
            "i": (ints, None),
            "c": (cast, exp.DataType.build("VARCHAR")),
            "b": (bare, None),
        }
    )

    assert {0, 1, 137, 222, 301, n - 1} <= set(body.check_rows)
    assert len(body.check_rows) < 20
