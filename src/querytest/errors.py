import sqlglot.errors as _sqlglot_errors


class QuerytestError(Exception):
    """Base class for every error querytest raises."""


def _rebuild(cls, message, attrs):
    return cls(message, **attrs)


class MissingSchemaError(QuerytestError):
    """Raised when a mock column's type can't be inferred and none is given.

    A mock with zero rows and no `types`, or an all-NULL column with no type:
    give its type with ``mock_table(rows, types=...)`` so the CTE has a known
    type. When `types` names a column the rows don't have that is a few
    edits from the all-NULL one, the message suggests it.

    Attributes:
        columns: All-NULL columns without a type, in mock order. Empty for a
            mock with no rows.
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
    """Raised when a mock value can't render as a SQL literal without a type.

    For example a UUID, a dict, a numpy ``datetime64`` with nanoseconds, or a
    column mixing naive and aware datetimes; give the column a type with
    ``mock_table(rows, types=...)`` so the value can be cast. One error names
    every such column, with the `mock_table` calls to start from.
    """


class MockShapeError(QuerytestError):
    """Raised when a mock's rows and types are incoherent.

    Rows with mismatched keys, a column name that isn't a non-empty string
    (in the rows or in `types`), or a pandas DataFrame whose column names
    repeat. Also raised when the mock is rendered if its `types` names none
    of the columns of its rows, which usually means the types of another
    table; the message then lists the mock's columns. `types` naming only
    some of them is not an error: the rest are ignored (see
    `RewritePlan.ignored_types`).

    Attributes:
        table: when `types` matched no column, the mock key as written; else
            None.
        columns: those `types` columns; else empty.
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
    """Raised by `analyze` when a key of `mocks` can't be used.

    Either the key isn't exactly one table name (``[catalog.][schema.]table``,
    no alias, nothing else), or two keys normalize to the same name, so one
    would silently replace the other. Also a `ValueError`.

    Attributes:
        argument: the argument the key is in, ``"mocks"``.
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
    Also raised for the removed `schemas` argument, saying what to write
    instead. Also a `ValueError` and a `TypeError`, the exceptions such input
    raised before.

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

    `mocks` is a dict mapping each table name to its rows: a list of row
    dicts, a DataFrame, or a `mock_table` of either. A bad *key* raises
    `MockKeyError` instead, whose ``argument`` is ``"mocks"``.
    """


class InvalidSchemasError(QuerytestError, ValueError):
    """Raised when a mock's `types` can't be used.

    `types`, given to `mock_table`, maps column names to types. This class is
    raised by `analyze` when two of its names are the same column in the
    source dialect and only one of them could apply, such as ``amount`` and
    ``AMOUNT`` on DuckDB, which ignores case; the Notes of `mock_table` give
    the rule. `SchemaTypeError`, for a type that isn't a SQL type, is a
    subclass. It is no longer raised for the shape of `schemas`, which was
    removed.
    """


class UnsupportedColumnError(QuerytestError, TypeError):
    """Raised when a mock value has a type querytest can't write as SQL.

    querytest writes a value as a SQL literal, or as its text under a CAST to
    the type given for its column. Bytes, sets and objects with no text form
    of their own (a plain ``object()``, a class without ``__str__``) have no
    text that means their value, so they can't be written either way. Convert
    them first. A numpy array raises it too, as its text is ``[1 2]``:
    ``.tolist()`` makes it a list. In `expected`, such an array raises
    `InvalidArgumentError`.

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
    """Raised when an entry of a mock's `types` isn't a usable SQL type.

    `types` maps each column to a `QueryTestType` member or a type string
    such as ``"DECIMAL(18, 2)"``, read in the source dialect. `mock_table`
    raises it for a value that is neither, and `analyze` for a string that
    isn't a type in the source dialect, but only for an entry that applies
    to a column of the mock (every entry, for a mock with no rows): an
    ignored entry is never read. A subclass of `InvalidSchemasError`, and so
    also a `ValueError`.

    Attributes:
        key: the mock key (the table) as the user wrote it, when `analyze`
            raised it; None from `mock_table`, which has no key.
        column: the column whose type is invalid, or None when `types`
            itself isn't a mapping.
        value: the offending type value (or the whole of `types`, when
            `column` is None).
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
