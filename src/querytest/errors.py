class QuerytestError(Exception):
    """Base class for every error querytest raises."""


class MissingSchemaError(QuerytestError):
    """Raised when a column's type can't be inferred and no schema pins it.

    A mock with zero rows and no schema, or an all-NULL unschema'd column —
    add a schema entry so the CTE has a known type.
    """


class UnmockedTableError(QuerytestError):
    """Raised in strict mode when a mock key matched no table in the query.

    An unused — usually mistyped — mock key. Only raised when `strict=True`;
    tables left unmocked on purpose pass through without error.
    """


class UnusedSchemaError(QuerytestError):
    """Raised in strict mode when a `schemas` key has no mock of that name.

    Usually a typo in the schema key, so the type pin never applies. Only
    raised when `strict=True`; `RewritePlan.unused_schemas` reports it always.
    """


class AmbiguousTypeError(QuerytestError):
    """Raised when a mock value can't render as a SQL literal without a schema.

    For example a date or Decimal in an unschema'd column; add a schema entry
    to pin the column's type so the value can be cast.
    """


class MockShapeError(QuerytestError):
    """Raised when a mock's rows and schema are incoherent.

    Rows with mismatched keys, or a schema naming a column the rows don't have.
    """


class MockKeyError(QuerytestError, ValueError):
    """Raised by `analyze` when a key of `mocks` or `schemas` can't be used.

    Either the key isn't exactly one table name (``[catalog.][schema.]table``,
    no alias, nothing else), or two keys of the same argument normalize to the
    same name, so one would silently replace the other. Also a `ValueError`.
    """


class MultipleStatementsError(QuerytestError):
    """Raised by `analyze` when the SQL holds more than one statement.

    querytest rewrites a single statement. Run any setup statements (e.g. a
    ``CREATE TEMP TABLE``) yourself and pass the query on its own. Stray
    semicolons and trailing comments don't count as statements.
    """


class SchemaTypeError(QuerytestError, ValueError):
    """Raised by `analyze` when a `schemas` entry isn't a usable SQL type.

    A schema maps each table to ``{column: type}``, where a type is a
    `SqlglotType` member, a sqlglot ``exp.DataType``, or a type string such as
    ``"DECIMAL(18, 2)"`` read in the source dialect. Also a `ValueError`.
    """


class UnknownCTEError(QuerytestError):
    """Raised when `select_cte` names no top-level CTE of the query.

    Either the name matched nothing, or the query has no top-level CTEs to
    select from (e.g. a plain query with no `WITH`, or a DDL/DML wrapper whose
    `WITH` isn't at the top). Inspect `RewritePlan.cte_names` for the names you
    can select.
    """


class UnfaithfulTranslationError(QuerytestError):
    """Raised under strict_translation when a construct can't be translated to
    the target dialect faithfully.

    For example an integer division whose operands can't be proven integer, so
    a bare `/` might silently switch from integer to float division. Inspect
    `RewritePlan.translation_gaps` for finer control.
    """
