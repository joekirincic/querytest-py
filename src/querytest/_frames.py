"""pandas and polars DataFrames as rows, recognised without importing either.

Anyone who passes a DataFrame already has its library installed, so querytest
never imports pandas, polars or numpy: it knows a frame by the module its
class comes from, and asks the frame itself for its rows (#110).
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable
from typing import Any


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
    obj: Any, label: str, error: Callable[[str], Exception]
) -> list[dict[Any, Any]] | None:
    """The rows of a pandas or polars DataFrame as row dicts; None when `obj`
    is not one. `label` names it in a message, and `error` makes the
    exception for a pandas frame whose column names repeat."""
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
    return [{k: pandas_value(v) for k, v in row.items()} for row in records]


def pandas_value(value: Any) -> Any:
    """A value from a pandas DataFrame as the plain Python value it stands
    for: pandas' missing values (``NaN``, ``NaT``, ``pd.NA``) as None, a
    numpy scalar as its Python equivalent, and a pandas ``Timestamp`` or
    ``Timedelta`` as a ``datetime`` or ``timedelta``."""
    if value is None:
        return None
    cls = type(value)
    root = _root(cls)
    if root == "numpy":
        name = cls.__name__
        if name in ("datetime64", "timedelta64"):
            # .item() turns a nanosecond value into an int; at microseconds
            # it is a datetime or timedelta (None for NaT).
            value = value.astype(f"{name}[us]")
        value = value.item()
    elif root == "pandas":
        # NaT is also a datetime, so this comes before to_pydatetime().
        if cls.__name__ in ("NaTType", "NAType"):
            return None
        if hasattr(value, "to_pydatetime"):  # Timestamp
            return value.to_pydatetime()
        if hasattr(value, "to_pytimedelta"):  # Timedelta
            return value.to_pytimedelta()
    if isinstance(value, float) and math.isnan(value):
        # pandas marks a missing value in a float or string column with NaN.
        return None
    return value
