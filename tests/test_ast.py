from __future__ import annotations

from typing import cast

import sqlglot
from sqlglot import exp

from querytest._ast import (
    _find_real_tables,
    _mangle,
    _mark_mocked,
    _mock_cte_names,
    _splice_mock_ctes,
)
from querytest.matching import normalize_table


def _parse(sql: str, dialect: str = "postgres") -> exp.Expression:
    return cast(exp.Expression, sqlglot.parse_one(sql, read=dialect))


def _names(tables: list[exp.Table], dialect: str = "postgres") -> list[str]:
    return [normalize_table(t, dialect) for t in tables]


def _mark(
    tree: exp.Expression, mocked: list[str], dialect: str = "postgres"
) -> exp.Expression:
    """Mark a tree the way `analyze` does, so `_splice_mock_ctes` — which now
    reads marks rather than re-normalizing — has a marked tree to consume."""
    for table in _find_real_tables(tree):
        qname = normalize_table(table, dialect)
        if qname in mocked:
            _mark_mocked(table, qname)
    return tree


def _cte_names(tree: exp.Expression) -> list[str]:
    with_clause = tree.args.get("with_")
    return [c.alias_or_name for c in with_clause.expressions] if with_clause else []


# --- _mangle: the mangling contract lives in exactly one test ---------------


def test_mangle_replaces_dots() -> None:
    assert _mangle("analytics.events") == "__qt_mock__analytics__events"
    assert _mangle("t") == "__qt_mock__t"


def test_mangle_yields_a_bare_identifier() -> None:
    # Characters a bare identifier can't hold become `_`, so the mock CTE name
    # never needs quoting (it is emitted unquoted, alias and references alike).
    assert _mangle("my table") == "__qt_mock__my_table"
    assert _mangle('we"ird.Tbl-1') == "__qt_mock__we_ird__Tbl_1"


def test_mock_cte_names_are_unique_case_insensitively() -> None:
    tree = _parse(
        "WITH __qt_mock__c AS (SELECT 1) "
        "SELECT * FROM a.b, a__b, __qt_mock__p, p, c, __qt_mock__c",
    )
    names = _mock_cte_names(tree, ["a.b", "a__b", "p", "c", "A.B"])
    assert names == {
        "a.b": "__qt_mock__a__b",
        "a__b": "__qt_mock__a__b_2",
        "p": "__qt_mock__p_2",  # a passthrough table already has the base name
        "c": "__qt_mock__c_2",  # the query declares a CTE with the base name
        "A.B": "__qt_mock__A__B_3",  # folds onto `a.b`'s and `a__b`'s names
    }


# --- _find_real_tables: discovery, tested structurally ----------------------


def test_find_real_tables_join() -> None:
    tree = _parse("SELECT * FROM users u JOIN orders o ON o.user_id = u.id")
    assert _names(_find_real_tables(tree)) == ["users", "orders"]


def test_find_real_tables_excludes_existing_ctes() -> None:
    tree = _parse("WITH foo AS (SELECT 1 AS x) SELECT * FROM foo, bar.baz")
    # foo is a CTE, not a real table; only bar.baz is discovered.
    assert _names(_find_real_tables(tree)) == ["bar.baz"]


def test_find_real_tables_descends_into_subquery() -> None:
    tree = _parse("SELECT * FROM (SELECT * FROM raw.events) sub")
    assert _names(_find_real_tables(tree)) == ["raw.events"]


# --- _splice_mock_ctes: the AST surgery, tested by invariants ---------------


def test_splice_replaces_mocked_leaves_passthrough() -> None:
    tree = _mark(_parse("SELECT * FROM a, b"), ["a"])
    spliced = _splice_mock_ctes(
        tree,
        mocked_order=["a"],
        norm_mocks={"a": [{"x": 1}]},
        norm_schemas={},
    )
    # 'a' became a mock CTE (so it's no longer a real table); 'b' passed through.
    assert _mangle("a") in _cte_names(spliced)
    reals = _names(_find_real_tables(spliced))
    assert "a" not in reals
    assert "b" in reals


def test_splice_adds_one_cte_per_mock_in_order() -> None:
    tree = _mark(_parse("SELECT * FROM a JOIN b ON a.id = b.id"), ["a", "b"])
    spliced = _splice_mock_ctes(
        tree,
        mocked_order=["a", "b"],
        norm_mocks={"a": [{"id": 1}], "b": [{"id": 1}]},
        norm_schemas={},
    )
    assert _cte_names(spliced) == [_mangle("a"), _mangle("b")]


def test_splice_prepends_before_existing_cte() -> None:
    tree = _mark(_parse("WITH foo AS (SELECT 1 AS x) SELECT * FROM foo, bar"), ["bar"])
    spliced = _splice_mock_ctes(
        tree,
        mocked_order=["bar"],
        norm_mocks={"bar": [{"a": 1}]},
        norm_schemas={},
    )
    # Mock CTE comes first, existing 'foo' CTE is preserved after it.
    assert _cte_names(spliced) == [_mangle("bar"), "foo"]


def test_splice_preserves_alias() -> None:
    tree = _mark(_parse("SELECT e.id FROM events e"), ["events"])
    spliced = _splice_mock_ctes(
        tree,
        mocked_order=["events"],
        norm_mocks={"events": [{"id": 1}]},
        norm_schemas={},
    )
    # The rewritten FROM reference points at the mock CTE but keeps alias 'e'.
    ref = next(t for t in spliced.find_all(exp.Table) if t.name == _mangle("events"))
    assert ref.alias == "e"


def test_splice_is_pure_original_tree_untouched() -> None:
    tree = _mark(_parse("SELECT * FROM events"), ["events"])
    _ = _splice_mock_ctes(
        tree,
        mocked_order=["events"],
        norm_mocks={"events": [{"id": 1}]},
        norm_schemas={},
    )
    # The input tree still references the real table and has no WITH clause:
    # `_splice_mock_ctes` copies before rewriting, so the marked original is
    # structurally untouched.
    assert _names(_find_real_tables(tree)) == ["events"]
    assert tree.args.get("with_") is None
