from __future__ import annotations

from typing import Any, cast

import sqlglot
from sqlglot import exp

from ._ast import _find_real_tables, _mark_mocked, _splice_mock_ctes
from .matching import normalize_key, normalize_table
from .types import SqlglotType


class RewritePlan:
    """The result of analysing a query against a set of mocks.

    Carries the three facts a caller can act on — which tables were
    `mocked`, which were left as `passthrough` (resolved against the
    real connection), and which mock keys were `unused` (matched no
    table) — plus `to_sql`, which renders the rewritten statement.

    Names in all three sets are normalized qualified names, matching
    `querytest.matching.normalize_table`.
    """

    def __init__(
        self,
        tree: exp.Expression,
        source_dialect: str,
        norm_mocks: dict[str, list[dict[str, Any]]],
        norm_schemas: dict[str, dict[str, SqlglotType]],
        mocked_order: list[str],
        passthrough: frozenset[str],
    ) -> None:
        self._tree = tree
        self._source_dialect = source_dialect
        self._norm_mocks = norm_mocks
        self._norm_schemas = norm_schemas
        # Insertion-ordered list drives deterministic CTE emission; the public
        # `mocked` set is derived from it.
        self._mocked_order = mocked_order

        self.mocked: frozenset[str] = frozenset(mocked_order)
        self.passthrough: frozenset[str] = passthrough
        self.unused_mocks: frozenset[str] = frozenset(norm_mocks) - self.mocked

    def to_sql(self, target_dialect: str | None = None) -> str:
        """Render the rewritten, self-contained statement.

        Builds the mock CTEs, splices them in, and emits SQL in
        `target_dialect` (defaulting to the source dialect). Safe to call
        repeatedly and with different targets — the plan's own tree is left
        untouched. Raises the mock-shape errors from `build_cte` if the
        mock rows can't be rendered.
        """
        target_dialect = target_dialect or self._source_dialect

        if not self._mocked_order:
            return self._tree.sql(dialect=target_dialect)

        spliced = _splice_mock_ctes(
            self._tree,
            self._mocked_order,
            self._norm_mocks,
            self._norm_schemas,
        )
        return spliced.sql(dialect=target_dialect)


def analyze(
    sql: str,
    mocks: dict[str, list[dict[str, Any]]],
    source_dialect: str,
    schemas: dict[str, dict[str, SqlglotType]] | None = None,
) -> RewritePlan:
    """Analyse `sql` against `mocks`, returning a `RewritePlan`.

    Parses the query, discovers its real-table references, and matches them
    against the mocks. Does not build the mock CTEs — that happens lazily in
    `RewritePlan.to_sql` — so analysis never fails on malformed mock
    rows; it raises only if `sql` cannot be parsed.
    """
    schemas = schemas or {}

    norm_mocks = {normalize_key(k, source_dialect): v for k, v in mocks.items()}
    norm_schemas = {normalize_key(k, source_dialect): v for k, v in schemas.items()}

    tree = cast(exp.Expression, sqlglot.parse_one(sql, read=source_dialect))
    real_tables = _find_real_tables(tree)

    mocked_order: list[str] = []
    mocked_seen: set[str] = set()
    passthrough: set[str] = set()
    for table in real_tables:
        qname = normalize_table(table, source_dialect)
        if qname in norm_mocks:
            if qname not in mocked_seen:
                mocked_order.append(qname)
                mocked_seen.add(qname)
            # Mark every mocked reference — not just the first — so `to_sql` can
            # replace them all by reading the mark. The dedup above governs CTE
            # emission (one per key); marking governs node replacement.
            _mark_mocked(table, qname)
        else:
            passthrough.add(qname)

    return RewritePlan(
        tree,
        source_dialect,
        norm_mocks,
        norm_schemas,
        mocked_order,
        frozenset(passthrough),
    )
