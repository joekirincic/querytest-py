"""pandas and polars DataFrames as rows, recognised without importing either.

Anyone who passes a DataFrame already has its library installed, so querytest
never imports pandas, polars or numpy: it knows a frame by the module its
class comes from, and asks the frame itself for its rows (#110). numpy and
pandas values in rows are known the same way, and made Python values (#91).
"""

from __future__ import annotations

import math
import reprlib
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from typing import Any

# Makes the exception for a value with no Python equivalent, from the
# message, the column and the value.
Unsupported = Callable[[str, Any, Any], Exception]

# Types whose values are already Python's, skipped without a closer look, so
# that rows of plain values cost little to check.
_PLAIN_TYPES = frozenset({type(None), bool, int, str})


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


def frame_rows(
    obj: Any,
    label: str,
    error: Callable[[str], Exception],
    unsupported: Unsupported | None = None,
) -> Sequence[Mapping[Any, Any]] | None:
    """The rows of a pandas or polars DataFrame as row dicts; None when `obj`
    is not one. `label` names it in a message, and `error` makes the
    exception for a pandas frame whose column names repeat, and, unless
    `unsupported` is given, for a value with no Python equivalent (see
    `python_rows`)."""
    library = frame_library(obj)
    if library == "polars":
        # polars gives Python values already, None for a null. A float NaN
        # in a polars frame is a value, not a missing one, so it stays.
        return obj.to_dicts()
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
    records = obj.to_dict("records")
    return python_rows(
        records,
        label,
        unsupported or (lambda message, column, value: error(message)),
        missing_nan=True,
    )


def python_rows(
    rows: Sequence[Mapping[Any, Any]],
    label: str,
    unsupported: Unsupported,
    *,
    missing_nan: bool = False,
) -> Sequence[Mapping[Any, Any]]:
    """`rows` with each numpy or pandas value in them as the Python value it
    stands for (see `python_value`), and with `missing_nan` a float ``NaN``
    as None too, as in a pandas DataFrame (see `pandas_value`). `rows`
    itself when no value changes, so rows of plain values are not copied.
    `label` names the rows in a message, and `unsupported` makes the
    exception for a value with no Python equivalent."""
    convert = pandas_value if missing_nan else python_value
    # A float may be a pandas missing value, NaN.
    plain = _PLAIN_TYPES if missing_nan else _PLAIN_TYPES | {float}
    out: list[Mapping[Any, Any]] | None = None
    for i, row in enumerate(rows):
        new: dict[Any, Any] | None = None
        for column, value in row.items():
            if type(value) in plain:
                continue
            try:
                converted = convert(value)
            except ValueError as e:
                raise unsupported(
                    f"{label} row {i} column {column!r} holds "
                    f"{reprlib.repr(value)}, {e}",
                    column,
                    value,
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
    any other value as `python_value` makes it."""
    value = python_value(value)
    if isinstance(value, float) and math.isnan(value):
        # pandas marks a missing value in a float or string column with NaN.
        return None
    return value


def python_value(value: Any) -> Any:
    """A numpy or pandas value as the plain Python value it stands for: a
    numpy scalar as its Python equivalent, ``NaT`` and ``pd.NA`` as None,
    and a pandas ``Timestamp`` or ``Timedelta`` as a ``datetime`` or
    ``timedelta``, in a list, tuple or dict too. Any other value is returned
    as it is: a float ``NaN`` is a value, and stays ``NaN``.

    Raises ValueError, whose message completes a sentence about the value,
    for a numpy value that stands for no single Python value: an array, or
    a ``datetime64`` or ``timedelta64`` that Python's types cannot hold."""
    cls = type(value)
    root = _root(cls)
    if root == "numpy":
        return _numpy_value(value)
    if root == "pandas":
        # NaT is also a datetime, so this comes before to_pydatetime().
        if cls.__name__ in ("NaTType", "NAType"):
            return None
        if hasattr(value, "to_pydatetime"):  # Timestamp
            return value.to_pydatetime()
        if hasattr(value, "to_pytimedelta"):  # Timedelta
            return value.to_pytimedelta()
        return value
    if isinstance(value, (list, tuple)):
        items = [python_value(v) for v in value]
        if all(new is old for new, old in zip(items, value)):
            return value
        return items if isinstance(value, list) else tuple(items)
    if isinstance(value, dict):
        fields = {k: python_value(v) for k, v in value.items()}
        if all(fields[k] is v for k, v in value.items()):
            return value
        return fields
    return value


# numpy units finer than a microsecond, for which .item() gives a count of
# the unit instead of a datetime or timedelta.
_FINE_UNITS = ("ns", "ps", "fs", "as")


def _numpy_value(value: Any) -> Any:
    """A numpy scalar as its Python equivalent, by numpy's own ``.item()``:
    ``datetime64[D]`` is a ``date`` and ``datetime64[ns]`` a ``datetime``,
    and ``NaT`` is None."""
    cls = type(value)
    if not any(c.__name__ == "generic" and _root(c) == "numpy" for c in cls.__mro__):
        raise ValueError(
            f"a numpy {cls.__name__}, which is not a single value. Convert it "
            "first: `.tolist()` makes an array a list."
        )
    name = cls.__name__
    if name not in ("datetime64", "timedelta64"):
        return value.item()
    if str(value.dtype).partition("[")[2].rstrip("]") in _FINE_UNITS:
        # At microseconds, .item() is a datetime or timedelta (None for NaT).
        value = value.astype(f"{name}[us]")
    item = value.item()
    if isinstance(item, int):
        # Out of datetime's range, or a timedelta in months or years.
        raise ValueError(
            f"a numpy {name} that Python's datetime and timedelta cannot "
            "hold. Convert it first."
        )
    return item
