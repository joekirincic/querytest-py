class QuerytestError(Exception):
    """Base class for every error querytest raises."""


def _rebuild(cls, message, attrs):
    return cls(message, **attrs)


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


class MockTooLargeError(QuerytestError):
    """Raised when a mock has more rows than the target engine can take.

    A mock is written as one ``UNION ALL`` term per row, and SQLite allows at
    most 500 terms in a compound SELECT, so a mock rendered for a SQLite
    target can have at most 500 rows.
    """


class LargeMockWarning(UserWarning):
    """Warns that a mock being rendered has 100,000 rows or more.

    Mocks are meant to be small. One this large is slow to render and slower
    to run, and its SQL may exceed the statement-size limit of some engines.
    To test against that much data, load it into a table and leave the table
    unmocked. Not a `QuerytestError`: the render goes ahead.
    """


class TranslationGapWarning(UserWarning):
    """Warns that `run_mocked` translated a query to DuckDB on its own
    initiative and the translation left gaps.

    Raised only on the default path: no `connection`, no `target_dialect`,
    and a `source_dialect` that isn't DuckDB, so querytest translated to
    DuckDB without being asked. The listed constructs may not keep their
    meaning (see `RewritePlan.translation_gaps`). Pass
    ``strict_translation=True`` to raise `UnfaithfulTranslationError`
    instead, ``target_dialect="duckdb"`` to say the translation is intended,
    or ``connection=`` to run on an engine of the source dialect. Not a
    `QuerytestError`: the query still runs.
    """


class DialectMismatchError(QuerytestError, ValueError):
    """Raised by `run_mocked` when the SQL would reach DuckDB in another
    dialect without being translated.

    Two cases: no `connection` (so the query runs on an in-memory DuckDB
    database) with a `target_dialect` that isn't DuckDB; or a DuckDB
    `connection` with a `source_dialect` that isn't DuckDB and no
    `target_dialect`. Set ``target_dialect="duckdb"`` to translate, or pass a
    connection to an engine of the dialect you meant. Also a `ValueError`.
    """


class MockKeyError(QuerytestError, ValueError):
    """Raised by `analyze` when a key of `mocks` or `schemas` can't be used.

    Either the key isn't exactly one table name (``[catalog.][schema.]table``,
    no alias, nothing else), or two keys of the same argument normalize to the
    same name, so one would silently replace the other. Also a `ValueError`.

    Attributes:
        argument: ``"mocks"`` or ``"schemas"`` — which argument the key is in.
        keys: the offending keys as the user wrote them — one malformed key,
            or the two keys that normalize to the same name.
    """

    def __init__(
        self,
        message: str,
        *,
        argument: str | None = None,
        keys: tuple[object, ...] = (),
    ) -> None:
        super().__init__(message)
        self.argument = argument
        self.keys = keys

    def __reduce__(self):  # keep the attributes through pickling
        return (
            _rebuild,
            (type(self), str(self), {"argument": self.argument, "keys": self.keys}),
        )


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

    Attributes:
        key: the `schemas` key (the table) as the user wrote it.
        column: the column whose type is invalid, or None when the table's
            schema itself isn't a mapping.
        value: the offending type value (or the whole schema, when `column`
            is None).
    """

    def __init__(
        self,
        message: str,
        *,
        key: str | None = None,
        column: str | None = None,
        value: object = None,
    ) -> None:
        super().__init__(message)
        self.key = key
        self.column = column
        self.value = value

    def __reduce__(self):  # keep the attributes through pickling
        return (
            _rebuild,
            (
                type(self),
                str(self),
                {"key": self.key, "column": self.column, "value": self.value},
            ),
        )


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
