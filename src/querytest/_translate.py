"""Translation transforms: close Translation gaps sqlglot leaves open, and
decide which of sqlglot's messages are gaps at all.

Integer division. Postgres/Redshift treat ``/`` on
integers as integer division (``7 / 2 = 3``); DuckDB's ``/`` is always true
division (``3.5``). sqlglot preserves the bare ``/`` (and even with type
annotation emits a *rounding* ``CAST``), so translating silently changes the
result. This rewrites integer ``/`` to ``//`` (``exp.IntDiv``), which DuckDB
truncates toward zero — matching Postgres on every sign.

Integer-ness is recovered from the (already spliced) mock CTEs via
``annotate_types``; where it can't be proven (passthrough tables, unknown
types), the division is left as-is and reported as a gap for the
``strict_translation`` policy to surface.

Time zones (#50): see :func:`is_session_zone_message` and
:func:`zoned_value_gaps`.
"""

from __future__ import annotations

from collections.abc import Hashable

from sqlglot import exp
from sqlglot.dialects.athena import Athena
from sqlglot.dialects.dialect import Dialect
from sqlglot.dialects.oracle import Oracle
from sqlglot.dialects.presto import Presto
from sqlglot.dialects.snowflake import Snowflake
from sqlglot.dialects.sqlite import SQLite
from sqlglot.dialects.trino import Trino
from sqlglot.dialects.tsql import TSQL
from sqlglot.optimizer.annotate_types import annotate_types
from sqlglot.optimizer.qualify import qualify

from ._body import cell_kind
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


def _typing_copy(tree: exp.Expression) -> exp.Expression:
    """A copy of `tree` for type inference, with each mock CTE's UNION cut to
    one branch per distinct row shape.

    sqlglot's qualify/annotate passes are superlinear in the number of UNION
    branches, so typing a large mock's full body is slow. The type of a UNION
    column is the coercion of its branches' types, and a mock branch's types
    depend only on each cell's kind (:func:`_body.cell_kind`), so keeping one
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
            kept.setdefault(tuple(cell_kind(e) for e in branch.expressions), branch)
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


def annotated_copy(tree: exp.Expression, dialect: str) -> exp.Expression | None:
    """A qualified, type-annotated copy of `tree` (mock bodies cut down by
    :func:`_typing_copy`); None when inference fails on exotic SQL. Node
    ``.meta`` survives the copy, so callers can find their nodes in it."""
    try:
        annotated = annotate_types(
            qualify(
                _typing_copy(tree), dialect=dialect, validate_qualify_columns=False
            ),
            dialect=dialect,
        )
    except Exception:  # optimizer passes can fail on exotic SQL — stay safe
        return None
    return annotated if isinstance(annotated, exp.Expression) else None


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
    operand's type. A column of a mock CTE has a known type — the CAST to
    its given type, or its literal — but the generator can't see it on the unqualified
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
            # Move the operands, don't copy them: a nested division is itself
            # in `divs`, and a copy would leave that entry detached from the
            # tree, so its own rewrite would change nothing.
            div.replace(exp.IntDiv(this=div.this, expression=div.expression))
        elif _is_noninteger_numeric(left) or _is_noninteger_numeric(right):
            continue  # genuine float/decimal division — '/' is already correct
        else:
            gaps.add(_gap(div))
    return tree, frozenset(gaps)


# --- Time zones (#50) ---------------------------------------------------------
#
# The rule: reading a local date or time (EXTRACT, DATE, CAST to DATE,
# DATE_TRUNC, ...) from a timestamp-with-zone is a translation gap only when
# the source type keeps something the target's type does not.
#
# Most engines' timestamp-with-zone holds an instant, and a local date or time
# is read from it in the session's time zone: Postgres and Redshift
# TIMESTAMPTZ, BigQuery TIMESTAMP (whose functions default to UTC), Snowflake
# TIMESTAMP_LTZ, Spark and Databricks TIMESTAMP. DuckDB's TIMESTAMPTZ is the
# same, so such a read gives the source engine's answer for the same session
# zone. That zone belongs to the connection, not to the translation: the
# default connection is UTC, and a caller who means another zone passes a
# connection set to it. So none of these is a gap.
#
# Some types keep each value's own UTC offset or zone, and the engine reads
# local dates and times in that offset: Snowflake TIMESTAMP_TZ, T-SQL
# DATETIMEOFFSET, and Trino's, Presto's, Athena's and Oracle's TIMESTAMP WITH
# TIME ZONE. DuckDB's TIMESTAMPTZ keeps only the instant, so translating the
# type itself loses the offset, whatever later reads it. That is one gap, for
# the type, reported whenever the query or a mock's `types` uses it.

# sqlglot's DuckDB generator flags every EXTRACT from a TIMESTAMPTZ or
# TIMESTAMPLTZ with this message, and no other construct with the same
# dependence. Under the rule above it is never a gap by itself.
_SESSION_ZONE_MESSAGE = "EXTRACT from TIMESTAMPTZ / TIMESTAMPLTZ may produce"


def number_sqlite_placeholders(
    tree: exp.Expression, source_dialect: str, target_dialect: str
) -> exp.Expression:
    """Write numbered placeholders (``$1``, ``:1``) as ``?1`` when translating
    to SQLite (#73).

    sqlglot writes them for SQLite as ``@1`` or ``:1``. SQLite reads those as
    parameters *named* "1", and Python's `sqlite3` binds a sequence to named
    parameters in order of appearance (and refuses to from Python 3.14), so
    ``$2`` written before ``$1`` took the first value. ``?1`` is SQLite's
    numbered form: a sequence binds it by number, and a mapping keyed
    ``"1"`` still works. Mutates and returns `tree`.
    """
    source = Dialect.get_or_raise(source_dialect)
    target = Dialect.get_or_raise(target_dialect)
    if not isinstance(target, SQLite) or source == target:
        return tree
    for node in list(tree.find_all(exp.Parameter, exp.Placeholder)):
        this = node.this
        if isinstance(node, exp.Parameter):
            numbered = isinstance(this, exp.Literal) and this.is_int
            number = this.name if numbered else ""
        else:
            number = this if isinstance(this, str) and this.isdigit() else ""
        if number:
            # A Var is written as its name, with no quoting.
            node.replace(exp.var(f"?{number}"))
    return tree


def is_session_zone_message(message: str) -> bool:
    """True for sqlglot's message about EXTRACT from a timestamp-with-zone,
    which is not a translation gap (see the rule above)."""
    return message.startswith(_SESSION_ZONE_MESSAGE)


# Dialects whose timestamp-with-zone type (sqlglot's TIMESTAMPTZ) keeps a UTC
# offset or zone with each value, and the name the user writes for it.
_ZONED_TYPES: tuple[tuple[type[Dialect], str], ...] = (
    (Snowflake, "TIMESTAMP_TZ"),
    (TSQL, "DATETIMEOFFSET"),
    (Athena, "TIMESTAMP WITH TIME ZONE"),
    (Trino, "TIMESTAMP WITH TIME ZONE"),
    (Presto, "TIMESTAMP WITH TIME ZONE"),
    (Oracle, "TIMESTAMP WITH TIME ZONE"),
)


def _zoned_type_name(dialect: Dialect) -> str | None:
    for cls, name in _ZONED_TYPES:
        if isinstance(dialect, cls):
            return name
    return None


def _uses_timestamptz(node: exp.Expression) -> bool:
    return any(dt.this == exp.DType.TIMESTAMPTZ for dt in node.find_all(exp.DataType))


def zoned_value_gaps(
    tree: exp.Expression,
    mock_types: list[exp.DataType],
    source_dialect: str,
    target_dialect: str,
) -> frozenset[str]:
    """The gap for a source type that keeps each value's own UTC offset, when
    the query (`tree`, as parsed in the source dialect) or a mocked column's
    given type (`mock_types`) uses it and the target's type does not keep
    one.

    Types are seen where they are written: a CAST or typed literal in the
    query, or a mock's `types` entry for a column its rows have. A
    passthrough column of such a type is not."""
    source = Dialect.get_or_raise(source_dialect)
    target = Dialect.get_or_raise(target_dialect)
    name = _zoned_type_name(source)
    if source == target or name is None or _zoned_type_name(target) is not None:
        return frozenset()
    if not (_uses_timestamptz(tree) or any(map(_uses_timestamptz, mock_types))):
        return frozenset()
    return frozenset(
        {
            f"{name} keeps each value's own UTC offset, which its translation "
            f"to {target_dialect} does not: a local date or time read from it "
            "(EXTRACT, DATE, CAST to DATE, DATE_TRUNC, ...) uses the session "
            "time zone instead"
        }
    )
