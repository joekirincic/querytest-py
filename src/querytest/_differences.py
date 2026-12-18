"""Known differences between engines that sqlglot's translation leaves (#27).

Each is either fixed here with a rewrite of the tree, the way integer division
is (:mod:`._translate`), or, where no rewrite can be proven faithful, returned
as a Translation gap so that `strict_translation` covers it. Only the
differences listed below are known; the docstring of each rule says which
engines it is about and where their behaviour comes from.

Fixed, for a DuckDB target:

* A ``DECIMAL`` written without precision takes DuckDB's default,
  ``DECIMAL(18,3)``. Where the source engine's default is documented, the
  precision and scale are written out: BigQuery ``NUMERIC`` (38, 9), Redshift
  and SQL Server (18, 0), MySQL and Spark (10, 0).
* Division by zero raises in Postgres, Redshift, Snowflake and BigQuery; in
  DuckDB ``/`` returns infinity and ``//`` NULL. A divisor that can be zero
  is wrapped so that zero raises, when it is safe to write twice (columns,
  literals, arithmetic, deterministic functions, plain aggregates); any other
  divisor (a bind parameter, a subquery, ``RANDOM()``) is a gap instead,
  since testing it would evaluate or bind it a second time.
* BigQuery's and Snowflake's date arithmetic and truncation on a ``DATE``
  return a ``DATE``; DuckDB's return a ``TIMESTAMP``. Cast back.
* BigQuery's ``WEEK`` starts on Sunday (``WEEK(<day>)`` on that day), DuckDB's
  on Monday: ``EXTRACT(WEEK ...)`` and ``DATE_TRUNC(..., WEEK)`` are
  rewritten. ``EXTRACT(ISOWEEK ...)``, which DuckDB rejects, becomes its
  ``WEEK``.

Reported as gaps:

* Postgres and Redshift division with a ``NUMERIC`` operand, which stays
  ``NUMERIC`` there and becomes a ``DOUBLE`` on DuckDB.

* Postgres ``NUMERIC`` without precision (unbounded), and BigQuery
  ``BIGNUMERIC`` (more digits than DuckDB's 38).
* A date format element sqlglot did not translate (Postgres
  ``to_char(d, 'Mon YYYY')``), which DuckDB prints as written.
* Postgres one-argument ``ROUND`` on an operand not provably ``numeric`` or
  integer: Postgres rounds a ``double precision`` half to even.
* ``HASH``: every engine has its own.
* Snowflake ``FLATTEN``, which sqlglot renders as SQL DuckDB cannot run.
* ``AT TIME ZONE`` for a SQLite target, which has no equivalent.
* A date function from BigQuery or Snowflake whose operand's type querytest
  cannot see, since a ``DATE`` would need the cast above.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from sqlglot import exp
from sqlglot.dialects.bigquery import BigQuery
from sqlglot.dialects.dialect import Dialect
from sqlglot.dialects.duckdb import DuckDB
from sqlglot.dialects.mysql import MySQL
from sqlglot.dialects.postgres import Postgres
from sqlglot.dialects.redshift import Redshift
from sqlglot.dialects.snowflake import Snowflake
from sqlglot.dialects.spark import Spark
from sqlglot.dialects.sqlite import SQLite
from sqlglot.dialects.tsql import TSQL

_TYPE_ID = "qt_type_id"

# Typing is injected (`_translate._annotated_copy`) to avoid an import cycle.
Annotate = Callable[[exp.Expression, str], exp.Expression | None]


def _types(
    tree: exp.Expression, nodes: list[exp.Expression], dialect: str, annotate: Annotate
) -> list[exp.DataType | None]:
    """The type of each of `nodes` (all within `tree`), inferred on an
    annotated copy; None where it is unknown or inference fails."""
    if not nodes:
        return []
    for i, node in enumerate(nodes):
        node.meta[_TYPE_ID] = i
    found: list[exp.DataType | None] = [None] * len(nodes)
    try:
        annotated = annotate(tree, dialect)
        if annotated is not None:
            for node in annotated.walk():
                i = node.meta.get(_TYPE_ID)
                if i is None or node.type is None:
                    continue
                if not node.type.is_type(exp.DType.UNKNOWN):
                    found[i] = node.type
    finally:
        for node in nodes:
            node.meta.pop(_TYPE_ID, None)
    return found


# --- DECIMAL precision -------------------------------------------------------

# The precision and scale a bare DECIMAL/NUMERIC has in the source engine, from
# its documentation. Subclasses first: Redshift is a Postgres dialect.
_DECIMAL_DEFAULTS: tuple[tuple[type[Dialect], tuple[int, int] | None], ...] = (
    (Redshift, (18, 0)),
    (Postgres, None),  # unbounded: no DuckDB equivalent
    (BigQuery, (38, 9)),
    (TSQL, (18, 0)),
    (MySQL, (10, 0)),
    (Spark, (10, 0)),
)


def _decimal_default(source: Dialect) -> tuple[bool, tuple[int, int] | None]:
    """(known, default) for `source`'s bare DECIMAL."""
    for cls, default in _DECIMAL_DEFAULTS:
        if isinstance(source, cls):
            return True, default
    return False, None


def _bare_decimal(dt: exp.DataType) -> bool:
    return dt.this == exp.DType.DECIMAL and not dt.expressions


def fix_decimal_type(
    dt: exp.DataType, source: Dialect, gaps: set[str], source_name: str
) -> exp.DataType:
    """`dt` with the source's default precision written out, or unchanged,
    recording a gap where the source's DECIMAL has no DuckDB equivalent."""
    if dt.this == exp.DType.BIGDECIMAL and isinstance(source, BigQuery):
        gaps.add(
            "BIGNUMERIC: bigquery keeps up to 76 digits, duckdb's DECIMAL at "
            "most 38, so values are rounded"
        )
        return dt
    if not _bare_decimal(dt):
        return dt
    known, default = _decimal_default(source)
    if not known:
        return dt
    if default is None:
        gaps.add(
            f"NUMERIC without a precision is unbounded in {source_name}; on "
            "duckdb it is DECIMAL(18, 3), which rounds to 3 decimal places. "
            "Give the precision and scale, e.g. NUMERIC(38, 10)"
        )
        return dt
    precision, scale = default
    return exp.DataType.build(f"DECIMAL({precision}, {scale})")


def _fix_decimals(
    tree: exp.Expression, source: Dialect, gaps: set[str], source_name: str
) -> None:
    for dt in list(tree.find_all(exp.DataType)):
        fixed = fix_decimal_type(dt, source, gaps, source_name)
        if fixed is not dt:
            dt.replace(fixed)


def fix_schema_decimals(
    schemas: dict[str, dict[str, exp.DataType]],
    source_dialect: str,
    target_dialect: str,
) -> tuple[dict[str, dict[str, exp.DataType]], frozenset[str]]:
    """Mock schemas with the source's default DECIMAL precision written out,
    for a DuckDB target. Done before the mocks are spliced, so that a mock
    written as text carries it too."""
    source = Dialect.get_or_raise(source_dialect)
    target = Dialect.get_or_raise(target_dialect)
    if source == target or not isinstance(target, DuckDB):
        return schemas, frozenset()
    gaps: set[str] = set()
    name = source_dialect.split(",")[0].strip()
    fixed = {
        table: {
            col: fix_decimal_type(dt, source, gaps, name) for col, dt in cols.items()
        }
        for table, cols in schemas.items()
    }
    return fixed, frozenset(gaps)


# --- Division by zero --------------------------------------------------------

_DIVISION_RAISES = (Postgres, Snowflake, BigQuery)  # Redshift is a Postgres


def _nonzero_literal(node: exp.Expression) -> bool:
    while isinstance(node, exp.Paren):
        node = node.this
    if isinstance(node, exp.Neg):
        node = node.this
    if not (isinstance(node, exp.Literal) and not node.is_string):
        return False
    try:
        return float(node.this) != 0
    except ValueError:
        return False


# A divisor the guard may write twice: the zero test and the division must
# see the same value, bind no parameter twice and do the work only once more
# on something cheap. So: columns, literals, arithmetic, casts, deterministic
# scalar functions and plain aggregates (``x / COUNT(*)``). A parameter, a
# subquery, a volatile function (``RANDOM()``) or anything else is not.
_REPEAT_SAFE: tuple[type[exp.Expression], ...] = (
    exp.Column,
    exp.Identifier,
    exp.Star,
    exp.Literal,
    exp.Null,
    exp.Boolean,
    exp.Paren,
    exp.Neg,
    exp.Cast,
    exp.TryCast,
    exp.DataType,
    exp.DataTypeParam,
    exp.Add,
    exp.Sub,
    exp.Mul,
    exp.Div,
    exp.IntDiv,
    exp.Mod,
    exp.Abs,
    exp.Coalesce,
    exp.Nullif,
    exp.Greatest,
    exp.Least,
    exp.Round,
    exp.Floor,
    exp.Ceil,
    exp.Sum,
    exp.Count,
    exp.Avg,
    exp.Min,
    exp.Max,
    exp.Distinct,
)


def _repeat_safe(node: exp.Expression) -> bool:
    return all(isinstance(n, _REPEAT_SAFE) for n in node.walk())


def _cannot_be_zero(node: exp.Expression) -> bool:
    """A non-zero number, or ``NULLIF(x, 0)``, the usual guard against
    dividing by zero (NULL, never zero)."""
    while isinstance(node, exp.Paren):
        node = node.this
    if _nonzero_literal(node):
        return True
    return isinstance(node, exp.Nullif) and _is_zero(node.expression)


def _is_zero(node: exp.Expression) -> bool:
    while isinstance(node, exp.Paren):
        node = node.this
    if not (isinstance(node, exp.Literal) and not node.is_string):
        return False
    try:
        return float(node.this) == 0
    except ValueError:
        return False


def _guard_division_by_zero(
    tree: exp.Expression, source_name: str, gaps: set[str]
) -> None:
    """Make a zero divisor raise, as it does in the source engine, where the
    divisor can be tested without evaluating or binding it twice; report a
    gap for every other divisor."""
    for div in list(tree.find_all(exp.Div, exp.IntDiv)):
        divisor = div.expression
        if div.args.get("safe") or _cannot_be_zero(divisor):
            continue
        if not _repeat_safe(divisor):
            gaps.add(
                f"division by {divisor.sql('duckdb')}: a zero divisor raises "
                f"an error in {source_name} and gives NULL or infinity on "
                "duckdb, and this divisor cannot be tested for zero without "
                "evaluating it twice"
            )
            continue
        guarded = exp.Case(
            ifs=[
                exp.If(
                    this=exp.EQ(this=divisor.copy(), expression=exp.Literal.number(0)),
                    true=exp.Anonymous(
                        this="ERROR",
                        expressions=[exp.Literal.string("division by zero")],
                    ),
                )
            ],
            default=divisor,
        )
        div.set("expression", guarded)


# --- Decimal division ------------------------------------------------------------


def _decimal_division_gaps(
    tree: exp.Expression,
    source_name: str,
    target_dialect: str,
    gaps: set[str],
    annotate: Annotate,
) -> None:
    """Postgres and Redshift divide a NUMERIC by anything and keep a NUMERIC,
    with its own scale; DuckDB divides a DECIMAL as a DOUBLE, so the result
    differs after its 15th or 16th digit (``NUMERIC(12, 2) / 3`` is
    3.3333333333333333 there, 3.3333333333333335 on DuckDB). Reported for each
    division with an operand typed DECIMAL; operands of unknown type are not
    reported."""
    divs = list(tree.find_all(exp.Div))
    operands = [op for div in divs for op in (div.this, div.expression)]
    types = _types(tree, operands, target_dialect, annotate)
    for i, div in enumerate(divs):
        left, right = types[2 * i], types[2 * i + 1]
        if any(t is not None and t.is_type(exp.DType.DECIMAL) for t in (left, right)):
            gaps.add(
                f"division {div.sql('duckdb')}: a NUMERIC divided in "
                f"{source_name} stays NUMERIC, while duckdb divides a DECIMAL "
                "as a DOUBLE, so the digits after the 15th or 16th differ"
            )


# --- Date functions that return a DATE -----------------------------------------

_DATE_UNITS = {"DAY", "WEEK", "ISOWEEK", "MONTH", "QUARTER", "YEAR", "ISOYEAR"}
_DATE_FUNCS = (exp.DateAdd, exp.DateSub, exp.DateTrunc, exp.TimestampTrunc)
_WEEKDAYS = [
    "MONDAY",
    "TUESDAY",
    "WEDNESDAY",
    "THURSDAY",
    "FRIDAY",
    "SATURDAY",
    "SUNDAY",
]


def _unit_name(unit: exp.Expression | None) -> str | None:
    if unit is None:
        return None
    if isinstance(unit, exp.WeekStart):
        return "WEEK"
    return unit.name.upper() or None


def _week_start(unit: exp.Expression | None) -> str | None:
    """The day a BigQuery WEEK unit starts on: SUNDAY for plain WEEK, the
    named day for WEEK(<day>), None for anything else."""
    if isinstance(unit, exp.WeekStart):
        return unit.this.name.upper()
    if unit is not None and unit.name.upper() == "WEEK":
        return "SUNDAY"
    return None


def _fix_date_functions(
    tree: exp.Expression,
    source: Dialect,
    source_name: str,
    target_dialect: str,
    gaps: set[str],
    annotate: Annotate,
) -> None:
    if not isinstance(source, (BigQuery, Snowflake)):
        return
    nodes = [
        n
        for n in tree.find_all(*_DATE_FUNCS)
        if _unit_name(n.args.get("unit")) in _DATE_UNITS
    ]
    types = _types(tree, [n.this for n in nodes], target_dialect, annotate)
    for node, t in zip(nodes, types):
        if t is not None and t.is_type(exp.DType.DATE):
            node.replace(exp.Cast(this=node.copy(), to=exp.DataType.build("DATE")))
        elif t is None:
            gaps.add(
                f"{node.sql_name()} on an operand of unknown type: on a DATE, "
                f"{source_name} returns a DATE and duckdb a "
                "TIMESTAMP"
            )


def _fix_bigquery_weeks(tree: exp.Expression, gaps: set[str]) -> None:
    """BigQuery WEEK starts on Sunday and WEEK(<day>) on that day; DuckDB's
    week starts on Monday."""
    for extract in list(tree.find_all(exp.Extract)):
        unit = extract.this
        if isinstance(unit, exp.Var) and unit.name.upper() == "ISOWEEK":
            # DuckDB's WEEK is the ISO week, and it has no ISOWEEK specifier.
            extract.set("this", exp.var("WEEK"))
            continue
        start = (
            _week_start(unit) if isinstance(unit, (exp.Var, exp.WeekStart)) else None
        )
        if start is None:
            continue
        fmt = {"SUNDAY": "%U", "MONDAY": "%W"}.get(start)
        if fmt is None:
            gaps.add(
                f"EXTRACT(WEEK({start}) ...): duckdb has no week starting on {start}"
            )
            continue
        extract.replace(
            exp.Cast(
                this=exp.Anonymous(
                    this="STRFTIME",
                    expressions=[extract.expression.copy(), exp.Literal.string(fmt)],
                ),
                to=exp.DataType.build("BIGINT"),
            )
        )
    for trunc in list(tree.find_all(exp.DateTrunc, exp.TimestampTrunc)):
        start = _week_start(trunc.args.get("unit"))
        if start is None or start not in _WEEKDAYS:
            continue
        # DuckDB truncates to Monday; shift so `start` lands on a Monday.
        shift = (_WEEKDAYS.index("MONDAY") - _WEEKDAYS.index(start)) % 7
        if shift == 0:
            trunc.set("unit", exp.var("WEEK"))
            continue
        interval = exp.Interval(
            this=exp.Literal.string(str(shift)), unit=exp.var("DAY")
        )
        moved = exp.Sub(
            this=exp.TimestampTrunc(
                this=exp.Add(this=trunc.this.copy(), expression=interval.copy()),
                unit=exp.var("WEEK"),
            ),
            expression=interval,
        )
        trunc.replace(exp.paren(moved, copy=False))


# --- Spark unix timestamp conversion -----------------------------------------

_TIMESTAMP_TYPES = (
    exp.DType.DATE,
    exp.DType.TIMESTAMP,
    exp.DType.TIMESTAMPNTZ,
    exp.DType.TIMESTAMPTZ,
    exp.DType.TIMESTAMPLTZ,
    exp.DType.TIMESTAMP_S,
    exp.DType.TIMESTAMP_MS,
    exp.DType.TIMESTAMP_NS,
)


def _fix_spark_unix_time(tree: exp.Expression, annotate: Annotate) -> None:
    unix_nodes = list(tree.find_all(exp.StrToUnix))
    casts = [
        node
        for node in tree.find_all(exp.Cast)
        if isinstance(node.args.get("to"), exp.DataType)
        and node.args["to"].is_type(exp.DType.BIGINT)
    ]
    nodes = unix_nodes + casts
    types = _types(tree, [node.this for node in nodes], "duckdb", annotate)
    for node, input_type in zip(nodes, types):
        is_temporal = input_type is not None and input_type.is_type(*_TIMESTAMP_TYPES)
        if isinstance(node, exp.Cast) and not is_temporal:
            continue
        if isinstance(node, exp.StrToUnix) and not is_temporal:
            # SQLGlot handles parsing strings; convert its floating result to
            # the whole seconds returned by Spark.
            seconds = node.copy()
        else:
            seconds = exp.TimeToUnix(this=node.this.copy())
        rounding = exp.Floor if isinstance(node, exp.Cast) else exp.Trunc
        node.replace(
            exp.Cast(this=rounding(this=seconds), to=exp.DataType.build("BIGINT"))
        )


# --- Reported only -------------------------------------------------------------

_DIRECTIVE = re.compile(r"%%|%[-#]?[A-Za-z]")
_LETTERS = re.compile(r"[A-Za-z]+")


def _strftime_native(source: Dialect) -> bool:
    """True when the source's date formats are strftime-style already, so
    letters left in a converted format are literal text in both engines."""
    return all(key.startswith("%") for key in source.TIME_MAPPING)


def _format_gaps(tree: exp.Expression, source: Dialect, gaps: set[str]) -> None:
    if _strftime_native(source):
        return
    for node in tree.find_all(exp.TimeToStr, exp.StrToTime, exp.StrToDate):
        fmt = node.args.get("format")
        if not (isinstance(fmt, exp.Literal) and fmt.is_string):
            continue
        left = _LETTERS.findall(_DIRECTIVE.sub("", fmt.this))
        if left:
            gaps.add(
                f"date format {fmt.this!r}: {', '.join(dict.fromkeys(left))} "
                "not translated; duckdb prints it as written"
            )


def _round_gaps(
    tree: exp.Expression, target_dialect: str, gaps: set[str], annotate: Annotate
) -> None:
    rounds = [r for r in tree.find_all(exp.Round) if r.args.get("decimals") is None]
    types = _types(tree, [r.this for r in rounds], target_dialect, annotate)
    for node, t in zip(rounds, types):
        if t is not None and (
            t.is_type(*exp.DataType.INTEGER_TYPES) or t.is_type(exp.DType.DECIMAL)
        ):
            continue
        gaps.add(
            f"ROUND({node.this.sql('postgres')}): postgres rounds a double "
            "precision half to even and a numeric half away from zero, as "
            "duckdb's ROUND does; the operand is not provably numeric. Cast it "
            "to the type you mean"
        )


def _hash_gaps(
    tree: exp.Expression, source_name: str, target_name: str, gaps: set[str]
) -> None:
    for fn in tree.find_all(exp.Anonymous):
        if fn.name.upper() == "HASH":
            gaps.add(
                f"HASH: {target_name}'s hash function is not {source_name}'s, so the "
                "values differ"
            )
            return


def _flatten_gaps(tree: exp.Expression, gaps: set[str]) -> None:
    if any(True for _ in tree.find_all(exp.Explode)):
        gaps.add("FLATTEN is not translated to duckdb: the SQL it becomes does not run")


def _at_time_zone_gaps(tree: exp.Expression, gaps: set[str]) -> None:
    if any(True for _ in tree.find_all(exp.AtTimeZone)):
        gaps.add("AT TIME ZONE has no sqlite equivalent: the SQL does not run")


# --- Entry point -----------------------------------------------------------------


def fix_known_differences(
    tree: exp.Expression,
    source_dialect: str,
    target_dialect: str,
    annotate: Annotate,
) -> tuple[exp.Expression, frozenset[str]]:
    """Fix or report the known differences above, for a translation from
    `source_dialect` to `target_dialect`. Mutates `tree` in place."""
    source = Dialect.get_or_raise(source_dialect)
    target = Dialect.get_or_raise(target_dialect)
    if source == target:
        return tree, frozenset()
    gaps: set[str] = set()
    source_name = source_dialect.split(",")[0].strip()
    if isinstance(target, DuckDB):
        if isinstance(source, Spark):
            _fix_spark_unix_time(tree, annotate)
        _hash_gaps(tree, source_name, "duckdb", gaps)
        _format_gaps(tree, source, gaps)
        if isinstance(source, Postgres) and not isinstance(source, Redshift):
            _round_gaps(tree, target_dialect, gaps, annotate)
        if isinstance(source, Snowflake):
            _flatten_gaps(tree, gaps)
        # Before the week rewrite, which replaces a DATE_TRUNC: the cast to
        # DATE then wraps the rewritten expression.
        _fix_date_functions(tree, source, source_name, target_dialect, gaps, annotate)
        if isinstance(source, BigQuery):
            _fix_bigquery_weeks(tree, gaps)
        _fix_decimals(tree, source, gaps, source_name)
        if isinstance(source, Postgres):  # Redshift is a Postgres
            _decimal_division_gaps(tree, source_name, target_dialect, gaps, annotate)
        if isinstance(source, _DIVISION_RAISES):
            _guard_division_by_zero(tree, source_name, gaps)
    elif isinstance(target, SQLite):
        _at_time_zone_gaps(tree, gaps)
    return tree, frozenset(gaps)
