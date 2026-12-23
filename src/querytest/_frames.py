"""pandas and polars DataFrames as rows, recognised without importing either.

Anyone who passes a DataFrame already has its library installed, so querytest
never imports pandas, polars or numpy: it knows a frame by the module its
class comes from, and asks the frame itself for its rows (#110). numpy and
pandas values in rows are known the same way, and made Python values (#91).
"""

from __future__ import annotations

import datetime as dt
import math
import reprlib
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal
from typing import Any

# Makes the exception for a value with no Python equivalent, from the
# message, the column and the value.
Unsupported = Callable[[str, Any, Any], Exception]

# Types whose values are already Python's, skipped without a closer look, so
# that rows of plain values cost little to check. Exact types: a subclass
# such as pandas' Timestamp (a datetime) or numpy's float64 (a float) is not
# skipped.
_PLAIN_TYPES = frozenset(
    {type(None), bool, int, float, str, dt.date, dt.datetime, dt.timedelta, Decimal}
)


class NoPythonValueError(ValueError):
    """A numpy value that querytest cannot take as one value: an array.
    `value` is that value, which may be inside a list or dict cell."""

    def __init__(self, reason: str, value: Any) -> None:
        super().__init__(reason)
        self.value = value


def _root(cls: type) -> str:
    """The top-level package a class comes from: ``"pandas"`` for
    ``pandas.core.frame.DataFrame``."""
    return cls.__module__.partition(".")[0]


def frame_library(obj: object) -> str | None:
    """``"pandas"`` or ``"polars"`` when `obj` is a DataFrame of that library
    (or of a subclass of one, such as geopandas' ``GeoDataFrame``); else None."""
    for cls in type(obj).__mro__:
        if cls.__name__ == "DataFrame" and _root(cls) in ("pandas", "polars"):
            return _root(cls)
    return None


def frame_records(
    obj: Any, label: str, error: Callable[[str], Exception]
) -> tuple[list[dict[Any, Any]], str] | None:
    """The rows of a pandas or polars DataFrame as row dicts, their values as
    the frame gives them, and the frame's library, ``"pandas"`` or
    ``"polars"``; None when `obj` is not one. `label` names it in a message,
    and `error` makes the exception for a pandas frame whose column names
    repeat. `frame_values` converts the values."""
    library = frame_library(obj)
    if library == "polars":
        return obj.to_dicts(), library
    if library != "pandas":
        return None
    repeated = [c for c, n in Counter(obj.columns).items() if n > 1]
    if repeated:
        # to_dict() would keep one of each and drop the rest, with only a
        # warning.
        raise error(
            f"{label} is a DataFrame whose column names repeat: "
            + ", ".join(f"{c!r}" for c in repeated)
            + ". Rename them so each is unique."
        )
    return obj.to_dict("records"), library


def frame_values(
    rows: Sequence[Mapping[Any, Any]],
    library: str | None,
    label: str,
    unsupported: Unsupported,
    *,
    first_row: int = 0,
) -> Sequence[Mapping[Any, Any]]:
    """`rows` with their values as Python values: by a pandas DataFrame's
    rules when `library` is ``"pandas"`` (``NaN`` is None, nanoseconds cut to
    microseconds), as they are for ``"polars"``, whose values are Python's
    already (a float ``NaN`` in a polars frame is a value, not a missing
    one), and by a list of rows' rules when `library` is None. See
    `python_rows` for `label`, `unsupported` and `first_row`."""
    if library == "polars":
        return rows
    return python_rows(
        rows, label, unsupported, missing_nan=library == "pandas", first_row=first_row
    )


def frame_rows(
    obj: Any,
    label: str,
    error: Callable[[str], Exception],
    unsupported: Unsupported | None = None,
    *,
    first_row: int = 0,
) -> Sequence[Mapping[Any, Any]] | None:
    """The rows of a pandas or polars DataFrame as row dicts; None when `obj`
    is not one. `label` names it in a message, and `error` makes the
    exception for a pandas frame whose column names repeat, and, unless
    `unsupported` is given, for an array in a cell (see `python_rows`, which
    also takes `first_row`)."""
    records = frame_records(obj, label, error)
    if records is None:
        return None
    rows, library = records
    return frame_values(
        rows,
        library,
        label,
        unsupported or (lambda message, column, value: error(message)),
        first_row=first_row,
    )


def python_rows(
    rows: Sequence[Mapping[Any, Any]],
    label: str,
    unsupported: Unsupported,
    *,
    missing_nan: bool = False,
    first_row: int = 0,
) -> Sequence[Mapping[Any, Any]]:
    """`rows` with each numpy or pandas value in them as the Python value it
    stands for (see `python_value`), and with `missing_nan` a float ``NaN``
    as None too, as in a pandas DataFrame (see `pandas_value`). `rows`
    itself when no value changes, so rows of plain values are not copied,
    and a row or a list or dict cell that changes is copied, never changed
    in place. `label` names the rows in a message, numbered from
    `first_row`, and `unsupported` makes the exception for an array, from
    the message, the column and the array."""
    convert = pandas_value if missing_nan else python_value
    # A float may be a pandas missing value, NaN.
    plain = _PLAIN_TYPES - {float} if missing_nan else _PLAIN_TYPES
    out: list[Mapping[Any, Any]] | None = None
    for i, row in enumerate(rows):
        new: dict[Any, Any] | None = None
        for column, value in row.items():
            if type(value) in plain:
                continue
            try:
                converted = convert(value)
            except NoPythonValueError as e:
                inside = (
                    "" if e.value is value else f", with {reprlib.repr(e.value)} in it"
                )
                raise unsupported(
                    f"{label} row {first_row + i} column {column!r} holds "
                    f"{reprlib.repr(value)}{inside}: {e}",
                    column,
                    e.value,
                ) from e
            if converted is not value:
                if new is None:
                    new = dict(row)
                new[column] = converted
        if new is not None:
            if out is None:
                out = list(rows)
            out[i] = new
    return rows if out is None else out


def pandas_value(value: Any) -> Any:
    """A value from a pandas DataFrame as the plain Python value it stands
    for: pandas' missing values (``NaN``, ``NaT``, ``pd.NA``) as None, and
    any other value as `python_value` makes it, with a datetime or duration
    finer than a microsecond cut to one, as #110 made them."""
    value = python_value(value, to_microseconds=True)
    if isinstance(value, float) and math.isnan(value):
        # pandas marks a missing value in a float or string column with NaN.
        return None
    return value


def python_value(value: Any, *, to_microseconds: bool = False) -> Any:
    """A numpy or pandas value as the plain Python value it stands for, when
    there is one that means the same: a numpy number, bool or string as
    Python's, ``NaT`` and ``pd.NA`` as None, and a numpy or pandas datetime
    or duration as a ``date``, ``datetime`` or ``timedelta``, in a list,
    tuple or dict too. Any other value is returned as it is, so under a type
    given for its column it is written as its own text, as before #91: a
    float ``NaN``, a datetime in nanoseconds (unless `to_microseconds`, which
    cuts it to microseconds), a ``datetime64`` in months or beyond the year
    9999, a structured numpy scalar.

    Raises `NoPythonValueError` for a numpy array of one or more
    dimensions, which never worked: as text it is ``[1 2]``."""
    cls = type(value)
    if cls in _PLAIN_TYPES:
        return value
    root = _root(cls)
    if root == "numpy":
        return _numpy_value(value, to_microseconds)
    if root == "pandas":
        # NaT is also a datetime, so this comes before to_pydatetime().
        if cls.__name__ in ("NaTType", "NAType"):
            return None
        if hasattr(value, "to_pydatetime"):  # Timestamp
            if value.nanosecond:
                if not to_microseconds:
                    return value
                # to_pydatetime() would cut them too, with a UserWarning.
                value = value.replace(nanosecond=0)
            return value.to_pydatetime()
        if hasattr(value, "to_pytimedelta"):  # Timedelta
            if value.nanoseconds and not to_microseconds:
                return value
            return value.to_pytimedelta()
        return value
    if isinstance(value, (list, tuple)):
        if all(type(v) in _PLAIN_TYPES for v in value):
            return value
        items = [python_value(v, to_microseconds=to_microseconds) for v in value]
        if all(new is old for new, old in zip(items, value)):
            return value
        return items if isinstance(value, list) else tuple(items)
    if isinstance(value, dict):
        if all(type(v) in _PLAIN_TYPES for v in value.values()):
            return value
        fields = {
            k: python_value(v, to_microseconds=to_microseconds)
            for k, v in value.items()
        }
        if all(fields[k] is v for k, v in value.items()):
            return value
        return fields
    return value


# numpy units finer than a microsecond, in which .item() gives a count of the
# unit instead of a datetime or timedelta.
_FINE_UNITS = ("ns", "ps", "fs", "as")
# The units in which .item() gives a value that means the same: a date for
# days, a datetime for hours to microseconds, a timedelta for weeks to
# microseconds. A datetime64 in weeks, months or years is a span that .item()
# would make its first day.
_EXACT_UNITS = {
    "datetime64": ("D", "h", "m", "s", "ms", "us"),
    "timedelta64": ("W", "D", "h", "m", "s", "ms", "us"),
}


def _numpy_value(value: Any, to_microseconds: bool) -> Any:
    """A numpy scalar as its Python equivalent (see `python_value`)."""
    cls = type(value)
    names = {c.__name__ for c in cls.__mro__ if _root(c) == "numpy"}
    if "generic" not in names:
        if "ndarray" in names and value.ndim:
            what = "array" if cls.__name__ == "ndarray" else f"array ({cls.__name__})"
            raise NoPythonValueError(
                f"a numpy {what}, not one value. Convert it first: `.tolist()` "
                "makes it a list.",
                value,
            )
        return value  # a 0-d array, np.ma.masked, a dtype: as before #91
    # timedelta64 is also an integer, so this comes first.
    for name in ("datetime64", "timedelta64"):
        if name in names:
            return _numpy_time(value, name, to_microseconds)
    # numpy 2 names its bool scalar `bool`; numpy 1 names it `bool_`.
    if names & {"bool", "bool_", "integer", "str_", "bytes_"}:
        return value.item()
    if "floating" in names:
        if isinstance(value, float):  # float64, a Python float already
            return float(value)
        if cls.__name__ in ("float16", "float32"):
            # The shortest decimal that is this value, as written: .item()
            # would make np.float32(1.1) 1.100000023841858.
            return float(str(value))
    return value  # a longdouble, a complex, a structured void: as before #91


def _numpy_time(value: Any, name: str, to_microseconds: bool) -> Any:
    """A numpy ``datetime64`` or ``timedelta64`` as a ``date``,
    ``datetime`` or ``timedelta`` when one means the same, else `value`."""
    if value.item() is None:  # NaT, in any unit
        return None
    unit = str(value.dtype).partition("[")[2].rstrip("]")
    if unit in _FINE_UNITS:
        micro = value.astype(f"{name}[us]")
        if micro != value and not to_microseconds:
            return value
        value, unit = micro, "us"
    if unit not in _EXACT_UNITS[name]:
        return value
    item = value.item()
    # An int when Python's types cannot hold it: beyond the year 9999.
    return value if isinstance(item, int) else item
