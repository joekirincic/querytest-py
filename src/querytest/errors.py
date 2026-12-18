import sqlglot.errors as _sqlglot_errors


class QuerytestError(Exception):
    """Base class for every error querytest raises."""


def _rebuild(cls, message, attrs):
    return cls(message, **attrs)


class MissingSchemaError(QuerytestError):
    """Raised when a column's type can't be inferred and no schema pins it.

    A mock with zero rows and no schema, or an all-NULL unschema'd column —
    add a schema entry so the CTE has a known type.
    """

    def __init__(self, message: str, *, columns: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.columns = columns

    def __reduce__(self):
        return (_rebuild, (type(self), str(self), {"columns": self.columns}))


class UnmockedTableError(QuerytestError):
    """Raised in strict mode when a mock key matched no table in the query.

    An unused — usually mistyped — mock key. Raised when `strict=True`, the
    default; tables left unmocked on purpose pass through without error. The
    message suggests the table each key was probably meant for (see
    `RewritePlan.suggestions`).

    Attributes:
        unused: the unused mock keys, normalized and sorted.
    """

    def __init__(self, message: str, *, unused: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.unused = unused

    def __reduce__(self):  # keep the attributes through pickling
        return (_rebuild, (type(self), str(self), {"unused": self.unused}))


class UnusedSchemaError(QuerytestError):
    """Raised in strict mode when a `schemas` key has no mock of that name.

    Usually a typo in the schema key, so the type pin never applies. Raised
    when `strict=True`, the default; `RewritePlan.unused_schemas` reports it
    always. The message suggests the mock each key was probably meant for.

    Attributes:
        unused: the unused schema keys, normalized and sorted.
    """

    def __init__(self, message: str, *, unused: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.unused = unused

    def __reduce__(self):  # keep the attributes through pickling
        return (_rebuild, (type(self), str(self), {"unused": self.unused}))


class PassthroughError(QuerytestError):
    """Raised by `run_mocked` when a table has no mock and there is no connection.

    The query reads a table that has no mock, and no `connection` was given.

    With no `connection` the query runs on an empty in-memory DuckDB
    database, where a passthrough table can never resolve, so querytest
    refuses before running it. Add a mock, or pass a `connection` where the
    table exists. The message suggests the mock each table was probably
    meant to get.

    Attributes:
        passthrough: the tables with no mock, normalized and sorted.
    """

    def __init__(self, message: str, *, passthrough: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.passthrough = passthrough

    def __reduce__(self):  # keep the attributes through pickling
        return (_rebuild, (type(self), str(self), {"passthrough": self.passthrough}))


class ExecutionError(QuerytestError):
    """Raised by `run_mocked` when the database rejects the rewritten query.

    The message is the database's own, with querytest's internal mock CTE
    names (``__qt_mock__orders``) translated back to your table names, plus a
    hint where querytest can give one: a column no mock has, a function from
    another dialect, a missing passthrough table, a value that can't be cast.
    The driver's exception is ``__cause__``. The rewritten SQL is also added
    as a note, so tracebacks and pytest failures show it.

    Attributes:
        sql: the rewritten SQL that failed.
        hint: the hints, possibly empty.
    """

    def __init__(
        self, message: str, *, sql: str | None = None, hint: tuple[str, ...] = ()
    ) -> None:
        super().__init__(message)
        self.sql = sql
        self.hint = hint

    def __reduce__(self):  # keep the attributes through pickling
        return (_rebuild, (type(self), str(self), {"sql": self.sql, "hint": self.hint}))


class AmbiguousTypeError(QuerytestError):
    """Raised when a mock value can't render as a SQL literal without a schema.

    For example a UUID, a dict, or a column mixing naive and aware datetimes;
    add a schema entry to pin the column's type so the value can be cast. One
    error names every such column, with a `schemas` argument to start from.
    """


class MockShapeError(QuerytestError):
    """Raised when a mock's rows and schema are incoherent.

    Rows with mismatched keys, a column name that isn't a non-empty string, or
    a schema naming a column the rows don't have. For the last, the message
    suggests the mock column each was probably meant for, and lists the mock's
    columns.

    Attributes:
        table: for a schema column the rows lack, the mock key as written;
            else None.
        columns: those schema columns; else empty.
    """

    def __init__(
        self,
        message: str,
        *,
        table: str | None = None,
        columns: tuple[str, ...] = (),
    ) -> None:
        super().__init__(message)
        self.table = table
        self.columns = columns

    def __reduce__(self):  # keep the attributes through pickling
        return (
            _rebuild,
            (type(self), str(self), {"table": self.table, "columns": self.columns}),
        )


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
    """Warns that `run_mocked` translated a query and the translation left gaps.

    `run_mocked` renders in the dialect of the engine it can identify from the
    connection (DuckDB with no `connection` or a DuckDB connection, SQLite for
    a `sqlite3.Connection`), so a query in another `source_dialect` is
    translated without being asked. The constructs listed may not keep their
    meaning (see `RewritePlan.translation_gaps`). Pass
    ``strict_translation=True`` to raise `UnfaithfulTranslationError`
    instead, or a `connection` to a database of the source dialect to run the
    query untranslated. Not a `QuerytestError`: the query still runs.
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


class ParseError(QuerytestError, _sqlglot_errors.ParseError):
    """Raised when `sql` can't be parsed in `source_dialect`.

    Wraps sqlglot's own ``ParseError`` or ``TokenError``, kept as
    ``__cause__``, with sqlglot's terminal colour codes removed from the
    message. Also a ``sqlglot.errors.ParseError``, so existing handlers for
    that still catch it; ``errors`` holds sqlglot's structured error list.
    """


class InvalidArgumentError(QuerytestError, ValueError, TypeError):
    """Raised when an argument has the wrong type, or a dialect name is unknown.

    For an unknown dialect the message suggests the nearest names (an alias
    such as ``"pg"`` for ``"postgres"``, a case slip, or a close spelling).
    Also a `ValueError` and a `TypeError`, the exceptions such input raised
    before.

    Attributes:
        argument: the name of the argument at fault, e.g. ``"source_dialect"``.
        dialect: the dialect as given, for a dialect error; else None.
    """

    def __init__(
        self,
        message: str,
        *,
        argument: str | None = None,
        dialect: object = None,
    ) -> None:
        super().__init__(message)
        self.argument = argument
        self.dialect = dialect

    def __reduce__(self):  # keep the attributes through pickling
        return (
            _rebuild,
            (
                type(self),
                str(self),
                {"argument": self.argument, "dialect": self.dialect},
            ),
        )


class InvalidMocksError(QuerytestError, ValueError):
    """Raised when `mocks` doesn't have the shape querytest needs.

    `mocks` is a dict mapping each table name to a list of rows, each row a
    dict of column values. A bad *key* raises `MockKeyError` instead, whose
    ``argument`` is ``"mocks"``.
    """


class InvalidSchemasError(QuerytestError, ValueError):
    """Raised when `schemas` doesn't have the shape querytest needs.

    `schemas` is a dict mapping each table name to a dict of column types.
    `SchemaTypeError`, for a type that isn't a SQL type, is a subclass. A bad
    *key* raises `MockKeyError` instead, whose ``argument`` is ``"schemas"``.
    """


class UnsupportedColumnError(QuerytestError, TypeError):
    """Raised when a mock value has a type querytest can't write as SQL.

    querytest writes a value as a SQL literal, or under a schema's CAST as its
    text. Bytes, sets and objects with no text form of their own (a plain
    ``object()``, a class without ``__str__``) have no text that means their
    value, so they can't be written either way. Convert them first.

    Attributes:
        column: the mock column holding the value.
        column_class: the name of the value's type, e.g. ``"bytes"``.
    """

    def __init__(
        self,
        message: str,
        *,
        column: str | None = None,
        column_class: str | None = None,
    ) -> None:
        super().__init__(message)
        self.column = column
        self.column_class = column_class

    def __reduce__(self):  # keep the attributes through pickling
        return (
            _rebuild,
            (
                type(self),
                str(self),
                {"column": self.column, "column_class": self.column_class},
            ),
        )


class UnsupportedStatementError(QuerytestError):
    """Raised by `analyze` when the SQL is not a SELECT statement.

    querytest tests SELECT statements: a ``SELECT`` (with or without
    ``WITH``), a set operation such as ``UNION``, or ``VALUES``.
    ``CREATE TABLE ... AS``, ``INSERT``, ``UPDATE``, ``DELETE``, ``MERGE`` and
    other statements are not rewritten; for ``CREATE TABLE ... AS SELECT`` or
    ``INSERT ... SELECT``, pass that ``SELECT`` on its own.
    """


class SchemaTypeError(InvalidSchemasError):
    """Raised by `analyze` when a `schemas` entry isn't a usable SQL type.

    A schema maps each table to ``{column: type}``, where a type is a
    `QueryTestType` member or a type string such as ``"DECIMAL(18, 2)"``,
    read in the source dialect. A subclass of `InvalidSchemasError`, and so
    also a `ValueError`.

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
    select from (a plain query with no `WITH`). Inspect `RewritePlan.cte_names`
    for the names you can select.
    """


class UnfaithfulTranslationError(QuerytestError):
    """Raised under `strict_translation` when a translation would not be faithful.

    A construct of the query can't be translated to the target dialect
    without possibly changing its meaning.

    For example an integer division whose operands can't be proven integer, so
    a bare `/` might silently switch from integer to float division. Inspect
    `RewritePlan.translation_gaps` for finer control.
    """
