"""`mock_table`: a mock table's rows together with the column types they need
(#109).

Types travel with the mock they describe, so there is no second dict keyed by
the same table names to fall out of step with `mocks`. The rows decide which
columns a mock has; `types` gives types for those columns and nothing else,
so a whole registry entry for the table can be passed, and its entries for
columns the rows lack are ignored (and reported by `RewritePlan.ignored_types`).
"""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, NamedTuple

import sqlglot
from sqlglot import exp
from sqlglot.dialects.dialect import Dialect

from ._validate import read_rows
from .errors import (
    InvalidMocksError,
    InvalidSchemasError,
    MockShapeError,
    SchemaTypeError,
)
from .matching import normalize_column, normalize_quoted_column
from .types import QueryTestType, SchemaType

if TYPE_CHECKING:  # type hints only; querytest never imports either library
    import pandas as pd
    import polars as pl


class MockTable:
    """A mock table's rows, with types for some or all of its columns.

    `mock_table` makes one; you don't construct it. Use it as a value of
    `mocks` wherever a list of row dicts or a DataFrame goes. A `MockTable`
    can't be changed: it holds a copy of the rows it was given, lists, dicts,
    sets and tuples in its cells included, so changing the list or DataFrame
    afterwards does not change the mock. Two compare equal when their rows,
    columns and types are the same, in the same order, and their rows came
    from the same kind of input: a list of rows, or a DataFrame of the same
    library.
    """

    __slots__ = ("rows", "types", "_library")

    rows: tuple[Mapping[str, Any], ...]
    """The rows, one read-only mapping of column name to value per row.

    The values are kept as given. numpy and pandas values in them are read as
    Python values when the mock is used, as for rows given directly in
    `mocks`, and a DataFrame's by a DataFrame's rules (a pandas ``NaN`` is
    ``NULL``)."""

    types: Mapping[str, SchemaType]
    """The column types as given to `mock_table`, read-only.

    Empty when none were given."""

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
        rows = tuple(
            MappingProxyType({k: _copy_cell(v) for k, v in row.items()}) for row in rows
        )
        object.__setattr__(self, "rows", rows)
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
        # In order: the order of the columns, and of `types` for an empty
        # mock, is the order of the mock's columns.
        return (
            [list(row.items()) for row in self.rows]
            == [list(row.items()) for row in other.rows]
            and list(self.types.items()) == list(other.types.items())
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
        `QueryTestType` member. A name types the column of the rows that the
        query would resolve it to, so on Snowflake ``AMOUNT`` types the
        column ``amount``. Names that match no column are ignored. The Notes
        below give the full rule, and what happens with no rows.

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
        checked against the source dialect when the mock is used, for the
        entries that apply.

    Notes
    -----
    **Which column a name types.** A `types` name types the column of the
    rows that the query would resolve it to in the source dialect. In order
    of preference, a name matches:

    1. the row key written the same way;
    2. the column the name resolves to when read bare, folded as the dialect
       folds column names: on Postgres ``Amount`` is ``amount``, on Snowflake
       ``AMOUNT`` is ``amount``, and on MySQL, Doris, StarRocks and
       SingleStore, whose column names ignore case, any spelling matches. On
       ClickHouse and Fabric only the same case does. A name written in
       double quotes, ``'"Amount"'``, is a quoted name: it keeps its case
       where the dialect keeps a quoted name's case (Postgres, Snowflake),
       and is folded where it doesn't (DuckDB, BigQuery, the MySQL family);
    3. the column whose exact name it is, as ``information_schema`` lists
       names: on Postgres ``createdAt`` types the row key ``'"createdAt"'``,
       the column a query writes as ``"createdAt"``.

    Each name types at most one column, and each column takes at most one
    name.

    **Names that match no column** are ignored, so a misspelled name is
    ignored too, and its column's type is inferred from its values. They are
    listed by `RewritePlan.ignored_types` and in the printed plan, and an
    all-``None`` column's `MissingSchemaError` names one spelled nearly like
    it. If no name matches any column, rendering the mock raises
    `MockShapeError`: `types` most likely holds another table's types.

    **A mock with no rows** has every `types` name as a column, in order. A
    name is used as written, read bare unless it is in double quotes, so an
    ``information_schema`` name ``createdAt`` is the column ``createdat`` on
    Postgres. Where column names keep their case, as on your own Postgres,
    write it ``'"createdAt"'`` for an empty mock; DuckDB, which `run_mocked`
    uses by default, ignores the case.

    **Only the entries that apply are read as types**, when the mock is
    used: those that match a column, or every entry of a mock with no rows.
    An entry for another column may hold a type querytest can't read, such as
    a Postgres enum; one that applies raises `SchemaTypeError`. Two names of
    which only one could apply raise `InvalidSchemasError`: with rows, names
    that are the same column read bare and quoted (``x`` and ``X`` on
    DuckDB); with no rows, names that are the same column read bare.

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

    A type for a column the rows don't have is ignored, and listed by the
    plan:

    >>> from querytest import analyze
    >>> types = {"amount": "DECIMAL(12, 2)", "status": "TEXT"}
    >>> plan = analyze(
    ...     "SELECT customer, amount FROM orders",
    ...     {"orders": mock_table(orders, types=types)},
    ...     "postgres",
    ... )
    >>> dict(plan.ignored_types)
    {'orders': ('status',)}
    """
    if isinstance(rows, MockTable):
        raise InvalidMocksError(
            "mock_table was given a MockTable as its rows. Give the rows or "
            "DataFrame it was made from, with all of the types in one "
            "`types`: `mock_table(rows, types={**table.types, ...})`."
        )
    # The values are converted when the mock is used, where its key can name
    # a value that can't be in a message (`_validate.check_mocks`).
    checked, library = read_rows(rows, "the rows given to mock_table")
    return MockTable._create(checked, _check_types(types), library)


# Cell values that can be changed in place, and may hold others that can.
_CONTAINERS = (list, dict, set, tuple)


def _copy_cell(value: Any) -> Any:
    """`value`, copied when it is a container that could be changed later."""
    return copy.deepcopy(value) if isinstance(value, _CONTAINERS) else value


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


def _parse_type(
    label: str, column: str, value: SchemaType, dialect: str, *, empty: bool
) -> exp.DataType:
    """`value`, the entry for `column` (its `types` name) of a mock's `types`
    that applies to a column, as a DataType, a type string parsed in
    `dialect`. One that isn't a SQL type there raises `SchemaTypeError`
    naming the mock key as written (`label`), the name and the value.
    `empty` says the mock has no rows, so that the message can say why the
    entry applies."""
    if isinstance(value, QueryTestType):
        return exp.DataType(this=value.value)
    try:
        return exp.DataType.build(value, dialect=dialect)
    except (sqlglot.errors.SqlglotError, ValueError):
        if empty:
            fix = (
                "The mock has no rows, so every `types` entry is one of its "
                "columns and needs a type querytest can write: give the mock "
                f"rows, or leave {column!r} out of its `types`."
            )
        else:
            fix = (
                "Give a QueryTestType member or a type string such as "
                f"'DECIMAL(18, 2)', or leave {column!r} out of the rows if "
                "the query doesn't read it."
            )
        raise SchemaTypeError(
            f"mock table {label!r}, `types` column {column!r}: {value!r} is "
            f"not a SQL type querytest can read in the {dialect} dialect. " + fix,
            key=label,
            column=column,
            value=value,
        ) from None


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
    types: Mapping[str, SchemaType],
    dialect: str,
) -> MockTypes:
    """Match a mock's `types` (checked by `mock_table`) to the columns of its
    rows, and parse the entries that apply.

    The rows decide the columns: those of the first row, or, with no rows,
    every `types` name. Which name types which column is `link_types`'s
    rule, which raises `InvalidSchemasError` for two names of which only one
    could apply. Only the entries that apply are then parsed, in the order of
    the result, so a type querytest can't read (a Postgres enum, say) does
    no harm in an ignored entry.
    """
    empty = not rows
    links = link_types(label, None if empty else list(rows[0]), list(types), dialect)
    return MockTypes(
        {
            column: _parse_type(label, name, types[name], dialect, empty=empty)
            for column, name in links.columns.items()
        },
        links.ignored,
    )


class TypeLinks(NamedTuple):
    """Which `types` name types which column of a mock (`link_types`)."""

    columns: dict[str, str]
    """Each column a name types, mapped to that name, in the order of the
    mock's columns; for a mock whose columns come from the names, each name
    mapped to itself, in the order given."""

    ignored: tuple[str, ...]
    """The names that type no column, in the order given."""


def link_types(
    label: str,
    columns: Sequence[str] | None,
    names: Sequence[str],
    dialect: str,
) -> TypeLinks:
    """Link a mock's `types` names to its columns, with no types involved.

    Not part of querytest's user API: a contract with the R package's bridge
    (``docs/adr/0012-link-types-is-a-contract-with-the-r-bridge.md``), which
    checks the types itself and needs only the links. Its name, module,
    signature, result and errors change only as that ADR allows. It is the
    rule `mock_table`'s Notes describe; `match_types` calls it and then parses
    the entries it links.

    A name types a column, in this order of preference:

    1. the column written the same way;
    2. the column the name resolves to in `dialect`, read as the query would
       read it bare (`normalize_column`);
    3. the column whose resolved name is the name read as a quoted
       identifier (`normalize_quoted_column`): the exact column name, as
       ``information_schema`` lists it, so ``createdAt`` types the column
       ``'"createdAt"'`` on Postgres.

    Each name types at most one column and each column takes at most one
    name. Every name is tried by 1 before any is tried by 2, and so on, the
    earlier names and columns first; a name that types none is ignored. Every
    link is one the query could make: the name, read bare or quoted, resolves
    to that column.

    Parameters
    ----------
    label
        The mock's key as written, for error messages.
    columns
        The mock's column names, in order, or None when its columns are
        `names`: a mock with no rows, unless the caller knows its columns, as
        R does for a data frame with no rows. An empty sequence is a mock
        with rows but no columns: every name is ignored.
    names
        The `types` names, in order.
    dialect
        The source dialect: a dialect name, with settings after a comma or
        not, or a sqlglot `Dialect`. It must be given: `querytest.options` is
        not read here.

    Returns
    -------
    TypeLinks
        `columns` maps each column a name types to that name, in column
        order; with `columns` None, each name to itself, in order. `ignored`
        holds the names that type no column, in order; with `columns` None,
        none.

    Raises
    ------
    InvalidSchemasError
        For two names of which only one could apply: with columns, a name
        that lost its column to another that reads the same bare and quoted
        (``x`` and ``X`` on DuckDB); with `columns` None, two names that read
        the same bare, since both would be emitted as that column.
    TypeError
        If `label` isn't a string, or `columns` (unless None) or `names`
        isn't a sequence of strings, such as a list. A lone string is
        refused rather than read as its characters (reticulate sends a
        length-1 R vector as one).
    ValueError
        If a column or name is empty, or appears twice: a mock's columns and
        its `types` names are each distinct. Also if `dialect` is None or
        blank, or sqlglot doesn't know its name or settings.
        `InvalidSchemasError` is a `ValueError` too, so catch it, or
        `QuerytestError`, first to tell the two apart.

    Examples
    --------
    >>> from querytest.mocks import link_types
    >>> links = link_types(
    ...     "orders",
    ...     ["amount", '"createdAt"'],
    ...     ["AMOUNT", "createdAt", "status"],
    ...     "postgres",
    ... )
    >>> links.columns
    {'amount': 'AMOUNT', '"createdAt"': 'createdAt'}
    >>> links.ignored
    ('status',)
    """
    if not isinstance(label, str):
        raise TypeError(f"link_types: `label` must be a string, not {label!r}.")
    if columns is not None:
        columns = _distinct_names(columns, "columns")
    names = _distinct_names(names, "names")
    _require_dialect(dialect)
    bare = {name: normalize_column(name, dialect) for name in names}
    quoted = {name: normalize_quoted_column(name, dialect) for name in names}
    if columns is None:
        seen: dict[str, str] = {}
        for name, resolved in bare.items():
            if resolved in seen:
                first = seen[resolved]
                raise _same_column(
                    label, first, name, resolved, dialect, quoted[first] != quoted[name]
                )
            seen[resolved] = name
        return TypeLinks({name: name for name in names}, ())
    resolved_column = {column: normalize_column(column, dialect) for column in columns}
    links = (
        lambda name, column: name == column,
        lambda name, column: bare[name] == resolved_column[column],
        lambda name, column: quoted[name] == resolved_column[column],
    )
    applied: dict[str, str] = {}  # column -> the name that types it
    used: set[str] = set()  # the names in `applied`
    for link in links:
        for name in names:
            if name in used:
                continue
            for column in columns:
                if column not in applied and link(name, column):
                    applied[column] = name
                    used.add(name)
                    break
    for name in names:
        if name in used:
            continue
        for column, winner in applied.items():
            if any(link(name, column) for link in links) and (
                bare[name] == bare[winner] and quoted[name] == quoted[winner]
            ):
                raise _same_column(label, winner, name, bare[name], dialect, False)
    return TypeLinks(
        {column: applied[column] for column in columns if column in applied},
        tuple(name for name in names if name not in used),
    )


def _distinct_names(value: object, argument: str) -> list[str]:
    """`value`, an argument of `link_types`, as a list, checked to be
    distinct non-empty strings."""
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise TypeError(
            f"link_types: `{argument}` must be a sequence of strings, such as a "
            f"list, not {type(value).__name__}."
        )
    checked: list[str] = []
    seen: set[str] = set()
    for name in value:
        if not isinstance(name, str):
            raise TypeError(
                f"link_types: `{argument}` holds {name!r}; names must be strings."
            )
        if not name:
            raise ValueError(
                f"link_types: `{argument}` holds an empty name; names must be "
                "non-empty strings."
            )
        if name in seen:
            raise ValueError(f"link_types: `{argument}` holds {name!r} twice.")
        seen.add(name)
        checked.append(name)
    return checked


def _require_dialect(dialect: str) -> None:
    """Raise `ValueError` unless `dialect`, an argument of `link_types`, is one
    sqlglot knows. sqlglot reads None and a blank name as its own generic
    dialect, whose folding is no database's, so those are refused here;
    `analyze` never gets this far with any of them (`check_dialect`)."""
    if not dialect or (
        isinstance(dialect, str) and not dialect.split(",", 1)[0].strip()
    ):
        raise ValueError(f"link_types: `dialect` must be a dialect, not {dialect!r}.")
    Dialect.get_or_raise(dialect)


def _same_column(
    label: str,
    first: str,
    second: str,
    resolved: str,
    dialect: str,
    quoting_helps: bool,
) -> InvalidSchemasError:
    """Two `types` names of which only one could apply. `quoting_helps` when
    their quoted readings differ, so that writing the one meant as a quoted
    column in double quotes would tell them apart."""
    return InvalidSchemasError(
        f"mock table {label!r}: `types` names {first!r} and {second!r} are the "
        f"same column in {dialect}, {resolved!r}; keep only one of them"
        + (
            ", or write the one that names a quoted column in double quotes."
            if quoting_helps
            else "."
        )
    )
