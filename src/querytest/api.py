from __future__ import annotations

import logging
import os
import warnings
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from sqlglot.dialects.dialect import Dialect

from ._engines import engine as _engine
from ._engines import reads_percent as _reads_percent
from ._engines import sql_for_params
from ._execution import ExecutionInfo, execution_error
from ._options import resolve_flag
from ._removed import no_schemas
from ._suggest import describe_mock_suggestions
from .errors import (
    PassthroughError,
    QuerytestError,
    TranslationGapWarning,
    UnfaithfulTranslationError,
    UnmockedTableError,
)
from .execute import connect as _connect
from .execute import run as _run
from .mocks import MockTable
from .plan import RewritePlan, analyze
from .rows import Rows

if TYPE_CHECKING:  # type hints only; querytest never imports either library
    import pandas as pd
    import polars as pl

_log = logging.getLogger("querytest")


def _guard_strict(plan: RewritePlan, strict: bool) -> None:
    """In strict mode, raise if a mock went unused: a mock key that matched no
    table (a dead mock — usually a typo in the mock key), naming the table it
    was probably meant for. Passthrough tables are allowed: leaving real
    tables to resolve against the connection is a supported workflow."""
    if not strict:
        return
    if plan.unused_mocks:
        unused = tuple(sorted(plan.unused_mocks))
        hints = describe_mock_suggestions(plan.suggestions)
        raise UnmockedTableError(
            "strict mode: mock keys that matched no table: "
            + ", ".join(unused)
            + "".join(f"\n{hint}" for hint in hints)
            + "\nWith strict=False, unused mocks are allowed, so a shared "
            "fixture dict can be passed whole.",
            unused=unused,
        )


def _guard_passthrough(plan: RewritePlan, connection: Any | None) -> None:
    """With no `connection`, the query runs on an empty in-memory DuckDB
    database, where a passthrough table can never resolve: refuse before
    running, naming the tables and the mocks probably meant for them."""
    if connection is not None or not plan.passthrough:
        return
    tables = tuple(sorted(plan.passthrough))
    raise PassthroughError(
        "The query reads table(s) with no mock: "
        + ", ".join(f"`{t}`" for t in tables)
        + ". With no `connection` the query runs on an empty in-memory DuckDB "
        "database, so every table must be mocked. Add a mock, or pass a "
        "`connection` where the table exists."
        + "".join(f"\n{hint}" for hint in describe_mock_suggestions(plan.suggestions)),
        passthrough=tables,
    )


def _guard_translation(
    plan: RewritePlan, target_dialect: str, strict_translation: bool
) -> None:
    """In strict-translation mode, raise if translating to `target_dialect`
    left any construct that couldn't be rendered faithfully (e.g. an integer
    division whose operands can't be proven integer)."""
    if not strict_translation:
        return
    gaps = plan.translation_gaps(target_dialect)
    if gaps:
        raise UnfaithfulTranslationError(
            "strict translation: constructs not provably faithful to "
            f"{target_dialect}: " + "; ".join(sorted(gaps))
        )


def _run_target(source_dialect: str, connection: Any | None) -> tuple[str, str | None]:
    """The dialect `run_mocked` renders in, and, when that is a translation,
    where the query runs (for messages); None when nothing is translated.

    A source already in the engine's dialect keeps its own dialect string, so
    its settings (``"duckdb, normalization_strategy = case_sensitive"``)
    still apply. A connection querytest doesn't recognize is taken to speak
    `source_dialect`."""
    engine = _engine(connection)
    if engine is None:
        return source_dialect, None
    dialect, dialect_cls, where = engine
    if isinstance(Dialect.get_or_raise(source_dialect), dialect_cls):
        return source_dialect, None
    return dialect, where


def _warn_translation_gaps(
    plan: RewritePlan, source_dialect: str, target_dialect: str, where: str
) -> None:
    """Say so when the translation run_mocked made left gaps: the caller never
    asked for one."""
    gaps = plan.translation_gaps(target_dialect)
    if not gaps:
        return
    warnings.warn(
        f"run_mocked() runs this query on {where}, so it translated it from "
        f"{source_dialect} to {target_dialect}, and these constructs may not "
        f"keep their {source_dialect} meaning: "
        + "; ".join(sorted(gaps))
        + ". Pass strict_translation=True to raise instead, or "
        f"`connection=` to a {source_dialect} database to run it untranslated.",
        TranslationGapWarning,
        # Attribute the warning to the caller's line, not querytest's.
        skip_file_prefixes=(os.path.dirname(__file__),),
    )


@no_schemas
def render_mocked(
    sql: str,
    mocks: Mapping[
        str, Sequence[Mapping[str, object]] | pd.DataFrame | pl.DataFrame | MockTable
    ],
    source_dialect: str | None = None,
    *,
    strict: bool | None = None,
    select_cte: str | None = None,
    pretty: bool = False,
) -> str:
    """Rewrite `sql`, replacing each mocked table with a CTE built from its rows.

    The rewritten SQL is self-contained: no database state is needed to run
    it. It is rendered in `source_dialect`, because `render_mocked` rewrites
    and does not translate. For the rewritten query in another dialect, use
    ``analyze(...).to_sql(dialect)``, and ``analyze(...).translation_gaps(dialect)``
    for what that translation could not keep faithful.

    Parameters
    ----------
    sql
        One SQL statement, in `source_dialect`.
    mocks
        Rows for each table to replace, keyed by the table's name as the query
        writes it, such as ``"analytics.events"``: a list of rows, each a dict
        mapping column names to Python values, with the same keys in every
        row of one mock; or a pandas or polars DataFrame, whose index is
        left out. A column's type is inferred from its values. To give
        types, wrap the rows in `mock_table`: ``mock_table(rows,
        types={"amount": "NUMERIC(18, 2)"})``. Types are needed for a mock
        with no rows, and for a column whose values can't be written as bare
        literals (see `MissingSchemaError` and `AmbiguousTypeError`).

        A numpy or pandas value is read as the Python value it stands for,
        and ``NaT`` and ``pd.NA`` are ``NULL``, in a `mock_table` too. In a
        list of rows, a value with no exact Python equivalent, such as a
        timestamp with nanoseconds, is kept, and a type given in `mock_table`
        writes it as its own text; a DataFrame cuts nanoseconds to
        microseconds. A numpy array in a cell raises `UnsupportedColumnError`.

        A float ``NaN`` is ``NULL`` only in a pandas DataFrame. In a list of
        rows, such as one from ``df.to_dict("records")``, it stays ``NaN``:
        pass the DataFrame itself, or write ``None``.

        A DataFrame's dtypes are not read: its columns are typed from their
        values, as a list of rows is. So an empty DataFrame needs its types
        in `mock_table`, as an empty list does; a pandas integer column with
        a missing value is ``float64``, so a ``DOUBLE``, unless its dtype is
        the nullable ``Int64``; and a float32 column is read as float64, so
        its ``1.1`` is ``1.100000023841858``, where ``np.float32(1.1)`` in a
        list of rows is ``1.1``.
    source_dialect
        The dialect `sql` is written in: a dialect name such as
        ``"postgres"``, ``"bigquery"`` or ``"snowflake"``, optionally followed
        by settings. The user guide's Dialects page lists the names and
        settings. Left out, the `source_dialect` option (see `options`);
        with neither, `InvalidArgumentError`.
    strict
        Raise `UnmockedTableError` if a mock key matches no table in the
        query, suggesting the table that was probably meant. Left out, the
        `strict` option, which is on unless set; pass ``False`` to allow
        unused mocks.
    select_cte
        Return the rows of this top-level CTE instead of the query's final
        ``SELECT``.
    pretty
        Format the SQL over multiple lines, for reading or snapshot tests.

    Returns
    -------
    str
        The rewritten statement.

    Raises
    ------
    UnmockedTableError
        With `strict`, if a mock key matches no table.
    InvalidArgumentError
        If given `schemas`, which was removed: the message says how to write
        it with `mock_table`.
    UnknownCTEError
        If `select_cte` names no top-level CTE of the query.
    """
    plan = analyze(sql, mocks, source_dialect=source_dialect)
    _guard_strict(plan, resolve_flag("strict", strict))
    return plan.to_sql(select_cte=select_cte, pretty=pretty)


@no_schemas
def run_mocked(
    sql: str,
    mocks: Mapping[
        str, Sequence[Mapping[str, object]] | pd.DataFrame | pl.DataFrame | MockTable
    ],
    source_dialect: str | None = None,
    *,
    strict: bool | None = None,
    strict_translation: bool | None = None,
    select_cte: str | None = None,
    connection: Any | None = None,
    params: Sequence[Any] | Mapping[str, Any] | None = None,
    pretty: bool = False,
) -> Rows:
    """Rewrite `sql` against `mocks`, execute it, and return the result rows.

    Each mocked table becomes a CTE built from its rows, and the
    self-contained statement runs through DB-API on `connection`.

    The query is rendered in the dialect of the database it runs on, worked
    out from `connection`: DuckDB with no `connection` or a DuckDB connection,
    SQLite for a `sqlite3.Connection`. A query in another `source_dialect` is
    translated to that dialect, as far as sqlglot and querytest can translate
    it faithfully, and a `TranslationGapWarning` names any construct that may
    not keep its meaning. Any other connection is taken to speak
    `source_dialect`, and nothing is translated.

    With no `connection`, the query runs on a new in-memory DuckDB database,
    which needs the `querytest[duckdb]` extra; its session time zone is UTC,
    whatever the machine's zone. For another zone, pass your own DuckDB
    connection after running ``SET TimeZone`` on it. A DuckDB connection runs
    the query itself rather than through ``cursor()``, so its session
    settings and TEMP tables apply.

    Parameters
    ----------
    sql
        One SQL statement, in `source_dialect`.
    mocks
        Rows for each table to replace, keyed by the table's name as the query
        writes it, such as ``"analytics.events"``: a list of rows, each a dict
        mapping column names to Python values, with the same keys in every
        row of one mock; or a pandas or polars DataFrame, whose index is
        left out. A column's type is inferred from its values. To give
        types, wrap the rows in `mock_table`: ``mock_table(rows,
        types={"amount": "NUMERIC(18, 2)"})``. Types are needed for a mock
        with no rows, and for a column whose values can't be written as bare
        literals (see `MissingSchemaError` and `AmbiguousTypeError`).

        A numpy or pandas value is read as the Python value it stands for,
        and ``NaT`` and ``pd.NA`` are ``NULL``, in a `mock_table` too. In a
        list of rows, a value with no exact Python equivalent, such as a
        timestamp with nanoseconds, is kept, and a type given in `mock_table`
        writes it as its own text; a DataFrame cuts nanoseconds to
        microseconds. A numpy array in a cell raises `UnsupportedColumnError`.

        A float ``NaN`` is ``NULL`` only in a pandas DataFrame. In a list of
        rows, such as one from ``df.to_dict("records")``, it stays ``NaN``:
        pass the DataFrame itself, or write ``None``.

        A DataFrame's dtypes are not read: its columns are typed from their
        values, as a list of rows is. So an empty DataFrame needs its types
        in `mock_table`, as an empty list does; a pandas integer column with
        a missing value is ``float64``, so a ``DOUBLE``, unless its dtype is
        the nullable ``Int64``; and a float32 column is read as float64, so
        its ``1.1`` is ``1.100000023841858``, where ``np.float32(1.1)`` in a
        list of rows is ``1.1``.
    source_dialect
        The dialect `sql` is written in: a dialect name such as
        ``"postgres"``, ``"bigquery"`` or ``"snowflake"``, optionally followed
        by settings. The user guide's Dialects page lists the names and
        settings. Left out, the `source_dialect` option (see `options`);
        with neither, `InvalidArgumentError`.
    strict
        Raise `UnmockedTableError` if a mock key matches no table in the
        query, suggesting the table that was probably meant. Left out, the
        `strict` option, which is on unless set; pass ``False`` to allow
        unused mocks.
    strict_translation
        Raise `UnfaithfulTranslationError` when translating the query leaves
        gaps, instead of warning with `TranslationGapWarning`. Left out, the
        `strict_translation` option, which is off unless set.
    select_cte
        Return the rows of this top-level CTE instead of the query's final
        ``SELECT``.
    connection
        A DB-API 2.0 connection to run the query on. Tables left unmocked
        are read from its database; with no `connection`, a table with no
        mock raises `PassthroughError`, since the in-memory database is empty.
        That database comes from the `connection` option's factory if one is
        set (see `options`), and is closed when the call returns.
    params
        Values for the query's placeholders, passed to the driver's
        ``execute`` as given: a sequence for positional placeholders (``%s``,
        ``?``, ``$1``) and a mapping for named ones (``%(name)s``, ``:name``).
        When the query is translated, its placeholders are too: on DuckDB
        ``%(name)s`` becomes ``$name`` and ``%s`` becomes ``?``; on SQLite
        ``%(name)s`` becomes ``:name``, ``%s`` becomes ``?`` and ``$1``
        becomes ``?1``, which a sequence binds by number, in whatever order
        the placeholders are written. With ``params``, translating ``%s`` or
        ``%(name)s`` also turns each ``%%`` in the query into ``%``. On any
        other connection the query keeps its placeholders. If that
        connection's driver reads ``%`` as a placeholder (paramstyle
        ``format`` or ``pyformat``, as psycopg does), each ``%`` in a mock
        value is written as ``%%``, which the driver turns back into ``%``.
    pretty
        Format the executed SQL over multiple lines (useful in driver logs).
        The SQL about to run is also logged at DEBUG level on the
        ``querytest`` logger.

    Returns
    -------
    Rows
        One dict per result row, mapping column names to values. `Rows` is a
        ``list``, so it compares equal to a list of dicts; it also holds the
        column names as ``columns``, even when there are no rows, and
        converts to a DataFrame with ``to_pandas()`` or ``to_polars()``.

    Raises
    ------
    UnmockedTableError
        With `strict`, if a mock key matches no table.
    InvalidArgumentError
        If given `schemas`, which was removed: the message says how to write
        it with `mock_table`. Also if the query returns two columns of the
        same name, such as the ``id`` of each table in ``SELECT *`` of a
        join: a row dict would keep only one of them. The message names
        them; alias them with ``AS``.
    PassthroughError
        With no `connection`, if the query reads a table that has no mock.
    UnfaithfulTranslationError
        With `strict_translation`, if the translation leaves gaps.
    UnknownCTEError
        If `select_cte` names no top-level CTE of the query.
    ExecutionError
        If the database rejects the rewritten query. It carries the SQL as
        `sql` and the driver's exception as ``__cause__``.
    ModuleNotFoundError
        With no `connection`, if DuckDB isn't installed.

    Examples
    --------
    A pandas DataFrame as a mock, whose missing value is ``NULL``, and the
    result as a DataFrame:

    >>> import pandas as pd
    >>> from querytest import run_mocked
    >>> events = pd.DataFrame({"user_id": [1, 1, 2], "amount": [10.0, None, 5.0]})
    >>> rows = run_mocked(
    ...     "SELECT user_id, COUNT(amount) AS n FROM events "
    ...     "GROUP BY user_id ORDER BY user_id",
    ...     {"events": events},
    ...     "postgres",
    ... )
    >>> rows
    [{'user_id': 1, 'n': 1}, {'user_id': 2, 'n': 1}]
    >>> rows.columns
    ('user_id', 'n')
    >>> rows.to_pandas()
       user_id  n
    0        1  1
    1        2  1
    """
    sql = sql_for_params(sql, source_dialect, connection, params)
    plan = analyze(sql, mocks, source_dialect=source_dialect)
    source_dialect = plan._source_dialect
    strict_translation = resolve_flag("strict_translation", strict_translation)
    target, where = _run_target(source_dialect, connection)
    _guard_strict(plan, resolve_flag("strict", strict))
    # A driver that reads `%` once it has parameters would misread a `%` in a
    # mock value; double them, and it turns each `%%` back into `%`.
    escape_percent = params is not None and _reads_percent(connection)
    if escape_percent:
        sql_out = plan._render(target, select_cte, pretty, escape_percent=True)[0]
    else:
        sql_out = plan.to_sql(target, select_cte=select_cte, pretty=pretty)
    _guard_translation(plan, target, strict_translation)
    if where is not None and not strict_translation:
        _warn_translation_gaps(plan, source_dialect, target, where)
    _guard_passthrough(plan, connection)
    conn = _connect(connection)
    _log.debug("run_mocked SQL (%s):\n%s", target, sql_out)
    try:
        return _run(sql_out, conn, params)
    except QuerytestError:
        raise  # querytest's own, about the result: not the database's error
    except Exception as e:
        info = ExecutionInfo(
            mock_columns=plan._mock_columns(),
            passthrough=sorted(plan.passthrough),
            source_dialect=source_dialect,
            target_dialect=target,
        )
        raise execution_error(e, sql_out, info) from e
    finally:
        if connection is None:  # the database querytest opened for this call
            conn.close()
