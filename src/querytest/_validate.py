"""Checks on the shape of what callers pass, so malformed input raises one of
querytest's own errors instead of whatever Python or sqlglot trips over first.

The classes follow the R package's: `InvalidArgumentError` for a wrong type or
an unknown dialect name (with the R package's suggestions), `InvalidMocksError`
for mocks of the wrong shape, and `MockShapeError` for a mock's column names.
A mock's `types` are checked by `mock_table` (`mocks.py`).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, cast

import sqlglot.dialects
from sqlglot.dialects.dialect import Dialect

from ._frames import frame_records, frame_values
from ._suggest import edit_distance
from .errors import (
    InvalidArgumentError,
    InvalidMocksError,
    MockShapeError,
    UnsupportedColumnError,
)

_ANSI = re.compile(r"\x1b\[[0-9;]*m")

# The docs page listing the dialect names querytest accepts, and the settings
# that may follow a name after a comma.
_DIALECTS_PAGE = "https://joekirincic.github.io/querytest-py/user-guide/dialects.html"
DIALECT_NAMES_URL = f"{_DIALECTS_PAGE}#dialect-names"
DIALECT_SETTINGS_URL = f"{_DIALECTS_PAGE}#settings"

# Names people reach for that sqlglot spells differently. Suggestions only:
# querytest never rewrites the dialect you passed. The R package's list.
_DIALECT_ALIASES = {
    "postgresql": "postgres",
    "pg": "postgres",
    "sqlserver": "tsql",
    "mssql": "tsql",
}


def strip_ansi(text: str) -> str:
    """`text` without terminal colour codes (sqlglot underlines the token it
    stopped at, which shows up raw in CI logs)."""
    return _ANSI.sub("", text)


def _describe(value: object) -> str:
    return "None" if value is None else f"a {type(value).__name__}"


def check_sql(sql: object, mocks: object) -> None:
    if isinstance(sql, str):
        return
    swapped = isinstance(sql, Mapping) and isinstance(mocks, str)
    raise InvalidArgumentError(
        f"`sql` must be a string, not {_describe(sql)}."
        + (" Did you swap `sql` and `mocks`?" if swapped else ""),
        argument="sql",
    )


def columns_hint(value: Mapping[Any, Any]) -> str | None:
    """For a dict given where rows were wanted, whose values are all lists:
    the hint that it is one list per column, which wrapping it in a list
    would not fix. None for any other dict, which is taken for one row."""
    values = list(value.values())
    if not values or not all(isinstance(v, (list, tuple)) for v in values):
        return None
    example = (
        f"`[{dict(zip(value, (v[0] for v in values)))!r}, ...]`"
        if all(values)
        else "`[{...}, {...}]`"
    )
    return (
        " It holds a list of values per column; give one dict per row "
        f"instead, as in {example}."
    )


def read_rows(
    rows: object, label: str
) -> tuple[Sequence[Mapping[str, Any]], str | None]:
    """`rows` as a sequence of row mappings, and the DataFrame library they
    came from, or None. `rows` is a sequence (not a string) of mappings keyed
    by non-empty strings, or a pandas or polars DataFrame. The values are as
    given: `convert_rows` makes them Python values. `label` names the rows in
    a message, such as ``"mock table 'orders'"``."""
    records = frame_records(rows, label, MockShapeError)
    library = None
    if records is not None:
        rows, library = records
    elif isinstance(rows, (str, bytes)) or not isinstance(rows, Sequence):
        hint = ""
        if isinstance(rows, Mapping):
            hint = columns_hint(rows) or " Wrap it in a list: `[{...}]`."
        raise InvalidMocksError(
            f"{label} must be a list of row dicts or a DataFrame, not "
            f"{_describe(rows)}.{hint}"
        )
    checked = cast(Sequence[Mapping[str, Any]], rows)
    for i, row in enumerate(checked):
        if not isinstance(row, Mapping):
            raise InvalidMocksError(
                f"{label} row {i} must be a dict of column values, not "
                f"{_describe(row)}."
            )
        for column in row:
            if not isinstance(column, str) or not column:
                raise MockShapeError(
                    f"{label} row {i} has the column name {column!r}; column "
                    "names must be non-empty strings."
                )
    return checked, library


def convert_rows(
    rows: Sequence[Mapping[str, Any]], library: str | None, label: str
) -> Sequence[Mapping[str, Any]]:
    """`rows`, from `read_rows`, with numpy and pandas values as Python
    values (#91), by a DataFrame's rules when they came from one (`library`):
    pandas' missing values as None. A numpy array in a cell raises
    `UnsupportedColumnError`, naming `label`, the row and the column."""
    return frame_values(rows, library, label, _unsupported_value)


def check_mocks(
    mocks: object,
) -> tuple[dict[Any, Sequence[Mapping[str, Any]]], dict[Any, Mapping[str, Any]]]:
    """`mocks` is a mapping of table name to rows (see `read_rows`) or to a
    `MockTable`. Keys are checked later, as table names (`MockKeyError`).

    Returns the rows of each mock, each DataFrame replaced by its rows, with
    numpy and pandas values, in a DataFrame or a list of rows, as Python
    values (#91), and the `types` of each mock that has any. A `MockTable`'s
    rows were checked when it was made, and are converted here, where the
    mock's key can name them in a message."""
    from .mocks import MockTable  # mocks imports this module

    if not isinstance(mocks, Mapping):
        hint = ""
        if isinstance(mocks, (list, tuple)) and mocks and isinstance(mocks[0], Mapping):
            hint = ' Key the rows by table name: `{"<table name>": rows}`.'
        elif isinstance(mocks, str):
            hint = " Did you swap `sql` and `mocks`?"
        raise InvalidMocksError(
            "`mocks` must be a dict mapping each table name to a list of row "
            f"dicts, a DataFrame or a mock_table(...), not {_describe(mocks)}."
            f"{hint}"
        )
    rows: dict[Any, Sequence[Mapping[str, Any]]] = {}
    types: dict[Any, Mapping[str, Any]] = {}
    for key, value in mocks.items():
        label = f"mock table {key!r}"
        if isinstance(value, MockTable):
            rows[key] = convert_rows(value.rows, value._library, label)
            if value.types:
                types[key] = value.types
        else:
            rows[key] = convert_rows(*read_rows(value, label), label)
    return rows, types


def _unsupported_value(message: str, column: Any, value: Any) -> Exception:
    return UnsupportedColumnError(
        message, column=column, column_class=type(value).__name__
    )


def _dialect_names() -> list[str]:
    # Touch every dialect module so the registry is complete whichever sqlglot
    # loads lazily.
    for name in getattr(sqlglot.dialects, "DIALECTS", ()):
        getattr(sqlglot.dialects, name, None)
    return sorted(name for name in Dialect.classes if name)


def _suggest(name: str, valid: list[str]) -> list[str]:
    """The R package's rule: a known alias or a case slip is the answer, edit
    distance (at most 2, or a third of the name's length) a fallback, nearest
    first, at most three."""
    lowered = name.lower()
    alias = _DIALECT_ALIASES.get(lowered)
    candidates = ([alias] if alias else []) + [n for n in valid if n.lower() == lowered]
    near = list(dict.fromkeys(n for n in candidates if n in valid))
    if near:
        return near
    limit = max(2, len(name) // 3)
    scored = sorted((edit_distance(name, n), n) for n in valid)
    return [n for d, n in scored if d <= limit][:3]


def check_dialect(dialect: Any, argument: str) -> None:
    """Raise `InvalidArgumentError` unless sqlglot accepts `dialect`: a name,
    optionally with settings after a comma (``"duckdb, normalization_strategy =
    case_sensitive"``), or a sqlglot `Dialect` class or instance."""
    if isinstance(dialect, Dialect) or (
        isinstance(dialect, type) and issubclass(dialect, Dialect)
    ):
        return
    if not isinstance(dialect, str):
        raise InvalidArgumentError(
            f'`{argument}` must be a dialect name such as "postgres", not '
            f"{_describe(dialect)}.",
            argument=argument,
            dialect=dialect,
        )
    name = dialect.split(",", 1)[0].strip()
    valid = _dialect_names()
    if name not in valid:
        near = _suggest(name, valid)
        raise InvalidArgumentError(
            f'`{argument}` is "{dialect}", which is not a dialect name querytest '
            "knows."
            + (
                " Did you mean " + " or ".join(f'"{n}"' for n in near) + "?"
                if near
                else ""
            )
            + f" The accepted names are listed at {DIALECT_NAMES_URL}.",
            argument=argument,
            dialect=dialect,
        )
    try:
        Dialect.get_or_raise(dialect)
    except ValueError as e:  # an unknown or malformed setting
        raise InvalidArgumentError(
            f'`{argument}` is "{dialect}": {strip_ansi(str(e))} The settings a '
            f"dialect name takes are listed at {DIALECT_SETTINGS_URL}.",
            argument=argument,
            dialect=dialect,
        ) from e
