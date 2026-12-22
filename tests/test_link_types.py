"""`querytest.mocks.link_types`: which `types` name types which column, with
no types involved. A contract with the R package's bridge, not user API
(docs/adr/0012-link-types-is-a-contract-with-the-r-bridge.md), so these tests
pin what R relies on: a change that would break the bridge fails here first."""

from __future__ import annotations

import inspect
import random
from typing import Any

import pytest

import querytest
import querytest.mocks
from querytest import InvalidSchemasError, QueryTestType
from querytest.mocks import TypeLinks, link_types, match_types

# --- what R relies on --------------------------------------------------------


def test_the_signature_r_calls() -> None:
    params = inspect.signature(link_types).parameters
    assert list(params) == ["label", "columns", "names", "dialect"]
    for p in params.values():
        assert p.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
        assert p.default is inspect.Parameter.empty


def test_the_result_shape_r_reads() -> None:
    assert TypeLinks._fields == ("columns", "ignored")
    links = link_types("t", ["a", "b"], ["B", "c"], "postgres")
    assert isinstance(links, TypeLinks)
    assert isinstance(links, tuple)
    assert type(links.columns) is dict
    assert type(links.ignored) is tuple
    assert links == ({"b": "B"}, ("c",))


def test_it_is_not_user_api() -> None:
    # ADR 0001 keeps the R and Python user APIs in parity; this is the
    # bridge's, so R has no counterpart to export.
    assert "link_types" not in querytest.__all__
    assert "TypeLinks" not in querytest.__all__
    assert not hasattr(querytest, "link_types")
    assert querytest.mocks.link_types is link_types


def test_the_error_class_r_maps_by_name() -> None:
    with pytest.raises(InvalidSchemasError) as excinfo:
        link_types("t", ["x"], ["x", "X"], "duckdb")
    assert type(excinfo.value).__name__ == "InvalidSchemasError"


def test_no_type_is_looked_at(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_types(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("link_types read a type")

    monkeypatch.setattr(querytest.mocks, "_parse_type", no_types)
    monkeypatch.setattr(querytest.mocks.exp.DataType, "build", no_types)
    assert link_types("t", ["amount"], ["AMOUNT", "tsvector_col"], "snowflake") == (
        {"amount": "AMOUNT"},
        ("tsvector_col",),
    )
    assert link_types("t", None, ["a", "b"], "postgres") == ({"a": "a", "b": "b"}, ())


# --- matching across dialect families ----------------------------------------


@pytest.mark.parametrize(
    ("dialect", "column", "name", "links"),
    [
        # Written the same way.
        ("postgres", "amount", "amount", True),
        ("clickhouse", "Amount", "Amount", True),
        # Folded as the dialect folds a bare name.
        ("snowflake", "amount", "AMOUNT", True),
        ("snowflake", "AMOUNT", "amount", True),
        ("postgres", "amount", "Amount", True),
        ("duckdb", "amount", "AMOUNT", True),
        ("bigquery", "amount", "Amount", True),
        # A quoted name keeps its case where the dialect keeps it...
        ("postgres", "amount", '"Amount"', False),
        ("postgres", '"Amount"', '"Amount"', True),
        ("snowflake", "amount", '"amount"', False),
        ("snowflake", "amount", '"AMOUNT"', True),
        # ...and is folded where it doesn't.
        ("duckdb", "amount", '"Amount"', True),
        ("bigquery", "amount", '"AMOUNT"', True),
        # The MySQL family ignores the case of column names, quoted or not.
        ("mysql", "amount", "AMOUNT", True),
        ("mysql", "amount", '"Amount"', True),
        ("doris", "Amount", "aMOUNT", True),
        ("starrocks", "amount", "AMOUNT", True),
        ("singlestore", "AMOUNT", "amount", True),
        # Case-sensitive dialects match the same case only.
        ("clickhouse", "amount", "Amount", False),
        ("fabric", "amount", "AMOUNT", False),
        # The exact name, as information_schema lists it.
        ("postgres", '"createdAt"', "createdAt", True),
        ("snowflake", '"createdAt"', "createdAt", True),
        ("postgres", "createdat", "createdAt", True),  # read bare
        ("clickhouse", "createdat", "createdAt", False),
    ],
)
def test_a_name_links_to_the_column_the_query_resolves_it_to(
    dialect: str, column: str, name: str, links: bool
) -> None:
    expected = ({column: name}, ()) if links else ({}, (name,))
    assert link_types("t", [column], [name], dialect) == expected


@pytest.mark.parametrize(
    ("dialect", "name"),
    [
        ("postgres", "order date"),
        ("postgres", '"order date"'),
        ("duckdb", "Order Date"),
        ("postgres", "select"),
        ("snowflake", "SELECT"),
        ("postgres", "größe"),
        ("mysql", "GRÖßE"),
        ("duckdb", "Größe"),
        ("postgres", "1st"),
        ("postgres", '"a""b"'),
    ],
)
def test_names_with_spaces_unicode_and_reserved_words(dialect: str, name: str) -> None:
    columns = ["order date", "select", "größe", "1st", '"a""b"']
    links = link_types("t", columns, [name], dialect)
    assert list(links.columns.values()) == [name]
    assert links.ignored == ()


def test_the_unquoted_spelling_of_a_quoted_name_with_a_quote_in_it() -> None:
    # 'a"b' is the exact name of the column written '"a""b"'.
    assert link_types("t", ['"a""b"'], ['a"b'], "postgres") == (
        {'"a""b"': 'a"b'},
        (),
    )


def test_the_same_spelling_wins_over_folding() -> None:
    # Degenerate Postgres rows with both id and ID: a type for ID goes to ID.
    assert link_types("t", ["id", "ID"], ["ID"], "postgres") == ({"ID": "ID"}, ())
    assert link_types("t", ["id", "ID"], ["id"], "postgres") == ({"id": "id"}, ())


def test_the_earlier_column_wins_among_equal_links() -> None:
    assert link_types("t", ["id", "ID"], ["Id"], "postgres") == ({"id": "Id"}, ())
    assert link_types("t", ["ID", "id"], ["Id"], "postgres") == ({"ID": "Id"}, ())


def test_the_bare_reading_wins_over_the_exact_name() -> None:
    columns = ['"createdAt"', "createdat"]
    assert link_types("t", columns, ["createdAt"], "postgres") == (
        {"createdat": "createdAt"},
        (),
    )


def test_a_later_rule_takes_what_an_earlier_one_left() -> None:
    # createdat takes the bare column by spelling, so createdAt, which would
    # have read bare to it too, falls back on its exact name.
    columns = ['"createdAt"', "createdat"]
    assert link_types("t", columns, ["createdAt", "createdat"], "postgres") == (
        {'"createdAt"': "createdAt", "createdat": "createdat"},
        (),
    )


def test_the_earlier_name_wins_and_a_distinct_loser_is_ignored() -> None:
    # On Postgres AMOUNT and Amount are different quoted columns, so the
    # loser could name another column: it is ignored, not an error.
    assert link_types("t", ["amount"], ["AMOUNT", "Amount"], "postgres") == (
        {"amount": "AMOUNT"},
        ("Amount",),
    )


def test_distinct_quoted_columns_each_take_their_name() -> None:
    assert link_types("t", ['"Bb"', "bb"], ["Bb", "bb"], "postgres") == (
        {'"Bb"': "Bb", "bb": "bb"},
        (),
    )


def test_columns_are_in_column_order_and_ignored_names_in_name_order() -> None:
    links = link_types(
        "t", ["c", "b", "a"], ["zz", "A", "yy", "C", "B", "xx"], "snowflake"
    )
    assert list(links.columns.items()) == [("c", "C"), ("b", "B"), ("a", "A")]
    assert links.ignored == ("zz", "yy", "xx")


# --- names of which only one could apply -------------------------------------


@pytest.mark.parametrize(
    ("dialect", "columns", "names", "message"),
    [
        (
            "duckdb",
            ["x"],
            ["x", "X"],
            "mock table 't': `types` names 'x' and 'X' are the same column in "
            "duckdb, 'x'; keep only one of them.",
        ),
        (
            "mysql",
            ["a"],
            ["A", '"a"'],
            "mock table 't': `types` names 'A' and '\"a\"' are the same column "
            "in mysql, 'a'; keep only one of them.",
        ),
        (
            "snowflake",
            ["amount"],
            ["AMOUNT", '"AMOUNT"'],
            "mock table 't': `types` names 'AMOUNT' and '\"AMOUNT\"' are the same "
            "column in snowflake, 'AMOUNT'; keep only one of them.",
        ),
        # With no rows, names that read the same bare.
        (
            "postgres",
            None,
            ["Bb", "bb"],
            "mock table 't': `types` names 'Bb' and 'bb' are the same column in "
            "postgres, 'bb'; keep only one of them, or write the one that names "
            "a quoted column in double quotes.",
        ),
        (
            "duckdb",
            None,
            ["a", "b", "B"],
            "mock table 't': `types` names 'b' and 'B' are the same column in "
            "duckdb, 'b'; keep only one of them.",
        ),
    ],
)
def test_two_names_for_one_column_raise(
    dialect: str, columns: list[str] | None, names: list[str], message: str
) -> None:
    with pytest.raises(InvalidSchemasError) as excinfo:
        link_types("t", columns, names, dialect)
    assert str(excinfo.value) == message
    # match_types raises the same.
    rows = [dict.fromkeys(columns)] if columns is not None else []
    with pytest.raises(InvalidSchemasError) as same:
        match_types("t", rows, dict.fromkeys(names, QueryTestType.INT), dialect)
    assert str(same.value) == message


def test_the_label_is_the_one_in_the_message() -> None:
    with pytest.raises(InvalidSchemasError, match=r"^mock table 'Sales\.Orders': "):
        link_types("Sales.Orders", None, ["x", "X"], "duckdb")


# --- a mock with no rows, and empty inputs -----------------------------------


def test_with_no_rows_every_name_is_a_column_in_order() -> None:
    names = ["b", '"Bb"', "createdAt", "a"]
    links = link_types("t", None, names, "postgres")
    assert list(links.columns.items()) == [(n, n) for n in names]
    assert links.ignored == ()


@pytest.mark.parametrize(
    ("columns", "names", "expected"),
    [
        (None, [], ({}, ())),
        ([], [], ({}, ())),
        (["a"], [], ({}, ())),
        # Rows with no columns: every name is ignored.
        ([], ["a", "b"], ({}, ("a", "b"))),
    ],
)
def test_empty_inputs(
    columns: list[str] | None, names: list[str], expected: tuple[Any, ...]
) -> None:
    assert link_types("t", columns, names, "postgres") == expected


def test_any_sequence_of_names_is_accepted() -> None:
    assert link_types("t", ("a",), ("A",), "snowflake") == ({"a": "A"}, ())


# --- arguments ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("columns", "names", "error", "match"),
    [
        # reticulate sends a length-1 R vector as a string.
        ("ab", ["a"], TypeError, "`columns` must be a sequence"),
        (["a"], "ab", TypeError, "`names` must be a sequence"),
        (["a"], {"a": 1}, TypeError, "`names` must be a sequence"),
        (["a"], [1], TypeError, "`names` holds 1"),
        ([None], ["a"], TypeError, "`columns` holds None"),
        (["a"], [""], ValueError, "`names` holds an empty name"),
        ([""], ["a"], ValueError, "`columns` holds an empty name"),
        (["a"], ["a", "a"], ValueError, "`names` holds 'a' twice"),
        (["a", "a"], ["a"], ValueError, "`columns` holds 'a' twice"),
        (None, ["a", "a"], ValueError, "`names` holds 'a' twice"),
    ],
)
def test_malformed_arguments_are_refused(
    columns: Any, names: Any, error: type[Exception], match: str
) -> None:
    with pytest.raises(error, match=match) as excinfo:
        link_types("t", columns, names, "postgres")
    # A bug in the caller, not a problem with the user's types.
    assert not isinstance(excinfo.value, querytest.QuerytestError)


def test_the_label_must_be_a_string() -> None:
    with pytest.raises(TypeError, match="`label` must be a string"):
        link_types(1, ["a"], ["a"], "postgres")  # ty: ignore[invalid-argument-type]


# --- one rule: match_types agrees with link_types ----------------------------

_ALPHABET = [
    "id", "ID", "Id", '"Id"', '"ID"', '"id"', "amount", "AMOUNT", "Amount",
    '"Amount"', "createdAt", '"createdAt"', "createdat", "x", "X", '"x"',
    "Bb", "bb", '"Bb"', "order date", "select", "größe", "GRÖSSE", 'a""b',
    '"a""b"', 'a"b',
]  # fmt: skip
_DIALECTS = [
    "duckdb", "postgres", "snowflake", "bigquery", "mysql", "doris",
    "clickhouse", "fabric", "tsql", "oracle", "databricks", "redshift",
]  # fmt: skip
_MEMBERS = list(QueryTestType)[: len(_ALPHABET)]


def _outcome(fn: Any, *args: Any) -> tuple[Any, ...]:
    try:
        return ("ok", fn(*args))
    except InvalidSchemasError as e:
        return ("raise", type(e), str(e))


@pytest.mark.parametrize("dialect", _DIALECTS)
def test_match_types_links_as_link_types_does(dialect: str) -> None:
    rng = random.Random(f"link_types {dialect}")
    for _ in range(250):
        columns = rng.sample(_ALPHABET, rng.randint(0, 5))
        names = rng.sample(_ALPHABET, rng.randint(0, 6))
        rows = [dict.fromkeys(columns)] if columns else []
        # Real, distinct types, so the type in each column says which name
        # it came from.
        types = dict(zip(names, _MEMBERS))
        name_of = {m.value: n for n, m in types.items()}

        got = _outcome(match_types, "t", rows, types, dialect)
        if got[0] == "ok":
            got = (
                "ok",
                [(c, name_of[t.this]) for c, t in got[1].schema.items()],
                got[1].ignored,
            )
        want = _outcome(link_types, "t", columns or None, names, dialect)
        if want[0] == "ok":
            want = ("ok", list(want[1].columns.items()), want[1].ignored)
        assert got == want, (dialect, columns, names)
