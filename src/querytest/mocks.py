"""`mock_table`: a mock table's rows together with the column types they need
(#109).

Types travel with the mock they describe, so there is no second dict keyed by
the same table names to fall out of step with `mocks`. The rows decide which
columns a mock has; `types` gives types for those columns and nothing else,
so a whole registry entry for the table can be passed, and its entries for
columns the rows lack are ignored (and reported by `RewritePlan.ignored_types`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, NamedTuple

import sqlglot
from sqlglot import exp

from ._validate import read_rows
from .errors import (
    InvalidMocksError,
    InvalidSchemasError,
    MockShapeError,
    SchemaTypeError,
)
from .matching import normalize_column
from .types import QueryTestType, SchemaType

if TYPE_CHECKING:  # type hints only; querytest never imports either library
    import pandas as pd
    import polars as pl


class MockTable:
    """A mock table's rows, with types for some or all of its columns.

    `mock_table` makes one; you don't construct it. Use it as a value of
    `mocks` wherever a list of row dicts or a DataFrame goes. A `MockTable`
    can't be changed: it holds a copy of the rows it was given, so changing
    the list or DataFrame afterwards does not change the mock.
    """

    __slots__ = ("rows", "types", "_library")

    rows: tuple[Mapping[str, Any], ...]
    """The rows, one read-only mapping of column name to value per row, with
    their values as given. numpy and pandas values in them are read as
    Python values when the mock is used, as for rows given directly in
    `mocks`, and a DataFrame's by a DataFrame's rules (a pandas ``NaN`` is
    ``NULL``)."""

    types: Mapping[str, SchemaType]
    """The column types, as given to `mock_table`: read-only, and empty when
    none were given."""

    _library: str | None

    def __init__(self) -> None:
        raise TypeError("make a MockTable with mock_table(rows, types=...)")

    @classmethod
    def _create(
        cls,
        rows: Sequence[Mapping[str, Any]],
        types: Mapping[str, SchemaType],
        library: str | None,
    ) -> MockTable:
        # Not __init__: a MockTable comes from `mock_table`, which checks its
        # arguments, and the reference docs show a class's constructor
        # arguments as its signature. `library` is the DataFrame library the
        # rows came from, or None, so that their values are read by that
        # frame's rules when the mock is used (`_validate.check_mocks`).
        self = cls.__new__(cls)
        object.__setattr__(
            self, "rows", tuple(MappingProxyType(dict(row)) for row in rows)
        )
        object.__setattr__(self, "types", MappingProxyType(dict(types)))
        object.__setattr__(self, "_library", library)
        return self

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError(f"a MockTable can't be changed; can't set {name!r}")

    def __delattr__(self, name: str) -> None:
        raise AttributeError(f"a MockTable can't be changed; can't delete {name!r}")

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, MockTable):
            return NotImplemented
        return (
            self.rows == other.rows
            and dict(self.types) == dict(other.types)
            and self._library == other._library
        )

    __hash__ = None  # holds mappings, so unhashable, like a dict

    def __repr__(self) -> str:
        rows = [dict(row) for row in self.rows]
        if not self.types:
            return f"mock_table({rows!r})"
        return f"mock_table({rows!r}, types={dict(self.types)!r})"

    def __reduce__(self) -> tuple[Any, ...]:  # pickling and copying
        return (
            MockTable._create,
            ([dict(row) for row in self.rows], dict(self.types), self._library),
        )


def mock_table(
    rows: Sequence[Mapping[str, object]] | pd.DataFrame | pl.DataFrame,
    *,
    types: Mapping[str, SchemaType] | None = None,
) -> MockTable:
    """Attach column types to a mock table's rows.

    Most mocks need no types: a column's type is inferred from its values.
    Wrap the rows in `mock_table` for a column whose type can't be inferred
    (an all-``None`` column, a UUID or a dict), for an exact type
    (``DECIMAL(12, 2)``, ``TIMESTAMPTZ``), and for a mock with no rows,
    whose columns come from `types`.

    The rows decide which columns the mock has. `types` gives the types of
    those columns, and its entries for other columns are ignored, so the
    types of a whole table can be passed for a mock that fills in only a
    few of its columns: ``mock_table(rows, types=WAREHOUSE["sales.orders"])``.
    `RewritePlan.ignored_types` lists the entries that were ignored.

    Parameters
    ----------
    rows
        The table's rows: a list of rows, each a dict mapping column names to
        Python values, with the same keys in every row; or a pandas or
        polars DataFrame, read as for a DataFrame given directly in
        `mocks`. May be empty, when `types` gives the columns.
    types
        Column types, keyed by column name: a type string read in the
        query's `source_dialect`, such as ``"NUMERIC(18, 2)"``, or a
        `QueryTestType` member. A name matches a column of the rows as the
        source dialect resolves identifiers, so on Snowflake the type of
        ``"AMOUNT"`` applies to a column ``"amount"``, and on any dialect a
        name written with double quotes, ``'"Amount"'``, matches only
        that case. With no rows, every entry is a column.

    Returns
    -------
    MockTable
        The rows and types, to give as a value of `mocks`.

    Raises
    ------
    InvalidMocksError
        If `rows` is not a list of row dicts or a DataFrame.
    MockShapeError
        If a column name in `rows` or `types` isn't a non-empty string.
    SchemaTypeError
        If `types` isn't a mapping, or one of its values isn't a type string
        or a `QueryTestType` member. Whether a string is a SQL type is
        checked against the source dialect, when the mock is used.

    Examples
    --------
    >>> from querytest import mock_table, run_mocked
    >>> orders = [{"customer": 1, "amount": "10.50"}, {"customer": 1, "amount": "5"}]
    >>> run_mocked(
    ...     "SELECT customer, SUM(amount) AS total FROM orders GROUP BY customer",
    ...     {"orders": mock_table(orders, types={"amount": "DECIMAL(12, 2)"})},
    ...     "postgres",
    ... )
    [{'customer': 1, 'total': Decimal('15.50')}]
    """
    if isinstance(rows, MockTable):
        raise InvalidMocksError(
            "mock_table was given a MockTable as its rows. Give the rows "
            "themselves, with all of the types in one `types`: "
            "`mock_table(table.rows, types={**table.types, ...})`."
        )
    # The values are converted when the mock is used, where its key can name
    # a value that can't be in a message (`_validate.check_mocks`).
    checked, library = read_rows(rows, "the rows given to mock_table")
    return MockTable._create(checked, _check_types(types), library)


def _check_types(types: object) -> dict[str, SchemaType]:
    """The `types` given to `mock_table` as a dict, checked for what can be
    checked without the source dialect."""
    if types is None:
        return {}
    if not isinstance(types, Mapping):
        raise SchemaTypeError(
            "`types` of mock_table must map column names to types, such as "
            f"{{'amount': 'DECIMAL(12, 2)'}}; got {type(types).__name__}.",
            value=types,
        )
    checked: dict[str, SchemaType] = {}
    for column, value in types.items():
        if not isinstance(column, str) or not column:
            raise MockShapeError(
                f"`types` of mock_table has the column name {column!r}; column "
                "names must be non-empty strings."
            )
        if isinstance(value, exp.DataType):
            raise SchemaTypeError(
                f"`types` of mock_table, column {column!r}: write the type as a "
                f"string, {value.sql()!r}, or as a QueryTestType member. "
                "`types` doesn't take sqlglot DataType objects.",
                column=column,
                value=value,
            )
        if not isinstance(value, QueryTestType) and not (
            isinstance(value, str) and value.strip()
        ):
            raise SchemaTypeError(
                f"`types` of mock_table, column {column!r}: {value!r} is not a "
                "SQL type. Give a QueryTestType member or a type string in the "
                "query's source dialect, such as 'DECIMAL(18, 2)'.",
                column=column,
                value=value,
            )
        checked[column] = value
    return checked


def parse_types(
    label: str, types: Mapping[str, SchemaType], dialect: str
) -> dict[str, exp.DataType]:
    """A mock's `types` (checked by `mock_table`) as ``{column: DataType}``,
    each type string parsed in `dialect`. One that isn't a SQL type there
    raises `SchemaTypeError` naming the mock key as written (`label`), the
    column and the value."""
    parsed: dict[str, exp.DataType] = {}
    for column, value in types.items():
        if isinstance(value, QueryTestType):
            parsed[column] = exp.DataType(this=value.value)
            continue
        try:
            parsed[column] = exp.DataType.build(value, dialect=dialect)
        except (sqlglot.errors.SqlglotError, ValueError):
            raise SchemaTypeError(
                f"mock table {label!r}, `types` column {column!r}: {value!r} is "
                "not a SQL type. Give a QueryTestType member or a type string "
                f"in the {dialect} dialect, such as 'DECIMAL(18, 2)'.",
                key=label,
                column=column,
                value=value,
            ) from None
    return parsed


class MockTypes(NamedTuple):
    """A mock's `types` matched to its columns."""

    schema: dict[str, exp.DataType]
    """The types that apply, keyed by the mock's own column names: the row
    keys as written, or, with no rows, the `types` names."""

    ignored: tuple[str, ...]
    """The `types` names that match no column of the rows, as written."""


def match_types(
    label: str,
    rows: Sequence[Mapping[str, Any]],
    types: Mapping[str, exp.DataType],
    dialect: str,
) -> MockTypes:
    """Match a mock's parsed `types` to the columns of its rows.

    The rows decide the columns: a `types` name applies to the row column it
    resolves to in `dialect` (`normalize_column`), and is ignored when it
    resolves to none. With no rows, every `types` name is a column. Two
    `types` names that resolve to the same column raise
    `InvalidSchemasError`, since only one of them could apply.
    """
    by_name: dict[str, str] = {}
    for column in types:
        name = normalize_column(column, dialect)
        if name in by_name:
            raise InvalidSchemasError(
                f"mock table {label!r}: `types` names {by_name[name]!r} and "
                f"{column!r} are the same column in {dialect}, {name!r}; keep "
                "only one of them."
            )
        by_name[name] = column
    if not rows:
        return MockTypes(dict(types), ())
    schema: dict[str, exp.DataType] = {}
    for column in rows[0]:
        given = by_name.get(normalize_column(column, dialect))
        if given is not None:
            schema[column] = types[given]
    matched = {by_name[normalize_column(c, dialect)] for c in schema}
    return MockTypes(schema, tuple(c for c in types if c not in matched))
