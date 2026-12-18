"""Checks on the shape of what callers pass, so malformed input raises one of
querytest's own errors instead of whatever Python or sqlglot trips over first.

The classes follow the R package's: `InvalidArgumentError` for a wrong type or
an unknown dialect name (with the R package's suggestions), `InvalidMocksError`
and `InvalidSchemasError` for containers of the wrong shape, and
`MockShapeError` for a mock's column names.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Mapping, Sequence
from typing import Any

import sqlglot.dialects
from sqlglot.dialects.dialect import Dialect

from ._suggest import edit_distance
from .errors import (
    InvalidArgumentError,
    InvalidMocksError,
    InvalidSchemasError,
    MockShapeError,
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


def check_mocks(mocks: object) -> None:
    """`mocks` is a mapping of table name to a sequence (not a string) of row
    mappings, each keyed by column name. Keys are checked later, as table
    names (`MockKeyError`)."""
    if not isinstance(mocks, Mapping):
        hint = ""
        if isinstance(mocks, (list, tuple)) and mocks and isinstance(mocks[0], Mapping):
            hint = ' Key the rows by table name: `{"<table name>": rows}`.'
        elif isinstance(mocks, str):
            hint = " Did you swap `sql` and `mocks`?"
        raise InvalidMocksError(
            "`mocks` must be a dict mapping each table name to a list of row "
            f"dicts, not {_describe(mocks)}.{hint}"
        )
    for key, rows in mocks.items():
        if isinstance(rows, (str, bytes)) or not isinstance(rows, Sequence):
            hint = " Wrap it in a list: `[{...}]`." if isinstance(rows, Mapping) else ""
            if isinstance(rows, getattr(sys.modules.get("pandas"), "DataFrame", ())):
                hint = ' Convert it with df.to_dict("records").'
            raise InvalidMocksError(
                f"mock table {key!r} must be a list of row dicts, not "
                f"{_describe(rows)}.{hint}"
            )
        for i, row in enumerate(rows):
            if not isinstance(row, Mapping):
                raise InvalidMocksError(
                    f"mock table {key!r} row {i} must be a dict of column "
                    f"values, not {_describe(row)}."
                )
            for column in row:
                if not isinstance(column, str) or not column:
                    raise MockShapeError(
                        f"mock table {key!r} row {i} has the column name "
                        f"{column!r}; column names must be non-empty strings."
                    )


def normalize_scalars(
    rows: Sequence[Mapping[str, Any]],
) -> Sequence[Mapping[str, Any]]:
    """Normalize optional scalar types once for inference and rendering."""
    pd = sys.modules.get("pandas")
    np = sys.modules.get("numpy")
    if pd is None and np is None:
        return rows
    nat = getattr(pd, "NaT", None)
    na = getattr(pd, "NA", None)
    scalar = getattr(np, "generic", ())
    result = None
    for i, row in enumerate(rows):
        changed = None
        for key, value in row.items():
            if value is None:
                continue
            if value is nat or value is na:
                cell = None
            elif isinstance(value, scalar):
                cell = value.item()
                # Sub-microsecond timestamps have no Python equivalent. Don't
                # mistake their raw tick count for an integer column.
                if value.dtype.kind in "mM" and isinstance(cell, int):
                    continue
            else:
                continue
            if changed is None:
                changed = dict(row)
            changed[key] = cell
        if changed is not None:
            if result is None:
                result = list(rows)
            result[i] = changed
    return rows if result is None else result


def check_schemas(schemas: object) -> None:
    """`schemas` is None or a mapping of table name to column types. Each
    table's own entry is checked as it is resolved (`SchemaTypeError`)."""
    if schemas is None or isinstance(schemas, Mapping):
        return
    raise InvalidSchemasError(
        "`schemas` must be a dict mapping each table name to a dict of column "
        "types, e.g. {'orders': {'id': 'INT', 'placed': 'DATE'}}, not "
        f"{_describe(schemas)}."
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
