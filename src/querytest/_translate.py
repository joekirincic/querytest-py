"""Translation transforms: close Translation gaps sqlglot leaves open.

Currently one transform — integer division. Postgres/Redshift treat ``/`` on
integers as integer division (``7 / 2 = 3``); DuckDB's ``/`` is always true
division (``3.5``). sqlglot preserves the bare ``/`` (and even with type
annotation emits a *rounding* ``CAST``), so translating silently changes the
result. This rewrites integer ``/`` to ``//`` (``exp.IntDiv``), which DuckDB
truncates toward zero — matching Postgres on every sign.

Integer-ness is recovered from the (already spliced) mock CTEs via
``annotate_types``; where it can't be proven (passthrough tables, unknown
types), the division is left as-is and reported as a gap for the
``strict_translation`` policy to surface.
"""

from __future__ import annotations

from collections.abc import Hashable

from sqlglot import exp
from sqlglot.dialects.dialect import Dialect
from sqlglot.optimizer.annotate_types import annotate_types
from sqlglot.optimizer.qualify import qualify

from .cte import MOCK_CTE

_INTEGER_TYPES = exp.DataType.INTEGER_TYPES
_NONINTEGER_NUMERIC = exp.DataType.NUMERIC_TYPES - exp.DataType.INTEGER_TYPES


def _uses_typed_division(dialect: str) -> bool:
    return bool(Dialect.get_or_raise(dialect).TYPED_DIVISION)


def _needs_integer_division_fix(source_dialect: str, target_dialect: str) -> bool:
    """True when the source treats integer ``/`` as integer division but the
    target does not — so a bare ``/`` would silently switch to float division."""
    return _uses_typed_division(source_dialect) and not _uses_typed_division(
        target_dialect
    )


def _is_integer(t: exp.DataType | None) -> bool:
    return t is not None and t.this in _INTEGER_TYPES


def _is_noninteger_numeric(t: exp.DataType | None) -> bool:
    return t is not None and t.this in _NONINTEGER_NUMERIC


def _cell_kind(cell: exp.Expression) -> Hashable:
    """What `annotate_types` types a mock cell by: a CAST's target type, or the
    literal's kind (string -> VARCHAR, integer -> INT, other number -> DOUBLE,
    NULL, boolean). Two cells of the same kind get the same type."""
    if isinstance(cell, exp.Alias):
        cell = cell.this
    if isinstance(cell, exp.Cast):
        # The DataType itself (structural equality and hash), not its SQL:
        # generating each cell's type was most of the cost of typing a mock.
        return ("cast", cell.to)
    if isinstance(cell, exp.Neg):
        cell = cell.this
    if isinstance(cell, exp.Literal):
        return "str" if cell.is_string else "int" if cell.is_int else "num"
    return type(cell).__name__


def _typing_copy(tree: exp.Expression) -> exp.Expression:
    """A copy of `tree` for type inference, with each mock CTE's UNION cut to
    one branch per distinct row shape.

    sqlglot's qualify/annotate passes are superlinear in the number of UNION
    branches, so typing a large mock's full body is slow. The type of a UNION
    column is the coercion of its branches' types, and a mock branch's types
    depend only on each cell's kind (:func:`_cell_kind`), so keeping one
    branch per distinct tuple of kinds yields exactly the same column types.
    Branches carry no columns or divisions, so ids and counts elsewhere in the
    tree are unaffected.

    The cut is made before copying: each full body is swapped out of `tree`
    for the copy and then restored, so `tree` ends unchanged and the full
    bodies are never deep-copied.
    """
    swapped: list[tuple[exp.CTE, exp.Expression]] = []
    for cte in tree.find_all(exp.CTE):
        if not cte.meta.get(MOCK_CTE) or not isinstance(cte.this, exp.Union):
            continue
        branches: list[exp.Expression] = []
        node: exp.Expression = cte.this
        while isinstance(node, exp.Union):
            branches.append(node.expression)
            node = node.this
        branches.append(node)
        kept: dict[tuple[Hashable, ...], exp.Expression] = {}
        for branch in reversed(branches):
            kept.setdefault(tuple(_cell_kind(e) for e in branch.expressions), branch)
        reps = [rep.copy() for rep in kept.values()]
        body = reps[0]
        for rep in reps[1:]:
            body = exp.union(body, rep, distinct=False, copy=False)
        swapped.append((cte, cte.this))
        cte.set("this", body)
    try:
        return tree.copy()
    finally:
        for cte, full in swapped:
            cte.set("this", full)


def _operand_types(
    tree: exp.Expression, dialect: str, expected: int
) -> list[tuple[exp.DataType | None, exp.DataType | None]] | None:
    """Type each ``Div``'s operands by annotating a *qualified copy*, so the tree
    we ultimately render stays unqualified. Returns None when inference is
    unavailable or the division count shifts under qualification (in which case
    the caller treats every division conservatively as unprovable)."""
    try:
        annotated = annotate_types(
            qualify(
                _typing_copy(tree), dialect=dialect, validate_qualify_columns=False
            ),
            dialect=dialect,
        )
    except Exception:  # optimizer passes can fail on exotic SQL — stay safe
        return None
    divs = list(annotated.find_all(exp.Div))
    if len(divs) != expected:
        return None
    return [(d.left.type, d.right.type) for d in divs]


_COLUMN_ID = "qt_column_id"


def annotate_column_types(tree: exp.Expression, dialect: str) -> None:
    """Give every column in `tree` the type its source resolves to, in place.

    sqlglot's generator flags constructs that may not keep their meaning in
    the target (EXTRACT from a TIMESTAMPTZ, say) only when it can see the
    operand's type. A column of a mock CTE has a known type — its schema's
    CAST, or its literal — but the generator can't see it on the unqualified
    tree it renders. So the types are resolved on a *qualified copy* (as
    :func:`fix_integer_division` does, cut down by :func:`_typing_copy`), and
    carried back to the rendered
    tree's columns through an id in ``.meta``: the rendered SQL is unchanged,
    only the column nodes' types are set. Columns whose type stays unknown,
    and every column when inference fails on exotic SQL, are left untyped.
    """
    columns = list(tree.find_all(exp.Column))
    if not columns:
        return
    for i, column in enumerate(columns):
        column.meta[_COLUMN_ID] = i
    try:
        annotated = annotate_types(
            qualify(
                _typing_copy(tree), dialect=dialect, validate_qualify_columns=False
            ),
            dialect=dialect,
        )
    except Exception:  # optimizer passes can fail on exotic SQL — stay safe
        return
    for typed in annotated.find_all(exp.Column):
        i = typed.meta.get(_COLUMN_ID)
        if i is None or typed.type is None or typed.type.is_type(exp.DType.UNKNOWN):
            continue
        columns[i].type = typed.type.copy()


def _gap(div: exp.Div) -> str:
    return (
        f"integer division not provably faithful: {div.left.sql()} / {div.right.sql()}"
    )


def fix_integer_division(
    tree: exp.Expression, source_dialect: str, target_dialect: str
) -> tuple[exp.Expression, frozenset[str]]:
    """Rewrite integer ``/`` to ``//`` for a source→target pair that disagrees on
    division semantics, and report divisions that can't be proven faithful.

    Mutates `tree` in place. For each ``/``:

    * both operands provably integer -> rewrite to ``//`` (:class:`exp.IntDiv`);
    * any operand a non-integer numeric -> leave (float division is correct);
    * otherwise (unknown operand types) -> leave, but record a gap.
    """
    if not _needs_integer_division_fix(source_dialect, target_dialect):
        return tree, frozenset()
    divs = list(tree.find_all(exp.Div))
    if not divs:
        return tree, frozenset()

    types = _operand_types(tree, target_dialect, len(divs))
    gaps: set[str] = set()
    for i, div in enumerate(divs):
        left, right = types[i] if types is not None else (None, None)
        if _is_integer(left) and _is_integer(right):
            div.replace(
                exp.IntDiv(this=div.this.copy(), expression=div.expression.copy())
            )
        elif _is_noninteger_numeric(left) or _is_noninteger_numeric(right):
            continue  # genuine float/decimal division — '/' is already correct
        else:
            gaps.add(_gap(div))
    return tree, frozenset(gaps)
