"""What `run_mocked` raises when the database rejects the rewritten query: an
`ExecutionError` carrying the SQL, with mock CTE names translated back to table
names and hints where querytest can be sure. The rules and wording are the R
package's (`querytest_execution_error`).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from .errors import ExecutionError

_MOCK_TOKEN = re.compile(r"__qt_mock__[A-Za-z0-9_]+")


@dataclass
class ExecutionInfo:
    # Each mocked table (normalized name) -> its mock's column names.
    mock_columns: Mapping[str, Sequence[str]]
    passthrough: Sequence[str]
    source_dialect: str
    target_dialect: str


def _mock_cte_base(name: str) -> str:
    return "__qt_mock__" + re.sub(r"[^A-Za-z0-9_]", "_", name.replace(".", "__"))


def translate_mock_names(message: str, mocked: Sequence[str]) -> str:
    """Replace each mock CTE name in `message` with the mocked table it
    belongs to. A name that matches no mocked table, or more than one, is
    decoded by the naming rule (``__`` back to ``.``)."""
    bases = {name: _mock_cte_base(name) for name in mocked}
    found: set[str] = {str(t) for t in _MOCK_TOKEN.findall(message)}
    tokens: list[str] = sorted(found, key=lambda t: len(t), reverse=True)
    for token in tokens:
        hits = [n for n, b in bases.items() if b == token]
        if len(hits) != 1:
            stem = re.sub(r"_[0-9]+$", "", token)
            hits = [n for n, b in bases.items() if b == stem]
        name = (
            hits[0]
            if len(hits) == 1
            else token[len("__qt_mock__") :].replace("__", ".")
        )
        message = re.sub(re.escape(token) + r"(?![A-Za-z0-9_])", name, message)
    return message


def _ticked(names: Sequence[str]) -> str:
    return ", ".join(f"`{n}`" for n in names)


def _missing_column(column: str, info: ExecutionInfo) -> str | None:
    cols = info.mock_columns
    if not cols or any(
        column.lower() in (c.lower() for c in mock) for mock in cols.values()
    ):
        return None
    mocked = "; ".join(f"`{t}` ({_ticked(c)})" for t, c in cols.items())
    return (
        f"No mock has a column `{column}`. If the query reads it from a mocked "
        f"table, add it to that mock. Mocked: {mocked}."
    )


def _unknown_function(function: str, info: ExecutionInfo) -> str | None:
    return (
        f"`{function}` is not a function in the database that ran the query, "
        f'which received it as "{info.target_dialect}" SQL. Is `sql` really '
        f'written in "{info.source_dialect}"? If not, set `source_dialect` to '
        "the dialect it is written in."
    )


def _missing_table(table: str, info: ExecutionInfo) -> str | None:
    passthrough = [p.lower() for p in info.passthrough]
    t = table.lower()
    if t not in passthrough and t not in [p.rsplit(".", 1)[-1] for p in passthrough]:
        return None
    return (
        f"`{table}` is a passthrough table (no mock matched it), so it was read "
        "from `connection`, which has no such table. Mock it, or check its name."
    )


def _conversion(_match: str, info: ExecutionInfo) -> str | None:
    return (
        "A value could not be converted to another type. If it is a mock value, "
        "check that it can be cast to its column's type (from the mock's "
        "`types`, or inferred from its Python value)."
    )


# Each hint: the error-message patterns it answers (DuckDB's, Postgres's and
# SQLite's wording), and a function of the captured name that returns the
# hint, or None when querytest can't be sure. A wrong hint is worse than none.
_HINTS: list[tuple[list[str], Callable[[str, ExecutionInfo], str | None]]] = [
    (
        [
            r'Referenced column "([^"]+)" not found',
            r'does not have a column named "([^"]+)"',
            r'column "([^"]+)" does not exist',
            r"column [A-Za-z0-9_]+\.([A-Za-z0-9_]+) does not exist",
            r"no such column: (?:[A-Za-z0-9_]+\.)?([A-Za-z0-9_]+)",
        ],
        _missing_column,
    ),
    (
        [
            r'Function with name "?([A-Za-z0-9_.]+)"? does not exist',
            r"function ([A-Za-z0-9_.]+)\(.*\) does not exist",
            r"no such function: ([A-Za-z0-9_.]+)",
        ],
        _unknown_function,
    ),
    (
        [
            r'Table with name "?([A-Za-z0-9_.]+)"? does not exist',
            r'relation "([^"]+)" does not exist',
            r"no such table: ([A-Za-z0-9_.]+)",
        ],
        _missing_table,
    ),
    (["Conversion Error", "invalid input syntax for type"], _conversion),
]


def hints(message: str, info: ExecutionInfo) -> tuple[str, ...]:
    out: list[str] = []
    for patterns, hint in _HINTS:
        for pattern in patterns:
            m = re.search(pattern, message)
            if m:
                h = hint(m.group(1) if m.groups() else m.group(0), info)
                if h is not None:
                    out.append(h)
                break
    return tuple(out)


def execution_error(
    parent: BaseException, sql: str, info: ExecutionInfo
) -> ExecutionError:
    message = translate_mock_names(str(parent), list(info.mock_columns))
    found = hints(message, info)
    error = ExecutionError(
        "The database could not run the rewritten query:\n"
        + message
        + "".join(f"\nHint: {h}" for h in found)
        + "\nThe rewritten SQL is in the error's `sql` attribute.",
        sql=sql,
        hint=found,
    )
    error.add_note("The rewritten SQL:\n" + sql)
    return error
