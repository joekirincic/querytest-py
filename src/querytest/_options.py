"""Project-wide defaults (#46), the Python form of the R package's
``querytest.*`` options: the same four settings, the same precedence (an
argument you pass, then the option, then the built-in default)."""

from __future__ import annotations

from collections.abc import Callable
from types import TracebackType
from typing import Any

from ._suggest import near_names
from ._validate import check_dialect
from .errors import InvalidArgumentError

# The built-in defaults: what an unset option means.
_BUILT_IN: dict[str, Any] = {
    "source_dialect": None,
    "strict": True,
    "strict_translation": False,
    "connection": None,
}

_current: dict[str, Any] = dict(_BUILT_IN)


class Options(dict[str, Any]):
    """The values settings had before a call to `options`, keyed by name.

    Pass it back to `options` to restore them, or use the call as a context
    manager, which restores them on exit.
    """

    def __enter__(self) -> Options:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        options(**self)


def _check(name: str, value: Any) -> None:
    if value is None:
        return  # back to the built-in default
    if name == "source_dialect":
        check_dialect(value, "source_dialect")
    elif name in ("strict", "strict_translation"):
        if not isinstance(value, bool):
            raise InvalidArgumentError(
                f"The `{name}` option must be True, False or None, not {value!r}.",
                argument=name,
            )
    elif name == "connection" and not callable(value):
        raise InvalidArgumentError(
            "The `connection` option must be a function of no arguments that "
            "returns a DuckDB connection, or None, not a "
            f"{type(value).__name__}.",
            argument="connection",
        )


def options(**settings: Any) -> Options:
    """Set project-wide defaults for querytest's arguments.

    An argument you pass always wins; an argument you leave out takes the
    option, and an option you haven't set takes the built-in default. Set
    them once, for example in pytest's ``conftest.py``, instead of passing the
    same arguments on every call. The R package's ``querytest.*`` options
    are the same settings.

    Parameters
    ----------
    **settings
        Any of:

        - ``source_dialect``: the default `source_dialect` of `analyze`,
          `render_mocked` and `run_mocked`. Unset by default, so you must
          pass the argument or set this: querytest never guesses a dialect.
        - ``strict``: the default `strict` of `render_mocked` and
          `run_mocked`. True by default.
        - ``strict_translation``: the default `strict_translation` of
          `run_mocked`. False by default.
        - ``connection``: a function of no arguments that returns a DuckDB
          connection, called for the in-memory database `run_mocked` opens
          when you pass no `connection`. It is called once per call, and the
          connection is closed afterwards. The query is still rendered for
          DuckDB, and every table it reads must still be mocked; to query
          real tables, pass `connection` instead. Unset by default: a fresh
          in-memory DuckDB database whose session time zone is UTC.

        None sets an option back to its built-in default.

    Returns
    -------
    Options
        The values the named settings had before the call (with no
        settings, the values of all of them). Pass it back to restore them,
        ``querytest.options(**previous)``, or use the call as a context
        manager to set the options for a block only.

    Examples
    --------
    >>> import querytest
    >>> previous = querytest.options(source_dialect="postgres", strict=False)
    >>> previous
    {'source_dialect': None, 'strict': True}
    >>> with querytest.options(strict=True):
    ...     querytest.options()["strict"]
    True
    >>> _ = querytest.options(**previous)
    """
    for name, value in settings.items():
        if name not in _BUILT_IN:
            near = near_names(name, _BUILT_IN)
            raise InvalidArgumentError(
                f"querytest has no option `{name}`; its options are "
                + ", ".join(f"`{n}`" for n in _BUILT_IN)
                + "."
                + (
                    " Did you mean " + " or ".join(f"`{n}`" for n in near) + "?"
                    if near
                    else ""
                ),
                argument=name,
            )
        _check(name, value)
    previous = Options((name, _current[name]) for name in (settings or _BUILT_IN))
    for name, value in settings.items():
        _current[name] = _BUILT_IN[name] if value is None else value
    return previous


def resolve_source_dialect(
    source_dialect: Any, argument: str = "source_dialect"
) -> Any:
    """`source_dialect` as given, else the option; it is required."""
    if source_dialect is None:
        source_dialect = _current["source_dialect"]
    if source_dialect is None:
        raise InvalidArgumentError(
            f"`{argument}` is required: pass the dialect the SQL is written in, "
            "or set it once for the project with "
            '`querytest.options(source_dialect="postgres")`.',
            argument=argument,
        )
    return source_dialect


def resolve_flag(name: str, value: bool | None) -> bool:
    """A `strict` or `strict_translation` argument as given, else the option."""
    return _current[name] if value is None else value


def connection_factory() -> Callable[[], Any] | None:
    return _current["connection"]
