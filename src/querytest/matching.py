from __future__ import annotations

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.normalize_identifiers import normalize_identifiers

from .errors import MockKeyError


def normalize_table_parts(table: exp.Table, dialect: str) -> tuple[str, ...]:
    """The normalized catalog/db/table parts of `table`, outermost first,
    omitting the parts it doesn't name. See :func:`normalize_table`."""
    parts: list[str] = []
    for part in (table.args.get("catalog"), table.args.get("db"), table.this):
        if part is None:
            continue
        ident = exp.to_identifier(part.name, quoted=part.args.get("quoted"))
        normalize_identifiers(ident, dialect=dialect)
        parts.append(ident.name)
    return tuple(parts)


def normalize_table(table: exp.Table, dialect: str) -> str:
    """Return a canonical qualified-name string for matching against mocks.

    Uses sqlglot's identifier normalization (handles dialect-specific case
    folding, e.g. Postgres lowercasing unquoted identifiers).
    """
    return ".".join(normalize_table_parts(table, dialect))


def normalize_identifier(name: str, dialect: str, *, quoted: bool | None = None) -> str:
    """Fold a single (unqualified) identifier the same way `normalize_table`
    folds each name part — dialect-aware case folding, honoring quoting.

    Used to match a user-supplied `select_cte` string against a CTE's alias:
    both go through this, so selection folds like every other identifier.
    """
    ident = exp.to_identifier(name, quoted=quoted)
    normalize_identifiers(ident, dialect=dialect)
    return ident.name


# The only parts a table-name key may carry: no alias, sample, joins, etc.
_KEY_PARTS = {"this", "db", "catalog"}


def normalize_key(key: str, dialect: str, *, argument: str = "mocks") -> str:
    """Normalize a user-supplied mock key the same way we normalize table
    refs in the parsed AST, so mock dict keys match regardless of quoting or
    case variation in the SQL.

    The key must be exactly one table name, ``[catalog.][schema.]table``, with
    each part a plain or quoted identifier. Anything else — an alias, a second
    table, a clause, a fourth part, a function call — raises
    :class:`MockKeyError` quoting the key rather than being reinterpreted as
    SQL. `argument` names the parameter the key came from, for the message.
    """
    problem = f"{argument} key {key!r} is not a valid table name"
    if not isinstance(key, str):
        raise MockKeyError(
            f"{problem}: keys must be strings.", argument=argument, keys=(key,)
        )
    try:
        table = sqlglot.parse_one(key, into=exp.Table, read=dialect)
    except sqlglot.errors.SqlglotError:
        table = None
    parts = (
        [table.args.get(k) for k in ("catalog", "db", "this")]
        if isinstance(table, exp.Table)
        else []
    )
    if (
        not isinstance(table, exp.Table)
        or {k for k, v in table.args.items() if v} - _KEY_PARTS
        or not isinstance(table.this, exp.Identifier)
        or not all(p is None or isinstance(p, exp.Identifier) for p in parts)
        or not table.name
    ):
        raise MockKeyError(
            f"{problem}: expected [catalog.][schema.]table, quoting any part "
            "that isn't a plain identifier (e.g. '\"my table\"').",
            argument=argument,
            keys=(key,),
        )
    return normalize_table(table, dialect)
