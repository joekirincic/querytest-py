from __future__ import annotations

import os
import sys
import warnings
from typing import Any

from sqlglot.dialects.dialect import Dialect
from sqlglot.dialects.duckdb import DuckDB

from .errors import (
    DialectMismatchError,
    TranslationGapWarning,
    UnfaithfulTranslationError,
    UnmockedTableError,
    UnusedSchemaError,
)
from .execute import execute as _execute
from .plan import RewritePlan, analyze
from .types import SchemaType


def _guard_strict(plan: RewritePlan, strict: bool) -> None:
    """In strict mode, raise if anything passed went unused: a mock key that
    matched no table (a dead mock — usually a typo in the mock key), or a
    schema key with no mock of that name. Passthrough tables are allowed:
    leaving real tables to resolve against the connection is a supported
    workflow."""
    if not strict:
        return
    if plan.unused_mocks:
        raise UnmockedTableError(
            "strict mode: mock keys that matched no table: "
            + ", ".join(sorted(plan.unused_mocks))
        )
    if plan.unused_schemas:
        raise UnusedSchemaError(
            "strict mode: schema keys with no mock of that name: "
            + ", ".join(sorted(plan.unused_schemas))
        )


def _guard_translation(
    plan: RewritePlan, target_dialect: str | None, strict_translation: bool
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


def _is_duckdb_dialect(dialect: str) -> bool:
    """Whether `dialect` names DuckDB, settings included
    (``"duckdb, normalization_strategy = case_sensitive"``)."""
    return isinstance(Dialect.get_or_raise(dialect), DuckDB)


def _is_duckdb_connection(connection: Any) -> bool:
    """Whether `connection` is a DuckDB connection, without importing duckdb:
    if the module isn't loaded, nothing can be one of its connections."""
    duckdb = sys.modules.get("duckdb")
    cls = getattr(duckdb, "DuckDBPyConnection", None)
    return isinstance(cls, type) and isinstance(connection, cls)


def _run_target(
    source_dialect: str, target_dialect: str | None, connection: Any | None
) -> tuple[str, bool]:
    """The dialect `run_mocked` renders in, and whether querytest chose to
    translate it on its own (the caller passed neither a connection nor a
    target, and the source isn't DuckDB).

    The default target is the engine querytest knows the SQL will meet. With
    no `connection`, that is the in-memory DuckDB database, so the target
    defaults to DuckDB, and a non-DuckDB target is refused: it would run
    another dialect's SQL on DuckDB. With the caller's connection the engine
    is the caller's to name, so the target defaults to `source_dialect`, except
    that a DuckDB connection with a non-DuckDB source and no target is refused
    for the same reason.
    """
    source_is_duckdb = _is_duckdb_dialect(source_dialect)
    if connection is None:
        if target_dialect is None:
            if source_is_duckdb:
                return source_dialect, False
            return "duckdb", True
        if not _is_duckdb_dialect(target_dialect):
            raise DialectMismatchError(
                f"target_dialect is {target_dialect!r} but there is no "
                "`connection`, so the query would run on an in-memory DuckDB "
                f"database as {target_dialect} SQL. Leave target_dialect unset "
                "(or set it to 'duckdb') to translate to DuckDB, or pass "
                f"`connection=` to a {target_dialect} database. To run "
                f"{target_dialect} SQL on DuckDB untranslated on purpose, pass "
                "your own `connection=duckdb.connect()`."
            )
        return target_dialect, False
    if (
        target_dialect is None
        and not source_is_duckdb
        and _is_duckdb_connection(connection)
    ):
        raise DialectMismatchError(
            f"source_dialect is {source_dialect!r} but `connection` is a DuckDB "
            "connection and target_dialect is None, so the query would run on "
            f"DuckDB as {source_dialect} SQL, untranslated. Set "
            "target_dialect='duckdb' to translate."
        )
    return target_dialect or source_dialect, False


def _warn_default_translation(
    plan: RewritePlan, source_dialect: str, target_dialect: str
) -> None:
    """On the default path, where querytest translated to DuckDB without being
    asked, say so if the translation left gaps."""
    gaps = plan.translation_gaps(target_dialect)
    if not gaps:
        return
    warnings.warn(
        f"run_mocked() has no `connection`, so it translated this "
        f"{source_dialect} query to DuckDB to run it, and these constructs may "
        f"not keep their {source_dialect} meaning: "
        + "; ".join(sorted(gaps))
        + ". Pass strict_translation=True to raise instead, "
        "target_dialect='duckdb' to say the translation is intended, or "
        f"`connection=` to run on a {source_dialect} database.",
        TranslationGapWarning,
        # Attribute the warning to the caller's line, not querytest's.
        skip_file_prefixes=(os.path.dirname(__file__),),
    )


def render_mocked(
    sql: str,
    mocks: dict[str, list[dict[str, Any]]],
    source_dialect: str,
    target_dialect: str | None = None,
    schemas: dict[str, dict[str, SchemaType]] | None = None,
    strict: bool = False,
    strict_translation: bool = False,
    select_cte: str | None = None,
    *,
    pretty: bool = False,
) -> str:
    """Rewrite `sql`, replacing each mocked table with a CTE built from its rows.

    The rewritten SQL is self-contained — no DB state is required to run it.
    Returns a string in `target_dialect`. querytest can't know which engine
    you will run the string on, so `target_dialect` defaults to
    `source_dialect`: nothing is translated unless you name a target.

    With `strict=True`, raises `UnmockedTableError` if any mock key matched
    no table in the query, or `UnusedSchemaError` if any schema key has no
    mock of that name. With `strict_translation=True`, raises
    `UnfaithfulTranslationError` if translating to `target_dialect` left a
    construct that couldn't be rendered faithfully. With `select_cte`, returns
    the rows of that top-level CTE instead of the query's final SELECT, raising
    `UnknownCTEError` if no such CTE exists. For richer introspection — which
    tables were mocked vs passed through, which CTEs are selectable, or which
    translation gaps remain — use `analyze` and inspect the `RewritePlan`.
    With `pretty=True`, the SQL is formatted over multiple lines.
    """
    plan = analyze(sql, mocks, source_dialect=source_dialect, schemas=schemas)
    _guard_strict(plan, strict)
    sql_out = plan.to_sql(target_dialect, select_cte=select_cte, pretty=pretty)
    _guard_translation(plan, target_dialect, strict_translation)
    return sql_out


def run_mocked(
    sql: str,
    mocks: dict[str, list[dict[str, Any]]],
    source_dialect: str,
    target_dialect: str | None = None,
    schemas: dict[str, dict[str, SchemaType]] | None = None,
    strict: bool = False,
    strict_translation: bool = False,
    select_cte: str | None = None,
    connection: Any | None = None,
    *,
    pretty: bool = False,
) -> list[dict]:
    """Rewrite `sql` against `mocks`, execute it, and return the result rows.

    Rewrites `sql` so each mocked table becomes an injected CTE, then executes
    the self-contained statement via DB-API on `connection`. If `connection`
    is None, a fresh in-memory DuckDB connection is used, which needs the
    `querytest[duckdb]` extra: without it, a `ModuleNotFoundError` names the
    extra. Returns a list of row-dicts.

    `target_dialect` defaults to the engine querytest knows the SQL will run
    on. With no `connection` that is DuckDB, so a query in another
    `source_dialect` is translated to DuckDB (as far as sqlglot and querytest
    can translate it faithfully), and a non-DuckDB `target_dialect` raises
    `DialectMismatchError`. If that translation leaves gaps and
    `strict_translation` is False, a `TranslationGapWarning` names them. With
    your own `connection`, `target_dialect` defaults to `source_dialect`: you
    know the engine, so name the target if it differs. A DuckDB `connection`
    with a non-DuckDB `source_dialect` and no `target_dialect` raises
    `DialectMismatchError`.

    With `strict=True`, raises `UnmockedTableError` if any mock key matched
    no table in the query, or `UnusedSchemaError` if any schema key has no
    mock of that name. With `strict_translation=True`, raises
    `UnfaithfulTranslationError` if translating to `target_dialect` left a
    construct that couldn't be rendered faithfully. With `select_cte`, returns
    the rows of that top-level CTE instead of the query's final SELECT, raising
    `UnknownCTEError` if no such CTE exists. Tables you deliberately leave
    unmocked pass through to `connection` unchanged. With `pretty=True`, the
    executed SQL is formatted over multiple lines (useful in driver logs).
    """
    target, translated_by_default = _run_target(
        source_dialect, target_dialect, connection
    )
    plan = analyze(sql, mocks, source_dialect=source_dialect, schemas=schemas)
    _guard_strict(plan, strict)
    sql_out = plan.to_sql(target, select_cte=select_cte, pretty=pretty)
    _guard_translation(plan, target, strict_translation)
    if translated_by_default and not strict_translation:
        _warn_default_translation(plan, source_dialect, target)
    return _execute(sql_out, connection)
