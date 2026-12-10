from __future__ import annotations

import logging
import os
import warnings
from collections.abc import Mapping, Sequence
from typing import Any

from sqlglot.dialects.dialect import Dialect

from ._engines import engine as _engine
from ._execution import ExecutionInfo, execution_error
from ._suggest import (
    describe_mock_suggestions,
    describe_with_suggestions,
    schema_suggestions,
)
from .errors import (
    PassthroughError,
    TranslationGapWarning,
    UnfaithfulTranslationError,
    UnmockedTableError,
    UnusedSchemaError,
)
from .execute import connect as _connect
from .execute import run as _run
from .plan import RewritePlan, analyze
from .types import SchemaType

_log = logging.getLogger("querytest")


def _guard_strict(plan: RewritePlan, strict: bool) -> None:
    """In strict mode, raise if anything passed went unused: a mock key that
    matched no table (a dead mock — usually a typo in the mock key), or a
    schema key with no mock of that name. Each names what it was probably
    meant for. Passthrough tables are allowed: leaving real tables to resolve
    against the connection is a supported workflow."""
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
    if plan.unused_schemas:
        unused = tuple(sorted(plan.unused_schemas))
        near = schema_suggestions(unused, plan._mock_labels)
        raise UnusedSchemaError(
            "strict mode: `schemas` keys that matched no mock: "
            + ", ".join(describe_with_suggestions(unused, near))
            + ". With strict=False, schemas for tables you did not mock are "
            "allowed, so one shared schema dict can be passed whole.",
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


def render_mocked(
    sql: str,
    mocks: Mapping[str, Sequence[Mapping[str, object]]],
    source_dialect: str,
    *,
    schemas: Mapping[str, Mapping[str, SchemaType]] | None = None,
    strict: bool = True,
    select_cte: str | None = None,
    pretty: bool = False,
) -> str:
    """Rewrite `sql`, replacing each mocked table with a CTE built from its rows.

    The rewritten SQL is self-contained — no DB state is required to run it.
    It is rendered in `source_dialect`: `render_mocked` rewrites, it does not
    translate. To render the rewritten query in another dialect, use
    ``analyze(...).to_sql(dialect)``, and ``analyze(...).translation_gaps(dialect)``
    for what that translation could not keep faithful.

    With `strict=True`, the default, raises `UnmockedTableError` if any mock
    key matched no table in the query, or `UnusedSchemaError` if any schema
    key has no mock of that name, each suggesting what the key was probably
    meant for; pass `strict=False` to allow them. With `select_cte`, returns
    the rows of that top-level CTE instead of the query's final SELECT,
    raising `UnknownCTEError` if no such CTE exists. For richer
    introspection — which tables were mocked vs passed through, which CTEs
    are selectable — use `analyze` and inspect the `RewritePlan`. With
    `pretty=True`, the SQL is formatted over multiple lines.
    """
    plan = analyze(sql, mocks, source_dialect=source_dialect, schemas=schemas)
    _guard_strict(plan, strict)
    return plan.to_sql(select_cte=select_cte, pretty=pretty)


def run_mocked(
    sql: str,
    mocks: Mapping[str, Sequence[Mapping[str, object]]],
    source_dialect: str,
    *,
    schemas: Mapping[str, Mapping[str, SchemaType]] | None = None,
    strict: bool = True,
    strict_translation: bool = False,
    select_cte: str | None = None,
    connection: Any | None = None,
    pretty: bool = False,
) -> list[dict[str, Any]]:
    """Rewrite `sql` against `mocks`, execute it, and return the result rows.

    Rewrites `sql` so each mocked table becomes an injected CTE, then executes
    the self-contained statement via DB-API on `connection`. If `connection`
    is None, a fresh in-memory DuckDB connection is used, which needs the
    `querytest[duckdb]` extra: without it, a `ModuleNotFoundError` names the
    extra. Returns a list of row-dicts.

    The query is rendered in the dialect of the database it runs on, worked
    out from `connection`: DuckDB with no `connection` or a DuckDB connection,
    SQLite for a `sqlite3.Connection`. A query in another `source_dialect` is
    translated to that dialect, as far as sqlglot and querytest can translate
    it faithfully. Any other connection is taken to speak `source_dialect`,
    and nothing is translated. If a translation leaves gaps, a
    `TranslationGapWarning` names them; with `strict_translation=True`,
    `UnfaithfulTranslationError` is raised instead.

    The default connection's session time zone is UTC, whatever the machine's
    zone. For another zone, pass your own DuckDB connection after running
    `SET TimeZone` on it; the query is translated to DuckDB for it just the
    same. A DuckDB connection runs the query itself rather than through
    `cursor()`, so its session settings and TEMP tables apply.

    With `strict=True`, the default, raises `UnmockedTableError` if any mock
    key matched no table in the query, or `UnusedSchemaError` if any schema
    key has no mock of that name, each suggesting what the key was probably
    meant for; pass `strict=False` to allow them. With `select_cte`, returns
    the rows of that top-level CTE instead of the query's final SELECT,
    raising `UnknownCTEError` if no such CTE exists. Tables you deliberately
    leave unmocked pass through to `connection` unchanged; with no
    `connection` there is nothing for them to resolve against, so a query
    reading a table with no mock raises `PassthroughError` before it runs.
    If the database rejects the rewritten query, raises `ExecutionError`,
    which carries the SQL as `sql` and the driver's exception as
    ``__cause__``. The SQL about to run is also logged at DEBUG level on the
    ``querytest`` logger. With `pretty=True`, the executed SQL is formatted
    over multiple lines (useful in driver logs).
    """
    # analyze first: it checks every argument, source_dialect included.
    plan = analyze(sql, mocks, source_dialect=source_dialect, schemas=schemas)
    target, where = _run_target(source_dialect, connection)
    _guard_strict(plan, strict)
    sql_out = plan.to_sql(target, select_cte=select_cte, pretty=pretty)
    _guard_translation(plan, target, strict_translation)
    if where is not None and not strict_translation:
        _warn_translation_gaps(plan, source_dialect, target, where)
    _guard_passthrough(plan, connection)
    conn = _connect(connection)
    _log.debug("run_mocked SQL (%s):\n%s", target, sql_out)
    try:
        return _run(sql_out, conn)
    except Exception as e:
        info = ExecutionInfo(
            mock_columns=plan._mock_columns(),
            passthrough=sorted(plan.passthrough),
            source_dialect=source_dialect,
            target_dialect=target,
        )
        raise execution_error(e, sql_out, info) from e
