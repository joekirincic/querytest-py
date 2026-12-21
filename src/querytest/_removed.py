"""The `schemas` argument, removed in favour of `mock_table` (#109).

There is no compatibility form: a call that still passes `schemas` raises
`InvalidArgumentError` saying what to write instead, where Python's own
`TypeError` would only say the argument is unexpected.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Mapping

from .errors import InvalidArgumentError

_EXAMPLE = (
    "Write `mocks={'orders': mock_table(rows, types={'amount': "
    "'DECIMAL(12, 2)'})}` where you wrote `mocks={'orders': rows}, "
    "schemas={'orders': {'amount': 'DECIMAL(12, 2)'}}`, importing mock_table "
    "from querytest."
)


def schemas_removed(
    function: str, schemas: object, mocks: object
) -> InvalidArgumentError:
    """The error for `schemas` given to `function`: what to write instead,
    naming the tables of `schemas` that are also keys of `mocks`."""
    tables: list[str] = []
    if isinstance(schemas, Mapping) and isinstance(mocks, Mapping):
        tables = [repr(k) for k in schemas if k in mocks]
    here = ""
    if tables:
        shown = ", ".join(tables[:5]) + (
            f" and {len(tables) - 5} more" if len(tables) > 5 else ""
        )
        it = "it" if len(tables) == 1 else "each"
        here = (
            f" Here, that is the mock of {shown}: wrap {it} in mock_table, with "
            "its `schemas` entry as `types`."
        )
    return InvalidArgumentError(
        f"{function}() no longer takes `schemas`: a table's column types now go "
        "with its mock, as `mock_table(rows, types=...)`. "
        + _EXAMPLE
        + here
        + " A dict of types for many tables is looked up per mock: "
        "`mock_table(rows, types=registry['orders'])`.",
        argument="schemas",
    )


# Where `schemas` was a positional parameter, its position (counting from 0):
# `analyze(sql, mocks, source_dialect, schemas)`. Elsewhere it was
# keyword-only, and an extra positional argument is Python's own TypeError.
_POSITION = {"analyze": 3}


def no_schemas[**P, R](fn: Callable[P, R]) -> Callable[P, R]:
    """Make `fn` raise `schemas_removed` when called with `schemas`."""
    name = getattr(fn, "__name__", "")
    position = _POSITION.get(name)

    @functools.wraps(fn)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        __tracebackhide__ = True  # pytest: show the caller's line
        if "schemas" in kwargs:
            schemas = kwargs["schemas"]
        elif position is not None and len(args) > position:
            schemas = args[position]
        else:
            return fn(*args, **kwargs)
        mocks = args[1] if len(args) > 1 else kwargs.get("mocks")
        raise schemas_removed(name, schemas, mocks)

    return wrapper
