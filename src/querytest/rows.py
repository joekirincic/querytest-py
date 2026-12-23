"""`Rows`: the result of `run_mocked` and `assert_query_result` (#110).

A list of row dicts, so code written for ``list[dict]`` keeps working, that
also carries the column names and converts to a pandas or polars DataFrame.
Neither library is imported until a conversion is asked for.
"""

from __future__ import annotations

import importlib
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any, SupportsIndex, overload

from ._suggest import describe_with_suggestions, near_names
from .errors import InvalidArgumentError

if TYPE_CHECKING:  # type hints only; nothing is imported at run time
    import pandas as pd
    import polars as pl


def _need(library: str, method: str) -> Any:
    """Import `library` for `method`, or say how to install it."""
    try:
        return importlib.import_module(library)
    except ModuleNotFoundError as e:
        if e.name != library:
            raise
        raise ModuleNotFoundError(
            f"Rows.{method}() needs {library}, which is not installed. Install "
            f"it with `pip install {library}` (or `uv add {library}`).",
            name=library,
        ) from e


# The range of pandas' Int64 and UInt64.
_INT64 = range(-(2**63), 2**63)
_UINT64 = range(2**64)


def _pandas_default(values: list[Any]) -> str | None:
    """The pandas dtype for a column with no type in `dtypes`: None to let
    pandas infer it, except for integers with a None among them, which
    pandas would make float64, rounding any beyond 2**53. Those are
    ``Int64``, or ``UInt64`` beyond it, or Python ints in an ``object``
    column beyond both."""
    ints = [v for v in values if v is not None]
    if not ints or len(ints) == len(values) or any(type(v) is not int for v in ints):
        return None
    if all(v in _INT64 for v in ints):
        return "Int64"
    if all(v in _UINT64 for v in ints):
        return "UInt64"
    return "object"


def _dtype_error(
    pandas: Any, column: str, dtype: Any, values: list[Any], error: Exception
) -> InvalidArgumentError:
    """The error for a `dtypes` entry pandas can't build `column` with,
    naming the column and keeping pandas' own message. When the column holds
    a None and the type takes the other values, the None is the cause: say
    to use pandas' nullable form of the type."""
    message = (
        f"`dtypes` gives column {column!r} the type {dtype!r}, which pandas "
        f"could not build it with: {type(error).__name__}: {error}"
    )
    if None in values:
        try:
            pandas.Series([v for v in values if v is not None], dtype=dtype)
        except Exception:
            pass
        else:
            row = values.index(None)
            message = (
                f"`dtypes` gives column {column!r} the type {dtype!r}, which "
                f"has no missing value, but the column holds a NULL (row "
                f"{row}). Use pandas' nullable form of the type, such as "
                f'"Int64" for "int64".'
            )
    return InvalidArgumentError(message, argument="dtypes")


class Rows(list[dict[str, Any]]):
    """Query result: a list of row dicts that also knows its column names.

    `columns` is fixed when the result is created. The list itself can still
    be changed, and `columns` is not updated if you add, remove or edit rows;
    `to_pandas` and `to_polars` raise `InvalidArgumentError` for a row whose
    keys are not `columns`, rather than drop or blank its values.

    `run_mocked` and `assert_query_result` return one. It is a ``list``, and
    compares equal to a plain list of the same dicts, so
    ``rows == [{"id": 1}]`` and code written for ``list[dict]`` keep working.
    Indexing gives a row, a plain ``dict``; slicing gives a `Rows` with the
    same columns, as do `copy`, ``copy.copy`` and pickling. Operations that
    build a new list return a plain ``list`` without the columns, as they do
    for any ``list`` subclass: ``rows + other``, ``sorted(rows)`` and list
    comprehensions.

    `to_pandas` and `to_polars` convert it to a DataFrame, importing pandas
    or polars only when called; querytest depends on neither.

    Parameters
    ----------
    rows
        The rows, each a dict mapping column names to values.
    columns
        The column names, in order. Left out, the keys of the first row, or
        no columns when there are no rows.

    Examples
    --------
    >>> from querytest import run_mocked
    >>> rows = run_mocked(
    ...     "SELECT id, amount FROM orders WHERE amount > 100",
    ...     {"orders": [{"id": 1, "amount": 25}]},
    ...     "postgres",
    ... )
    >>> rows
    []
    >>> rows.columns
    ('id', 'amount')
    """

    __slots__ = ("columns",)

    columns: tuple[str, ...]
    """The column names, in the order the query returns them, also when there
    are no rows. They are unique: `run_mocked` raises `InvalidArgumentError`
    for a query that returns two columns of the same name, which a row dict
    could not both hold."""

    def __init__(
        self,
        rows: Iterable[dict[str, Any]] = (),
        columns: Iterable[str] | None = None,
    ) -> None:
        super().__init__(rows)
        if columns is None:
            columns = self[0].keys() if self else ()
        self.columns = tuple(columns)

    @overload
    def __getitem__(self, index: SupportsIndex) -> dict[str, Any]: ...

    @overload
    def __getitem__(self, index: slice) -> Rows: ...

    def __getitem__(self, index: SupportsIndex | slice) -> dict[str, Any] | Rows:
        # A slice is still a result: keep the column names. One row is a dict.
        if isinstance(index, slice):
            return Rows(super().__getitem__(index), self.columns)
        return super().__getitem__(index)

    def __reduce__(self) -> tuple[type[Rows], tuple[list[dict[str, Any]], tuple]]:
        # For pickle and copy.copy: rebuild with the columns, which a list
        # subclass's default reduction would leave out of the protocol-0 and
        # protocol-1 pickles.
        return (Rows, (list(self), self.columns))

    def copy(self) -> Rows:
        """A shallow copy that keeps the columns.

        Returns
        -------
        Rows
            The same row dicts, in a new list, with the same `columns`.
        """
        return Rows(self, self.columns)

    def to_pandas(self, dtypes: Mapping[str, Any] | None = None) -> pd.DataFrame:
        """The rows as a pandas DataFrame, with one column for each of `columns`.

        Imports pandas, which querytest does not depend on. A column's type is
        inferred from its values, so with no rows, or only ``None`` in a
        column, it is ``object``; name the types you need in `dtypes`.

        An integer column with a ``NULL`` is pandas' nullable ``Int64``,
        where pandas would make it ``float64`` and round integers beyond
        2**53. Values beyond ``Int64`` are ``UInt64`` when none is negative,
        and else stay Python ints in an ``object`` column.

        ``DECIMAL`` and ``NUMERIC`` values arrive as Python ``Decimal``
        objects, which pandas keeps exact in an ``object`` column. That is
        slower than a numeric column, which does not matter for the few rows
        of a mocked query. For floats, pass ``dtypes={"amount": "float64"}``.

        Parameters
        ----------
        dtypes
            Types for some or all of the columns, each a column name mapped to
            a pandas dtype, such as ``"Int64"``, ``"float64"`` or
            ``"datetime64[ns]"``. Each column is built from the row values
            with its type, as ``pd.Series(values, dtype=...)`` builds it, so
            an integer is not made a float on the way. For an integer column
            that may hold a ``NULL``, use the nullable ``"Int64"``: numpy's
            ``"int64"`` has no missing value, and raises for one. The same
            goes for a boolean column and ``"boolean"``, except that numpy's
            ``"bool"`` does not raise: pandas makes the ``NULL`` ``False``.
            A type with a time zone, such as
            ``"datetime64[us, America/New_York]"``, for a naive ``TIMESTAMP``
            column reads each value as a wall-clock time in that zone (12:00
            becomes 12:00 New York time); polars reads it as UTC instead.
            Columns left out are inferred from their values.

        Returns
        -------
        pandas.DataFrame
            One row for each row of the result.

        Raises
        ------
        InvalidArgumentError
            If `dtypes` names a column the result does not have; the message
            suggests the column probably meant. Also if a row's keys are not
            `columns`, as after a row was changed or added by hand: the
            message names the row and the keys that differ. Also if pandas
            can't build a column with its `dtypes` entry: the message names
            the column and gives pandas' reason, or for a ``NULL`` in a type
            with no missing value, says to use pandas' nullable form.
        ModuleNotFoundError
            If pandas is not installed.

        Examples
        --------
        >>> rows = Rows([{"id": 1, "amount": None}], columns=["id", "amount"])
        >>> rows.to_pandas(dtypes={"amount": "Int64"}).dtypes.to_dict()
        {'id': dtype('int64'), 'amount': Int64Dtype()}
        """
        checked = self._checked(dtypes)
        self._check_keys("to_pandas")
        pandas = _need("pandas", "to_pandas")
        types = dict(checked) if checked else {}
        columns = []
        for column in self.columns:
            values = [row[column] for row in self]
            if column not in types:
                columns.append(pandas.Series(values, dtype=_pandas_default(values)))
                continue
            dtype = types[column]
            try:
                columns.append(pandas.Series(values, dtype=dtype))
            except (TypeError, ValueError, OverflowError) as e:
                raise _dtype_error(pandas, column, dtype, values, e) from e
        # Keyed by position, so that the frame has every column even if two
        # share a name; named after.
        frame = pandas.DataFrame(
            dict(enumerate(columns)), index=pandas.RangeIndex(len(self))
        )
        frame.columns = list(self.columns)
        return frame

    def to_polars(self, dtypes: Mapping[str, Any] | None = None) -> pl.DataFrame:
        """The rows as a polars DataFrame, with one column for each of `columns`.

        Imports polars, which querytest does not depend on. A column's type is
        inferred from all of its values, so with no rows, or only ``None`` in
        a column, it is ``Null``; name the types you need in `dtypes`.
        ``DECIMAL`` and ``NUMERIC`` values become a polars ``Decimal`` column.

        Parameters
        ----------
        dtypes
            Types for some or all of the columns, each a column name mapped to
            a polars type, such as ``pl.Int64``, ``pl.Float64`` or
            ``pl.Datetime``, given to the DataFrame as ``schema_overrides``.
            A type with a time zone, such as ``pl.Datetime("us",
            "America/New_York")``, for a naive ``TIMESTAMP`` column reads each
            value as UTC and shows it in that zone (12:00 becomes 07:00 New
            York time); pandas reads it as a wall-clock time in the zone
            instead. Columns left out are inferred from their values.

        Returns
        -------
        polars.DataFrame
            One row for each row of the result.

        Raises
        ------
        InvalidArgumentError
            If `dtypes` names a column the result does not have; the message
            suggests the column probably meant. Also if a row's keys are not
            `columns`, as after a row was changed or added by hand: the
            message names the row and the keys that differ.
        ModuleNotFoundError
            If polars is not installed.

        Examples
        --------
        >>> import polars as pl
        >>> rows = Rows([], columns=["id", "amount"])
        >>> rows.to_polars(dtypes={"id": pl.Int64}).schema
        Schema({'id': Int64, 'amount': Null})
        """
        checked = self._checked(dtypes)
        self._check_keys("to_polars")
        polars = _need("polars", "to_polars")
        return polars.DataFrame(
            list(self),
            schema=list(self.columns),
            schema_overrides=dict(checked) if checked else None,
            # Every row, not polars' default of the first 100, so a column
            # that starts with NULLs still gets its values' type.
            infer_schema_length=None,
        )

    def _check_keys(self, method: str) -> None:
        """Raise unless every row's keys are `columns`. A DataFrame is built
        from `columns`: pandas and polars would leave out a key that is not
        one, and make a column missing from a row a missing value."""
        expected = set(self.columns)
        for i, row in enumerate(self):
            if not isinstance(row, Mapping):
                raise InvalidArgumentError(
                    f"Rows.{method}() needs every row to be a dict, but row {i} "
                    f"is a {type(row).__name__}."
                )
            keys = set(row.keys())
            if keys == expected:
                continue
            extra = [k for k in row if k not in expected]
            missing = [c for c in self.columns if c not in keys]
            differences = []
            if extra:
                differences.append(
                    ("has the extra key " if len(extra) == 1 else "has extra keys ")
                    + ", ".join(map(repr, extra))
                )
            if missing:
                differences.append("lacks " + ", ".join(map(repr, missing)))
            raise InvalidArgumentError(
                f"Rows.{method}() needs every row to have exactly the columns "
                f"{list(self.columns)}, but row {i} "
                + " and ".join(differences)
                + ". Was a row changed or added by hand? Make its keys the "
                "columns, or build a new result with "
                "`Rows(rows, columns=[...])`."
            )

    def _checked(self, dtypes: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
        """`dtypes`, once every key is one of `columns`. pandas would raise a
        KeyError for an unknown column, and polars would ignore it."""
        if dtypes is None:
            return None
        if not isinstance(dtypes, Mapping):
            raise InvalidArgumentError(
                "`dtypes` must be a dict mapping column names to types, not "
                f"a {type(dtypes).__name__}.",
                argument="dtypes",
            )
        unknown = [c for c in dtypes if c not in self.columns]
        if not unknown:
            return dtypes
        near = {}
        for name in unknown:
            if not isinstance(name, str):
                continue
            # A slip of case first, then a name a few edits away.
            same = [c for c in self.columns if c.lower() == name.lower()]
            found = same or near_names(name, self.columns)
            if found:
                near[name] = tuple(found)
        raise InvalidArgumentError(
            "`dtypes` names "
            + ("a column" if len(unknown) == 1 else "columns")
            + " the result does not have: "
            + ", ".join(describe_with_suggestions(unknown, near))
            + ". Its columns are "
            + (", ".join(f"`{c}`" for c in self.columns) or "none")
            + ".",
            argument="dtypes",
        )
