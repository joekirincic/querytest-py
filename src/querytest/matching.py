from __future__ import annotations

import functools

import sqlglot
from sqlglot import exp
from sqlglot.dialects.dialect import Dialect
from sqlglot.dialects.mysql import MySQL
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


def mock_column_identifier(name: str) -> exp.Identifier:
    """The identifier a mock column name stands for.

    A name written with literal double quotes, ``'"OrderId"'``, is a quoted
    identifier, case-sensitive where the engine is (#12), the way a quoted
    mock key names a quoted table; a doubled quote inside stands for one.
    Any other name is bare when it can be, and quoted when it can't (a
    space, a leading digit, punctuation).
    """
    if len(name) > 2 and name[0] == name[-1] == '"':
        return exp.to_identifier(name[1:-1].replace('""', '"'), quoted=True)
    return exp.to_identifier(name)


def normalize_column(name: str, dialect: str) -> str:
    """The name the mock column `name` resolves to in `dialect`: folded as the
    dialect folds a column name, honoring quoting where the dialect does.

    Two names that give the same name are ones the query would resolve to the
    same column: on Postgres `Amount` and `amount`, on Snowflake `AMOUNT` and
    `amount`. A quoted `'"Amount"'` is another column on either, but the same
    one on DuckDB, which folds quoted names too. It is the second of the three
    ways a `types` name matches a row's column (`mocks.link_types`).

    This is `normalize_key`'s folding, from sqlglot, with one exception: the
    MySQL family (MySQL, Doris, StarRocks, SingleStore). sqlglot treats its
    identifiers as case-sensitive because table names can be, depending on
    the server; column names are case-insensitive on every server, quoted or
    not, so they are folded to lower case here (see `_case_insensitive_columns`).

    Like `mocks.link_types`, a contract with the R package's bridge and not
    user API: its name, module, signature and result change only as
    ``docs/adr/0012-link-types-is-a-contract-with-the-r-bridge.md`` allows.
    `dialect` is not checked: sqlglot reads None or a blank name as its own
    generic dialect, and raises `ValueError` for one it doesn't know.
    """
    ident = mock_column_identifier(name)
    if _case_insensitive_columns(dialect):
        return ident.name.lower()
    normalize_identifiers(ident, dialect=dialect)
    return ident.name


def normalize_quoted_column(name: str, dialect: str) -> str:
    """The name the mock column `name` resolves to in `dialect` when read as
    a quoted identifier: the exact name a database lists in
    ``information_schema``. On Postgres `createdAt` gives `createdAt`, where
    `normalize_column` gives `createdat`; on DuckDB, which folds quoted names
    too, both give `createdat`. A name already written in double quotes is
    read as it is."""
    if mock_column_identifier(name).args.get("quoted"):
        return normalize_column(name, dialect)
    return normalize_column('"' + name.replace('"', '""') + '"', dialect)


@functools.lru_cache(maxsize=64)
def _case_insensitive_columns(dialect: str) -> bool:
    """Whether `dialect` resolves column names case-insensitively although
    sqlglot folds its identifiers as case-sensitive.

    The MySQL family: sqlglot's MySQL dialect and its subclasses Doris,
    StarRocks and SingleStore. Column names are case-insensitive in each,
    whatever the setting that governs table names:

    - MySQL: "column, index, stored routine, event, and resource group names
      are not case-sensitive on any platform" (Reference Manual, Identifier
      Case Sensitivity).
    - StarRocks: column names (and aliases) are not case-sensitive (System
      limits page).
    - SingleStore: column names are not subject to
      `table_name_case_sensitivity` (Database Object Case-Sensitivity page).
    - Doris: the catalog looks columns up case-insensitively (its frontend's
      `Table.nameToColumn` is a `CASE_INSENSITIVE_ORDER` map).

    ClickHouse and Fabric stay case-sensitive, as sqlglot has them: both
    resolve column names by exact case (Fabric under its default
    `Latin1_General_100_BIN2_UTF8` collation).
    """
    return isinstance(Dialect.get_or_raise(dialect), MySQL)


# The only parts a table-name key may carry: no alias, sample, joins, etc.
_KEY_PARTS = {"this", "db", "catalog"}


def normalize_key(key: str, dialect: str, *, argument: str = "mocks") -> str:
    """Return the name a mock key matches the query's tables by.

    Each part of the key is folded as `dialect` folds an identifier, honoring
    quoting, and the parts are joined with dots: in Postgres
    ``"Analytics.Orders"`` gives ``"analytics.orders"`` and ``'"Orders"'``
    gives ``"Orders"``. Two keys match the same table exactly when they give
    the same name, and the names in a `RewritePlan`'s sets are in this form,
    so a wrapper can match keys the way querytest does.

    Parameters
    ----------
    key
        A key of `mocks`: exactly one table name,
        ``[catalog.][schema.]table``, quoting any part that isn't a plain
        identifier.
    dialect
        The dialect the key is read in, named as for `source_dialect`.
    argument
        The argument the key came from, for the error message: ``"mocks"``
        unless you name another.

    Returns
    -------
    str
        The normalized qualified name.

    Raises
    ------
    MockKeyError
        If `key` isn't exactly one table name (an alias, a second table, a
        clause, a fourth part or a function call), rather than reinterpreting
        it as SQL.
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
