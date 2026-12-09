from __future__ import annotations

from typing import Any

from .errors import (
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
    Returns a string in `target_dialect` (defaulting to `source_dialect`).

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
    extra. Its session time zone is UTC, whatever the machine's zone; for
    another zone, pass your own DuckDB connection after running
    `SET TimeZone` on it. A DuckDB connection runs the query itself rather
    than through `cursor()`, so its session settings and TEMP tables apply.
    Returns a list of row-dicts.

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
    plan = analyze(sql, mocks, source_dialect=source_dialect, schemas=schemas)
    _guard_strict(plan, strict)
    sql_out = plan.to_sql(target_dialect, select_cte=select_cte, pretty=pretty)
    _guard_translation(plan, target_dialect, strict_translation)
    return _execute(sql_out, connection)
