"""Build `schemas` from DDL, so a mock's columns get production's types
without writing each one by hand (#38)."""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Iterator, Mapping, Sequence

import sqlglot
from sqlglot import exp

from ._suggest import near_names
from ._validate import check_dialect, check_mocks, strip_ansi
from .errors import InvalidArgumentError, ParseError
from .matching import normalize_key, normalize_table

# Postgres's serial types are column shorthands, not types a value can be
# cast to: CAST(1 AS BIGSERIAL) is an error.
_SERIALS = {
    exp.DataType.Type.SMALLSERIAL: "SMALLINT",
    exp.DataType.Type.SERIAL: "INT",
    exp.DataType.Type.BIGSERIAL: "BIGINT",
}


class _DropAll(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return False


@contextlib.contextmanager
def _quiet_sqlglot() -> Iterator[None]:
    """sqlglot logs a warning for each statement it parses only as an opaque
    command (`CREATE TYPE`, `COPY`, ...). Those are skipped here anyway."""
    logger = logging.getLogger("sqlglot")
    drop = _DropAll()
    logger.addFilter(drop)
    try:
        yield
    finally:
        logger.removeFilter(drop)


def _tables(ddl: str, dialect: str) -> dict[str, tuple[str, dict[str, str]]]:
    """Each CREATE TABLE in `ddl` with column definitions: normalized name ->
    (the table name as the DDL writes it, {column: type})."""
    try:
        with _quiet_sqlglot():
            statements = sqlglot.parse(ddl, read=dialect)
    except (sqlglot.errors.ParseError, sqlglot.errors.TokenError) as e:
        raise ParseError(
            f"`ddl` could not be parsed as {dialect} SQL: {strip_ansi(str(e))}",
            errors=getattr(e, "errors", None),
        ) from e
    out: dict[str, tuple[str, dict[str, str]]] = {}
    for statement in statements:
        if not (
            isinstance(statement, exp.Create)
            and statement.args.get("kind") == "TABLE"
            and isinstance(statement.this, exp.Schema)
            and isinstance(statement.this.this, exp.Table)
        ):
            continue  # another statement, or CREATE TABLE ... AS SELECT
        table = statement.this.this
        name = normalize_table(table, dialect)
        if name in out:
            raise InvalidArgumentError(
                f"`ddl` defines table {name!r} more than once.", argument="ddl"
            )
        columns: dict[str, str] = {}
        for column in statement.this.expressions:
            if not isinstance(column, exp.ColumnDef):
                continue  # a table constraint
            kind = column.args.get("kind")
            if not isinstance(kind, exp.DataType):
                continue  # no type (SQLite allows it): leave it to inference
            if kind.this == exp.DataType.Type.USERDEFINED:
                continue  # an enum or domain no other engine knows
            columns[column.name] = _SERIALS.get(kind.this) or kind.sql(dialect=dialect)
        out[name] = (table.sql(dialect=dialect), columns)
    return out


def _find(
    key: str, defined: dict[str, tuple[str, dict[str, str]]], dialect: str
) -> str:
    """The normalized name of the defined table mock `key` names: the same
    name, or the one table whose trailing parts it is (`orders` for
    `billing.orders`)."""
    name = normalize_key(key, dialect, argument="mocks")
    if name in defined:
        return name
    parts = name.split(".")
    matches = [d for d in defined if d.split(".")[-len(parts) :] == parts]
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise InvalidArgumentError(
            f"mock {key!r} could be any of "
            + ", ".join(f"`{m}`" for m in sorted(matches))
            + " in `ddl`; qualify its key.",
            argument="mocks",
        )
    near = near_names(name, defined) or near_names(
        parts[-1], [d.split(".")[-1] for d in defined]
    )
    raise InvalidArgumentError(
        f"mock {key!r} names no table `ddl` defines; it defines "
        + (", ".join(f"`{d}`" for d in sorted(defined)) or "none")
        + "."
        + (" Did you mean " + " or ".join(f"`{n}`" for n in near) + "?" if near else "")
        + " Pass only the mocks of tables `ddl` defines.",
        argument="mocks",
    )


def _fit(
    columns: dict[str, str], rows: Sequence[Mapping[str, object]]
) -> dict[str, str]:
    """The types of the mock's own columns: a schema may not name a column
    the rows lack. Each mock column takes the DDL column of the same name, or
    else the one whose name differs only in case. A mock with no rows takes
    every column."""
    if not rows:
        return dict(columns)
    by_lower: dict[str, list[str]] = {}
    for name in columns:
        by_lower.setdefault(name.lower(), []).append(name)
    out: dict[str, str] = {}
    for name in rows[0]:
        if name in columns:
            out[name] = columns[name]
        elif len(by_lower.get(name.lower(), [])) == 1:
            out[name] = columns[by_lower[name.lower()][0]]
    return out


def schemas_from_ddl(
    ddl: str,
    dialect: str,
    *,
    mocks: Mapping[str, Sequence[Mapping[str, object]]] | None = None,
) -> dict[str, dict[str, str]]:
    """Read `schemas` from the CREATE TABLE statements in `ddl`.

    Each table's columns map to their types as written in `dialect`, ready
    for the `schemas` argument of `run_mocked`, `render_mocked` and
    `analyze` (with `dialect` as `source_dialect`). `ddl` may hold other
    statements too, such as the output of ``pg_dump --schema-only``; only
    CREATE TABLE statements with column definitions are read.

    Pass your `mocks` to get exactly the `schemas` they need: one entry per
    mock, under its key, with the types of the columns that mock has (a
    schema may not name a column the rows lack, and strict mode refuses a
    schema without a mock). A mock key names a table in `ddl` by the same
    name, or by its trailing parts when only one table matches (``"orders"``
    for ``billing.orders``); a mock column, the DDL column of the same name,
    or else of a name that differs only in case. A mock column `ddl` doesn't
    define is left out. Without `mocks`, every table is returned, keyed as
    the DDL writes it, with all its columns.

    A column with no type, or of a user-defined type (an enum, a domain) that
    another engine would not know, is left out, so its type is inferred from
    the mock's values. Postgres's serial types become the integers they
    stand for. Raises `ParseError` if `ddl` can't be parsed, and
    `InvalidArgumentError` for a mock whose table `ddl` doesn't define (or
    could be more than one of), or a table defined twice.

    >>> schemas_from_ddl(
    ...     "CREATE TABLE billing.orders (id bigserial, amount numeric(12,2))",
    ...     "postgres",
    ...     mocks={"orders": [{"amount": 10}]},
    ... )
    {'orders': {'amount': 'DECIMAL(12, 2)'}}
    """
    if not isinstance(ddl, str):
        raise InvalidArgumentError(
            f"`ddl` must be a string of SQL, not a {type(ddl).__name__}.",
            argument="ddl",
        )
    check_dialect(dialect, "dialect")
    if mocks is not None:
        check_mocks(mocks)
    defined = _tables(ddl, dialect)
    if mocks is None:
        return {written: dict(columns) for written, columns in defined.values()}
    return {
        key: _fit(defined[_find(key, defined, dialect)][1], rows)
        for key, rows in mocks.items()
    }
