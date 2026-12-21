from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope

from .cte import build_cte
from .matching import normalize_identifier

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


def _column_qualifier(column: exp.Column) -> exp.Table | None:
    """The schema-qualified table a column names (``analytics.orders`` in
    ``analytics.orders.id``), or None when its qualifier is a bare table name
    or alias, or absent."""
    if column.args.get("db") is None or not column.table:
        return None
    return exp.Table(
        this=column.args["table"],
        db=column.args["db"],
        catalog=column.args.get("catalog"),
    )


def _mark_qualified_column(column: exp.Column, qname: str) -> None:
    """Record on `column` that its schema-qualified prefix names mocked table
    `qname`, so the splice can requalify it with a name the mock CTE reference
    answers to."""
    column.meta[_MOCK_KEY] = qname


# `.meta` key marking an unaliased mocked reference whose bare table name
# another source in the same scope also uses (`FROM a.orders, b.orders`).
# Aliasing both `orders` would repeat an alias, which Postgres rejects, so such
# a reference keeps its mock CTE name instead.
_KEEP_CTE_NAME = "qt_keep_cte_name"


def _mark_keep_cte_name(table: exp.Table) -> None:
    table.meta[_KEEP_CTE_NAME] = True


_MOCK_PREFIX = "__qt_mock__"


def _mangle(qualified_name: str) -> str:
    """The base mock CTE name for a normalized qualified name.

    Dots become ``__`` and any other character that can't appear in a bare
    identifier becomes ``_``, so the name never needs quoting. This alone is
    not injective (``a.b`` and ``a__b`` share a base); :func:`_mock_cte_names`
    makes the final names unique.
    """
    body = qualified_name.replace(".", "__")
    return _MOCK_PREFIX + "".join(
        c if c.isascii() and (c.isalnum() or c == "_") else "_" for c in body
    )


def _mock_cte_names(tree: exp.Expression, mocked_order: list[str]) -> dict[str, str]:
    """Assign each mocked name a mock CTE name, unique within the statement.

    Starts from :func:`_mangle` and appends ``_2``, ``_3``, ... on a clash.
    A name clashes when it equals — case-insensitively, since the names are
    emitted unquoted and engines fold them — another mock CTE name, a CTE the
    query declares (at any depth), or a table the query references. That
    last check keeps a mock CTE from shadowing a passthrough table that happens
    to carry the same name.
    """
    taken = {cte.alias_or_name.casefold() for cte in tree.find_all(exp.CTE)}
    taken |= {table.name.casefold() for table in tree.find_all(exp.Table)}
    names: dict[str, str] = {}
    for qname in mocked_order:
        base = _mangle(qname)
        candidate, n = base, 1
        while candidate.casefold() in taken:
            n += 1
            candidate = f"{base}_{n}"
        taken.add(candidate.casefold())
        names[qname] = candidate
    return names


def _find_real_tables(tree: exp.Expression) -> list[exp.Table]:
    """Every real-table reference in `tree`, in first-seen order.

    CTE names are not sources in their defining scope, so `traverse_scope`
    naturally excludes them. A table-valued function in FROM
    (``generate_series(1, 3)``) is a Table node with a function and no name;
    it reads no table, so it is not one either (#35). Deduplicated by node
    identity so the same table object is never returned twice.
    """
    real_tables: list[exp.Table] = []
    seen_ids: set[int] = set()
    for scope in traverse_scope(tree):
        for source in scope.sources.values():
            if (
                isinstance(source, exp.Table)
                and isinstance(source.this, exp.Identifier)
                and id(source) not in seen_ids
            ):
                real_tables.append(source)
                seen_ids.add(id(source))
    return real_tables


def _cte_names(tree: exp.Expression, dialect: str) -> tuple[str, ...]:
    """The normalized names of the query's top-level CTEs, in declaration order.

    Reads only the outermost query's ``WITH`` clause — the CTEs a `select_cte`
    can target. Nested CTEs (inside a CTE body or subquery) are not in scope at
    the level `_select_cte` rewrites, so they are excluded. Returns ``()`` when
    the query carries no ``WITH``. Names fold dialect-aware, matching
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
    norm_mocks: dict[str, Sequence[Mapping[str, Any]]],
    norm_types: dict[str, dict[str, exp.DataType]],
    ignored: dict[str, tuple[str, ...]] | None = None,
    labels: dict[str, str] | None = None,
    dialect: str | None = None,
    text_bodies: bool = False,
    escape_percent: bool = False,
) -> exp.Expression:
    """Return a copy of `tree` rewritten so each mocked table is a mock CTE.

    `norm_types` maps a normalized name to the column types that apply to its
    mock, and `ignored` to its `types` names that matched no column (see
    `mocks.match_types`). `labels` maps a normalized name to the mock key the
    user wrote, so mock errors name the user's key rather than the mangled
    CTE (defaulting to the normalized name). `dialect` is the target dialect
    the result will be rendered in, and `text_bodies` whether large mocks are
    left for `_body.render_text_bodies` to write as text; both are passed
    through to :func:`build_cte`.

    Consumes the mock/passthrough decision `analyze` already made: every table
    node it marked (via :func:`_mark_mocked`) carries its resolved mock key, so
    this pass only reads marks — it does not re-discover or re-normalize tables.
    The marks ride along `tree.copy()`, so `tree` itself is left untouched.

    Each marked reference is replaced by one to its mock CTE, named by
    :func:`_mock_cte_names` so it never collides with another name. The
    reference keeps its alias, or takes the table's own name as its alias when
    it had none, so columns qualified with the table name still resolve —
    unless :func:`_mark_keep_cte_name` marked it, when it stays unaliased. A
    column marked by :func:`_mark_qualified_column` (``analytics.orders.id``)
    loses its schema and catalog parts, and names the mock CTE when its table
    kept the CTE name. Unmarked nodes — passthrough tables and
    existing-CTE references alike — are skipped. The CTEs are prepended to the
    query's ``WITH`` clause in `mocked_order`. Raises the mock-shape errors
    from :func:`build_cte` if the mock rows can't be rendered into a CTE.
    """
    tree = tree.copy()
    cte_names = _mock_cte_names(tree, mocked_order)

    new_ctes = [
        build_cte(
            cte_names[qname],
            norm_mocks[qname],
            norm_types.get(qname),
            (ignored or {}).get(qname, ()),
            label=(labels or {}).get(qname, qname),
            dialect=dialect,
            text_body=text_bodies,
            escape_percent=escape_percent,
        )
        for qname in mocked_order
    ]

    # Materialize before mutating: replacing nodes mid-traversal would disturb
    # the walk. Newly inserted CTE references carry no mark, so they are never
    # revisited even if seen.
    keep_cte_name: set[str] = set()
    for table in list(tree.find_all(exp.Table)):
        qname = _mock_key_of(table)
        if qname is None:
            continue
        new = exp.Table(this=exp.to_identifier(cte_names[qname], quoted=False))
        alias = table.args.get("alias")
        if alias is not None:
            new.set("alias", alias.copy())
        elif table.meta.get(_KEEP_CTE_NAME):
            keep_cte_name.add(qname)
        else:
            # Keep the name the rest of the query qualifies columns with:
            # `FROM orders` becomes `FROM __qt_mock__orders AS orders` (#11).
            new.set("alias", exp.TableAlias(this=table.this.copy()))
        table.replace(new)

    # `analytics.orders.id` can't name the mock CTE: requalify it with the bare
    # table name the reference is aliased as (`orders.id`) or, when that name
    # is shared in its scope, with the mock CTE name itself.
    for column in tree.find_all(exp.Column):
        qname = column.meta.get(_MOCK_KEY)
        if qname is None:
            continue
        if qname in keep_cte_name:
            column.set("table", exp.to_identifier(cte_names[qname], quoted=False))
        column.set("db", None)
        column.set("catalog", None)

    existing_with = tree.args.get("with_")
    if existing_with is None:
        tree.set("with_", exp.With(expressions=list(new_ctes)))
    else:
        existing_with.set("expressions", list(new_ctes) + existing_with.expressions)

    return tree
