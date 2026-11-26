from __future__ import annotations

from typing import Any

from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope

from .cte import build_cte
from .matching import normalize_identifier
from .types import SqlglotType

# The `.meta` key under which `analyze` records a mocked table's resolved mock
# key on its AST node. Marking during analysis lets `_splice_mock_ctes` replace
# the node later without re-discovering or re-normalizing it — the mock/
# passthrough decision is made exactly once. Defined here so the convention
# lives in a single place; `analyze` writes it via `_mark_mocked`, this module
# reads it via `_mock_key_of`, and the splice tests set up marked trees the
# same way.
_MOCK_KEY = "qt_mock_key"


def _mark_mocked(table: exp.Table, qname: str) -> None:
    """Record on `table` that it resolved to mock key `qname`."""
    table.meta[_MOCK_KEY] = qname


def _mock_key_of(table: exp.Table) -> str | None:
    """The mock key `table` was marked with, or None if it is not mocked."""
    return table.meta.get(_MOCK_KEY)


def _mangle(qualified_name: str) -> str:
    return "__qt_mock__" + qualified_name.replace(".", "__")


def _find_real_tables(tree: exp.Expression) -> list[exp.Table]:
    """Every real-table reference in `tree`, in first-seen order.

    CTE names are not sources in their defining scope, so `traverse_scope`
    naturally excludes them. Deduplicated by node identity so the same
    table object is never returned twice.
    """
    real_tables: list[exp.Table] = []
    seen_ids: set[int] = set()
    for scope in traverse_scope(tree):
        for source in scope.sources.values():
            if isinstance(source, exp.Table) and id(source) not in seen_ids:
                real_tables.append(source)
                seen_ids.add(id(source))
    return real_tables


def _cte_names(tree: exp.Expression, dialect: str) -> tuple[str, ...]:
    """The normalized names of the query's top-level CTEs, in declaration order.

    Reads only the outermost query's ``WITH`` clause — the CTEs a `select_cte`
    can target. Nested CTEs (inside a CTE body or subquery) are not in scope at
    the level `_select_cte` rewrites, so they are excluded. Returns ``()`` when
    the top statement carries no ``WITH`` (a plain query, or a DDL/DML wrapper
    whose ``WITH`` is not on the top node). Names fold dialect-aware, matching
    `matching.normalize_table`, so they compare against a normalized
    `select_cte`.
    """
    with_ = tree.args.get("with_")
    if with_ is None:
        return ()
    names: list[str] = []
    for cte in with_.expressions:
        ident = cte.args["alias"].this
        names.append(
            normalize_identifier(ident.name, dialect, quoted=ident.args.get("quoted"))
        )
    return tuple(names)


def _select_cte(
    tree: exp.Expression, normalized_name: str, dialect: str
) -> exp.Expression:
    """Rewrite the outermost query to ``SELECT * FROM <cte>``, keeping its
    ``WITH``.

    Swaps the top query's body (projections, FROM, WHERE, …) for a plain
    ``SELECT *`` reading from the CTE whose normalized alias equals
    `normalized_name`, transplanting the existing ``WITH`` unchanged — so every
    CTE definition is preserved exactly, later ones simply going unreferenced.
    The caller must have validated `normalized_name` against
    :func:`_cte_names`; this assumes a match exists. Mutates and returns `tree`
    (callers pass a throwaway copy).
    """
    with_ = tree.args["with_"]
    target_alias = next(
        cte.args["alias"].this
        for cte in with_.expressions
        if normalize_identifier(
            cte.args["alias"].this.name,
            dialect,
            quoted=cte.args["alias"].this.args.get("quoted"),
        )
        == normalized_name
    )

    tree.set("with_", None)
    new_query = exp.select(exp.Star()).from_(exp.Table(this=target_alias.copy()))
    new_query.set("with_", with_)
    return new_query


def _splice_mock_ctes(
    tree: exp.Expression,
    mocked_order: list[str],
    norm_mocks: dict[str, list[dict[str, Any]]],
    norm_schemas: dict[str, dict[str, SqlglotType]],
    labels: dict[str, str] | None = None,
) -> exp.Expression:
    """Return a copy of `tree` rewritten so each mocked table is a mock CTE.

    `labels` maps a normalized name to the mock key the user wrote, so mock
    errors name the user's key rather than the mangled CTE (defaulting to the
    normalized name).

    Consumes the mock/passthrough decision `analyze` already made: every table
    node it marked (via :func:`_mark_mocked`) carries its resolved mock key, so
    this pass only reads marks — it does not re-discover or re-normalize tables.
    The marks ride along `tree.copy()`, so `tree` itself is left untouched.

    Each marked reference is replaced by one to its mangled mock CTE (preserving
    any alias); unmarked nodes — passthrough tables and existing-CTE references
    alike — are skipped. The CTEs are prepended to the query's ``WITH`` clause in
    `mocked_order`. Raises the mock-shape errors from :func:`build_cte` if the
    mock rows can't be rendered into a CTE.
    """
    tree = tree.copy()

    new_ctes = [
        build_cte(
            _mangle(qname),
            norm_mocks[qname],
            norm_schemas.get(qname),
            label=(labels or {}).get(qname, qname),
        )
        for qname in mocked_order
    ]

    # Materialize before mutating: replacing nodes mid-traversal would disturb
    # the walk. Newly inserted CTE references carry no mark, so they are never
    # revisited even if seen.
    for table in list(tree.find_all(exp.Table)):
        qname = _mock_key_of(table)
        if qname is None:
            continue
        new = exp.to_table(_mangle(qname))
        alias = table.args.get("alias")
        if alias is not None:
            new.set("alias", alias.copy())
        table.replace(new)

    existing_with = tree.args.get("with_")
    if existing_with is None:
        tree.set("with_", exp.With(expressions=list(new_ctes)))
    else:
        existing_with.set("expressions", list(new_ctes) + existing_with.expressions)

    return tree
