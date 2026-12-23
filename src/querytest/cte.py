from __future__ import annotations

import datetime as dt
import json
import math
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any, NamedTuple

from sqlglot import exp

from ._body import MOCK_BODY, TEXT_BODY_MIN_ROWS, encode_body
from ._suggest import near_names
from .errors import (
    AmbiguousTypeError,
    MissingSchemaError,
    MockShapeError,
    MockTooLargeError,
    UnsupportedColumnError,
)
from .matching import mock_column_identifier
from .types import QueryTestType

ColumnType = QueryTestType | exp.DataType


# `.meta` key marking a CTE that `build_cte` built, so type inference can find
# mock bodies without re-deriving them (see `_translate._typing_copy`).
MOCK_CTE = "qt_mock_cte"


# SQLite's default limit on the terms of a compound SELECT
# (SQLITE_MAX_COMPOUND_SELECT, sqlite.org/limits.html). A mock is one term
# per row.
SQLITE_MAX_ROWS = 500


class Column(NamedTuple):
    """One column of a resolved Mock shape: its name and its type, where the
    type is ``None`` when the column is to be inferred as a bare literal."""

    name: str
    type: ColumnType | None


# How each target spells NaN, +infinity and -infinity as the string operand of
# a CAST to a float type. 'NaN' / 'Infinity' / '-Infinity' are accepted by
# Postgres, Redshift, DuckDB and BigQuery (case-insensitively); Snowflake
# documents only 'NaN' / 'inf' / '-inf'.
_DEFAULT_NON_FINITE = ("NaN", "Infinity", "-Infinity")
_NON_FINITE_SPELLINGS = {"snowflake": ("NaN", "inf", "-inf")}


def _column_identifier(name: str, dialect: str | None) -> exp.Identifier:
    """The alias for mock column `name`, quoted only when it has to be.

    A mock's column names are data, not SQL, so a name that can't be a bare
    identifier (a space, a leading digit, punctuation) is quoted, and sqlglot's
    generator quotes the keywords each dialect reserves. SQLite rejects any
    keyword as a bare alias (``1 AS select``) yet sqlglot's SQLite generator
    leaves them bare, so keywords are quoted for a SQLite target here.

    Case is deliberately left alone: a name that can be bare stays bare, so a
    case-folding engine folds it exactly as it would fold an unquoted name
    in the query. On Postgres a mock column `OrderId` is therefore `orderid`,
    matching an unquoted ``OrderId`` in the query but not a quoted
    ``"OrderId"``.

    A name written with literal double quotes, ``'"OrderId"'``, is a quoted
    identifier, case-sensitive where the engine is (#12), the way a quoted
    mock key names a quoted table. A doubled quote inside stands for one.
    """
    ident = mock_column_identifier(name)
    if ident.args.get("quoted"):
        return ident
    if dialect == "sqlite" and name.upper() in _SQLITE_KEYWORDS:
        ident.set("quoted", True)
    return ident


# SQLite's keywords (sqlite.org/lang_keywords.html). SQLite rejects many of them
# as a bare alias; quoting the rest is harmless, since SQLite matches quoted
# identifiers case-insensitively.
_SQLITE_KEYWORDS = frozenset(
    """
    ABORT ACTION ADD AFTER ALL ALTER ALWAYS ANALYZE AND AS ASC ATTACH
    AUTOINCREMENT BEFORE BEGIN BETWEEN BY CASCADE CASE CAST CHECK COLLATE COLUMN
    COMMIT CONFLICT CONSTRAINT CREATE CROSS CURRENT CURRENT_DATE CURRENT_TIME
    CURRENT_TIMESTAMP DATABASE DEFAULT DEFERRABLE DEFERRED DELETE DESC DETACH
    DISTINCT DO DROP EACH ELSE END ESCAPE EXCEPT EXCLUDE EXCLUSIVE EXISTS
    EXPLAIN FAIL FILTER FIRST FOLLOWING FOR FOREIGN FROM FULL GENERATED GLOB
    GROUP GROUPS HAVING IF IGNORE IMMEDIATE IN INDEX INDEXED INITIALLY INNER
    INSERT INSTEAD INTERSECT INTO IS ISNULL JOIN KEY LAST LEFT LIKE LIMIT MATCH
    MATERIALIZED NATURAL NO NOT NOTHING NOTNULL NULL NULLS OF OFFSET ON OR ORDER
    OTHERS OUTER OVER PARTITION PLAN PRAGMA PRECEDING PRIMARY QUERY RAISE RANGE
    RECURSIVE REFERENCES REGEXP REINDEX RELEASE RENAME REPLACE RESTRICT
    RETURNING RIGHT ROLLBACK ROW ROWS SAVEPOINT SELECT SET TABLE TEMP TEMPORARY
    THEN TIES TO TRANSACTION TRIGGER UNBOUNDED UNION UNIQUE UPDATE USING VACUUM
    VALUES VIEW VIRTUAL WHEN WHERE WINDOW WITH WITHOUT
    """.split()
)


def _render_non_finite(value: float, dialect: str | None, where: str) -> exp.Expression:
    """The CAST operand for a NaN or infinite float in the `dialect` target.

    SQLite casts every special-value string to 0.0, so infinity is written as a
    numeric literal that overflows to it; SQLite has no NaN at all.
    """
    if dialect == "sqlite":
        if math.isnan(value):
            raise AmbiguousTypeError(
                f"{where}SQLite has no NaN value (it stores NaN as NULL), so "
                "this mock cannot be rendered for a SQLite target. Use None if "
                "you mean NULL."
            )
        return exp.Literal.number("9e999" if value > 0 else "-9e999")
    nan, inf, neg_inf = _NON_FINITE_SPELLINGS.get(dialect or "", _DEFAULT_NON_FINITE)
    if math.isnan(value):
        return exp.Literal.string(nan)
    return exp.Literal.string(inf if value > 0 else neg_inf)


# Values whose text is not their value: bytes print as b'...', and a set's
# order is arbitrary.
_NO_TEXT_FORM = (bytes, bytearray, memoryview, set, frozenset)


def _has_no_text_form(value: Any) -> bool:
    """Whether `value` has no text that means its value: bytes-like and set
    values, and objects whose type defines neither ``__str__`` nor
    ``__repr__`` (``<object object at 0x...>``)."""
    if isinstance(value, _NO_TEXT_FORM):
        return True
    t = type(value)
    return t.__str__ is object.__str__ and t.__repr__ is object.__repr__


def _render(
    value: Any,
    *,
    strict: bool,
    where: str = "",
    dialect: str | None = None,
    escape_percent: bool = False,
    column: str | None = None,
) -> exp.Expression:
    """Render a single Python value as a SQL literal expression.

    `strict=True` (no target type is known) rejects anything that can't be
    rendered unambiguously. `strict=False` (a CAST will pin the type) accepts a
    wider set of inputs — dates, datetimes, Decimal — emitting them as string
    literals for the CAST to convert. `where` names the mock and column for
    error messages.

    NaN and infinite floats have no bare-literal form, so `strict=True` rejects
    them; under a CAST they render as the target `dialect`'s string spelling.

    `escape_percent` doubles each ``%`` in a string literal, for a driver that
    reads ``%`` as the start of a placeholder (DB-API paramstyle ``format`` or
    ``pyformat``) and turns ``%%`` back into ``%``.
    """
    if value is None:
        return exp.Null()
    if isinstance(value, bool):
        return exp.Boolean(this=value)
    if isinstance(value, float) and not math.isfinite(value):
        if not strict:
            return _render_non_finite(value, dialect, where)
    elif isinstance(value, (int, float)):
        return exp.Literal.number(value)
    if isinstance(value, str):
        return _string(value, escape_percent)
    if _has_no_text_form(value):
        name = type(value).__name__
        raise UnsupportedColumnError(
            f"{where}value {value!r} of type {name} cannot be written as SQL: "
            "querytest writes a value as a literal, or as its text under a "
            f"CAST to the column's type, and a {name} has no text that means "
            "its value. Convert it first (to a str, an int or a list, say) and "
            "give the column a type with mock_table(rows, types=...) if the "
            "type matters.",
            column=column,
            column_class=name,
        )
    if strict:
        raise AmbiguousTypeError(
            f"{where}cannot render value {value!r} of type "
            f"{type(value).__name__} as a SQL literal without a type for its "
            "column. Give the column a type with mock_table(rows, types=...)."
        )
    # Under a CAST to an ARRAY or STRUCT type, a list or dict is written as an
    # array or struct literal, element by element, so that None inside it is
    # NULL (#34). Its string form would carry None as the text 'None'.
    if isinstance(value, (list, tuple)):
        return exp.Array(
            expressions=[
                _render(
                    v,
                    strict=False,
                    where=where,
                    dialect=dialect,
                    escape_percent=escape_percent,
                    column=column,
                )
                for v in value
            ]
        )
    if isinstance(value, dict):
        return exp.Struct(
            expressions=[
                exp.PropertyEQ(
                    this=exp.to_identifier(str(k)),
                    expression=_render(
                        v,
                        strict=False,
                        where=where,
                        dialect=dialect,
                        escape_percent=escape_percent,
                        column=column,
                    ),
                )
                for k, v in value.items()
            ]
        )
    return _string(str(value), escape_percent)


def _string(text: str, escape_percent: bool) -> exp.Literal:
    return exp.Literal.string(text.replace("%", "%%") if escape_percent else text)


def _encode_column(
    values: list[Any],
    sql_type: ColumnType | None,
    *,
    where: str = "",
    dialect: str | None = None,
    escape_percent: bool = False,
    column: str | None = None,
) -> list[exp.Expression]:
    """Render one column's values as SQL expressions, one per row.

    Without a target type, each value is a bare literal (and an unrenderable
    value raises :class:`AmbiguousTypeError`). With a target type, *every* value
    is wrapped in a CAST to it, so the emitted UNION column carries an
    unambiguous type on every engine. An empty-table cell is just
    ``_encode_column([None], sql_type)[0]``. `where` prefixes error messages
    with the mock and column the values belong to. `dialect` is the target the
    SQL will be rendered in, which only matters for values whose spelling
    varies by engine (NaN and infinity).

    Casting only the first row (relying on the engine to propagate its type to
    later branches) was wrong for DuckDB: a ``CAST(... AS DECIMAL)`` UNION'd with
    a bare string literal widens to VARCHAR, silently mistyping the column.
    """
    if sql_type is None:
        return [
            _render(
                v,
                strict=True,
                where=where,
                escape_percent=escape_percent,
                column=column,
            )
            for v in values
        ]

    to = _target_type(sql_type, dialect)
    return [
        exp.Cast(
            this=_render(
                _json_value(value, sql_type, dialect, where=where, column=column),
                strict=False,
                where=where,
                dialect=dialect,
                escape_percent=escape_percent,
                column=column,
            ),
            to=to.copy(),
        )
        for value in values
    ]


def _data_type(sql_type: ColumnType) -> exp.DataType:
    if isinstance(sql_type, exp.DataType):
        return sql_type
    return exp.DataType(this=sql_type.value)


def _target_type(sql_type: ColumnType, dialect: str | None) -> exp.DataType:
    data_type = _data_type(sql_type)
    if dialect == "duckdb" and data_type.this == exp.DataType.Type.OBJECT:
        return exp.DataType(this=exp.DataType.Type.JSON)
    return data_type


def _json_value(
    value: Any,
    sql_type: ColumnType,
    dialect: str | None,
    *,
    where: str,
    column: str | None,
) -> Any:
    if (
        dialect == "duckdb"
        and _data_type(sql_type).this
        in {exp.DataType.Type.VARIANT, exp.DataType.Type.OBJECT, exp.DataType.Type.JSON}
        and isinstance(value, (dict, list))
    ):
        try:
            return json.dumps(value, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise UnsupportedColumnError(
                f"{where}cannot encode value as JSON: {exc}",
                column=column,
                column_class=type(value).__name__,
            ) from exc
    return value


def _encode_text_body(
    columns: list[Column],
    rows: Sequence[Mapping[str, Any]],
    label: str,
    dialect: str | None,
    escape_percent: bool = False,
) -> Any:
    """Encode `rows` for text rendering (see `_body`): the same cells
    :func:`_encode_column` builds, but one per distinct value."""

    def renderer(col: Column):
        where = f"mock table {label!r} column {col.name!r}: "
        if col.type is None:
            return (
                lambda value: _render(
                    value,
                    strict=True,
                    where=where,
                    escape_percent=escape_percent,
                    column=col.name,
                )
            ), None
        sql_type = col.type
        return (
            lambda value: _render(
                _json_value(value, sql_type, dialect, where=where, column=col.name),
                strict=False,
                where=where,
                dialect=dialect,
                escape_percent=escape_percent,
                column=col.name,
            )
        ), _target_type(sql_type, dialect)

    return encode_body(
        [_column_identifier(col.name, dialect) for col in columns],
        [([row[col.name] for row in rows], *renderer(col)) for col in columns],
    )


def resolve_mock(
    name: str,
    rows: Sequence[Mapping[str, Any]],
    schema: Mapping[str, ColumnType] | None = None,
    ignored: Sequence[str] = (),
) -> list[Column]:
    """Resolve a Mock's *shape*: its ordered columns and their types.

    Columns come from ``rows[0]`` when there are rows, otherwise from ``schema``.
    A column's type is its ``schema`` entry, or ``None`` when it is to be
    inferred as a bare literal. `schema` is keyed by the mock's own column
    names: the mock's `types` already matched to its rows (see
    `mocks.match_types`), and `ignored` the `types` columns that matched
    none of them. `name` is used only for diagnostics.

    Owns the two shape errors: :class:`MockShapeError` when rows and types
    disagree (a row's keys don't match the column set, or `types` matched
    none of the columns), and :class:`MissingSchemaError` when a type can't
    be inferred (zero rows without types, or an all-NULL column with no
    type). Whether a *value* can actually render is a separate question,
    raised as :class:`AmbiguousTypeError` at emission time — not here.
    """
    schema = schema or {}

    if not rows and not schema:
        raise MissingSchemaError(
            f"mock table {name!r} has zero rows, so querytest cannot tell its "
            "columns or their types. Give them with mock_table, for example "
            f"`{{{name!r}: mock_table([], types={{'<column>': '<TYPE>'}})}}`."
        )

    if rows:
        columns = list(rows[0].keys())
        if ignored and not schema:
            # A registry entry always overlaps the rows it describes, so
            # nothing in common means the wrong table's types, or names
            # written another way.
            raise MockShapeError(
                f"`types` of mock `{name}` names none of its columns: "
                + ", ".join(f"`{c}`" for c in ignored)
                + ". Its columns are "
                + ", ".join(f"`{c}`" for c in columns)
                + ". Check that these are this table's types, and that each "
                "name is one the source dialect resolves to the column, case "
                "included.",
                table=name,
                columns=tuple(ignored),
            )
    else:
        columns = list(schema.keys())

    for i, row in enumerate(rows):
        if set(row.keys()) != set(columns):
            raise MockShapeError(
                f"mock table {name!r} row {i} has keys {sorted(row.keys())}, "
                f"expected {sorted(columns)}."
            )

    for col in columns:
        if col in schema:
            continue
        if rows and all(row[col] is None for row in rows):
            # A near-miss in `types` is said here, where it explains an
            # error, and nowhere else: a table may have both `start_at` and
            # `started_at`.
            near = near_names(col, ignored)
            hint = (
                " `types` has "
                + " and ".join(f"`{n}`" for n in near)
                + (
                    ", which matches no column of the rows; is it this "
                    "column, misspelled?"
                    if len(near) == 1
                    else ", which match no column of the rows; is one of "
                    "them this column, misspelled?"
                )
                if near
                else ""
            )
            raise MissingSchemaError(
                f"mock table {name!r} column {col!r} is all NULL, so querytest "
                "cannot tell its type. Give it one in the mock's `types` "
                "(added to any it already has), for example "
                f"`{{{name!r}: mock_table(rows, types={{{col!r}: '<TYPE>'}})}}`." + hint
            )

    return [
        Column(
            col,
            schema[col] if col in schema else infer_type([row[col] for row in rows]),
        )
        for col in columns
    ]


# DuckDB's (and Snowflake's, BigQuery NUMERIC's) largest DECIMAL precision.
_MAX_DECIMAL_PRECISION = 38


def _value_class(value: Any) -> str:
    # bool before int and datetime before date: each is a subclass of the
    # other.
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, dt.datetime):
        return "naive" if value.utcoffset() is None else "aware"
    if isinstance(value, dt.date):
        return "date"
    if isinstance(value, Decimal):
        return "decimal"
    return "other"


def _decimal_type(values: list[Any]) -> exp.DataType | None:
    """DECIMAL(p, s) holding every value exactly, or None if none can."""
    whole, scale = 1, 0
    for value in values:
        if isinstance(value, int):
            whole = max(whole, len(str(abs(value))))
            continue
        if not value.is_finite():
            return None
        _, digits, exponent = value.as_tuple()
        assert isinstance(exponent, int)
        scale = max(scale, -exponent)
        whole = max(whole, len(digits) + exponent)
    if whole + scale > _MAX_DECIMAL_PRECISION:
        return None
    return exp.DataType.build(f"DECIMAL({whole + scale}, {scale})")


def infer_type(values: list[Any]) -> exp.DataType | None:
    """The type a column with no given type takes from its values (#41), or
    None when its values are bare literals that type themselves.

    A value that a bare literal would mistype, or that has no literal at all,
    gets a CAST instead: a float is a DOUBLE (a bare ``0.1`` is a DECIMAL in
    DuckDB and a NUMERIC in Postgres), a ``date`` a DATE, a naive ``datetime``
    a TIMESTAMP, an aware one a TIMESTAMPTZ, and a ``Decimal`` the narrowest
    DECIMAL that holds every value. Integers mixed in are fine; any other mix
    stays untyped, and an unrenderable value then needs a type in `types`.
    """
    present = [v for v in values if v is not None]
    classes = {_value_class(v) for v in present}
    if classes in ({"float"}, {"float", "int"}):
        return exp.DataType.build("DOUBLE")
    if classes in ({"decimal"}, {"decimal", "int"}):
        return _decimal_type(present)
    if len(classes) == 1:
        kind = next(iter(classes))
        name = {"date": "DATE", "naive": "TIMESTAMP", "aware": "TIMESTAMPTZ"}.get(kind)
        if name is not None:
            return exp.DataType.build(name)
    return None


def _renders_bare(value: Any) -> bool:
    if value is None or isinstance(value, (bool, int, str)):
        return True
    return isinstance(value, float) and math.isfinite(value)


def needs_schema(
    label: str,
    rows: Sequence[Mapping[str, Any]],
    schema: Mapping[str, ColumnType] | None,
    ignored: Sequence[str] = (),
) -> list[tuple[str, Any]]:
    """The columns of a mock that no type can be inferred for, each with its
    first value that has no literal but would render under a CAST to a
    given type: ``(column, value)``. Raises the mock's shape errors, as
    rendering it would; `schema` and `ignored` are as for `resolve_mock`."""
    found = []
    for col in resolve_mock(label, rows, schema, ignored):
        if col.type is not None:
            continue
        for row in rows:
            value = row[col.name]
            # A value with no text form is unsupported, typed or not: it is
            # left for rendering to raise UnsupportedColumnError.
            if not _renders_bare(value) and not _has_no_text_form(value):
                found.append((col.name, value))
                break
    return found


def raise_needs_schema(missing: list[tuple[str, str, Any]]) -> None:
    """Raise one AmbiguousTypeError for every ``(mock, column, value)`` that
    needs a type, with the `mock_table` calls to start from."""
    if not missing:
        return
    lines = [
        f"  mock table {label!r} column {col!r}: {value!r} ({type(value).__name__})"
        for label, col, value in missing
    ]
    types: dict[str, dict[str, str]] = {}
    for label, col, _ in missing:
        types.setdefault(label, {})[col] = "<TYPE>"
    snippet = ", ".join(
        f"{label!r}: mock_table(rows, types={cols!r})" for label, cols in types.items()
    )
    n = len(missing)
    raise AmbiguousTypeError(
        f"{n} mock column{'s' if n > 1 else ''} cannot be rendered without a "
        "type, because querytest cannot tell the SQL type of "
        f"{'their' if n > 1 else 'its'} values:\n"
        + "\n".join(lines)
        + "\nGive each a type in its mock's `types` (added to any it already "
        f"has), for example:\n  mocks={{{snippet}}}"
    )


def build_cte(
    name: str,
    rows: Sequence[Mapping[str, Any]],
    schema: Mapping[str, ColumnType] | None = None,
    ignored: Sequence[str] = (),
    *,
    label: str | None = None,
    dialect: str | None = None,
    text_body: bool = False,
    escape_percent: bool = False,
) -> exp.CTE:
    """Build the mock CTE named `name` from `rows` (and the column types in
    `schema`, with `ignored` as for :func:`resolve_mock`).

    `name` is the CTE's alias in the emitted SQL. `label` is how errors refer
    to the mock — the mock key as the user wrote it — and defaults to `name`.
    The two differ when splicing: the alias is the mangled mock CTE name, which
    the user never wrote. `dialect` is the target the CTE will be rendered
    in; it picks the spelling of NaN and infinity in a typed column.

    Resolves the mock's shape via :func:`resolve_mock`, then emits it: one
    ``SELECT`` per row UNION'd together, or — for an empty mock — a single
    ``SELECT ... WHERE FALSE`` carrying the resolved columns and types but no
    rows. May raise :class:`AmbiguousTypeError` from the encoder if a value
    can't be rendered under its resolved type, or :class:`MockTooLargeError`
    if the mock has more rows than a SQLite target can take.

    With `text_body`, a mock of :data:`TEXT_BODY_MIN_ROWS` rows or more is not
    built out in full. The CTE holds only the rows type inference needs, and
    carries the encoded mock in ``.meta`` for `_body.render_text_bodies` to
    write as text. The caller must then generate the tree through that
    function. `escape_percent` doubles ``%`` in string literals (see
    :func:`_render`).
    """
    label = name if label is None else label
    columns = resolve_mock(label, rows, schema, ignored)

    if dialect == "sqlite" and len(rows) > SQLITE_MAX_ROWS:
        raise MockTooLargeError(
            f"mock table {label!r} has {len(rows):,} rows, and SQLite takes at "
            f"most {SQLITE_MAX_ROWS} in one mock: a mock is written as one "
            "UNION ALL term per row, and SQLite allows 500 terms in a compound "
            "SELECT. Use fewer rows, or load the data into a table and leave "
            "that table unmocked."
        )

    if text_body and columns and len(rows) >= TEXT_BODY_MIN_ROWS:
        mock_body = _encode_text_body(columns, rows, label, dialect, escape_percent)
        cte = exp.CTE(
            this=mock_body.union(mock_body.type_rows),
            alias=exp.TableAlias(this=exp.to_identifier(name, quoted=False)),
        )
        cte.meta[MOCK_CTE] = True
        cte.meta[MOCK_BODY] = mock_body
        return cte

    encoded = {
        col.name: _encode_column(
            [row[col.name] for row in rows],
            col.type,
            where=f"mock table {label!r} column {col.name!r}: ",
            column=col.name,
            dialect=dialect,
            escape_percent=escape_percent,
        )
        for col in columns
    }

    # Built with the node constructors rather than `exp.alias_`, which copies
    # the cell and its alias: every node here is freshly built and owned.
    idents = [_column_identifier(col.name, dialect) for col in columns]
    cols = [encoded[col.name] for col in columns]
    selects: list[exp.Select] = []
    for i in range(len(rows)):
        projections = [
            exp.Alias(this=cells[i], alias=ident.copy())
            for cells, ident in zip(cols, idents)
        ]
        selects.append(exp.Select(expressions=projections))

    if not selects:
        # Empty rows: emit a SELECT WHERE FALSE so the CTE has the right
        # columns/types but no rows. resolve_mock guarantees every column has a
        # type here (no rows ⇒ columns came from types); reuse the encoder for
        # a single synthetic NULL row to pin each column's type.
        projections = [
            exp.alias_(
                _encode_column([None], col.type, dialect=dialect)[0],
                _column_identifier(col.name, dialect),
            )
            for col in columns
        ]
        body: exp.Expression = exp.Select(expressions=projections).where(exp.false())
    else:
        # `copy=False`: the selects are freshly built and owned here. sqlglot's
        # builders copy by default, and copying the accumulated union on every
        # row made rendering quadratic in the row count (#5).
        body = selects[0]
        for s in selects[1:]:
            body = exp.union(body, s, distinct=False, copy=False)

    cte = exp.CTE(
        this=body,
        alias=exp.TableAlias(this=exp.to_identifier(name, quoted=False)),
    )
    cte.meta[MOCK_CTE] = True
    return cte
