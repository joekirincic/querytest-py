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

from sqlglot import exp
from sqlglot.dialects.dialect import Dialect
from sqlglot.optimizer.annotate_types import annotate_types
from sqlglot.optimizer.qualify import qualify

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


def _operand_types(
    tree: exp.Expression, dialect: str, expected: int
) -> list[tuple[exp.DataType | None, exp.DataType | None]] | None:
    """Type each ``Div``'s operands by annotating a *qualified copy*, so the tree
    we ultimately render stays unqualified. Returns None when inference is
    unavailable or the division count shifts under qualification (in which case
    the caller treats every division conservatively as unprovable)."""
    try:
        annotated = annotate_types(
            qualify(tree.copy(), dialect=dialect, validate_qualify_columns=False),
            dialect=dialect,
        )
    except Exception:  # optimizer passes can fail on exotic SQL — stay safe
        return None
    divs = list(annotated.find_all(exp.Div))
    if len(divs) != expected:
        return None
    return [(d.left.type, d.right.type) for d in divs]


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
