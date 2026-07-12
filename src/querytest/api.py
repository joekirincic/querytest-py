from __future__ import annotations

from typing import Any

from .errors import UnmockedTableError
from .execute import execute as _execute
from .plan import RewritePlan, analyze
from .types import SqlglotType


def _guard_strict(plan: RewritePlan, strict: bool) -> None:
    """In strict mode, raise if any mock key matched no table (a dead mock —
    usually a typo in the mock key). Passthrough tables are allowed: leaving
    real tables to resolve against the connection is a supported workflow."""
    if strict and plan.unused_mocks:
        raise UnmockedTableError(
            "strict mode: mock keys that matched no table: "
            + ", ".join(sorted(plan.unused_mocks))
        )


def render_mocked(
    sql: str,
    mocks: dict[str, list[dict[str, Any]]],
    source_dialect: str,
    target_dialect: str | None = None,
    schemas: dict[str, dict[str, SqlglotType]] | None = None,
    strict: bool = False,
) -> str:
    """Rewrite `sql`, replacing each mocked table with a CTE built from its rows.

    The rewritten SQL is self-contained — no DB state is required to run it.
    Returns a string in `target_dialect` (defaulting to `source_dialect`).

    With `strict=True`, raises `UnmockedTableError` if any mock key matched
    no table in the query. For richer introspection — which tables were
    mocked vs passed through — use `analyze` and inspect the `RewritePlan`.
    """
    plan = analyze(sql, mocks, source_dialect=source_dialect, schemas=schemas)
    _guard_strict(plan, strict)
    return plan.to_sql(target_dialect)


def run_mocked(
    sql: str,
    mocks: dict[str, list[dict[str, Any]]],
    source_dialect: str,
    target_dialect: str | None = None,
    schemas: dict[str, dict[str, SqlglotType]] | None = None,
    strict: bool = False,
    connection: Any | None = None,
) -> list[dict]:
    """Rewrite `sql` against `mocks`, execute it, and return the result rows.

    Rewrites `sql` so each mocked table becomes an injected CTE, then executes
    the self-contained statement via DB-API on `connection`. If `connection`
    is None, a fresh in-memory DuckDB connection is used. Returns a list of
    row-dicts.

    With `strict=True`, raises `UnmockedTableError` if any mock key matched
    no table in the query. Tables you deliberately leave unmocked pass
    through to `connection` unchanged.
    """
    plan = analyze(sql, mocks, source_dialect=source_dialect, schemas=schemas)
    _guard_strict(plan, strict)
    return _execute(plan.to_sql(target_dialect), connection)
