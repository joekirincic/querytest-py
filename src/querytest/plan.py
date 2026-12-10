from __future__ import annotations

import os
import warnings
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any, cast

import sqlglot
from sqlglot import exp
from sqlglot.dialects.dialect import Dialect
from sqlglot.errors import ErrorLevel
from sqlglot.optimizer.scope import traverse_scope

from ._ast import (
    _column_qualifier,
    _cte_names,
    _find_real_tables,
    _mark_keep_cte_name,
    _mark_mocked,
    _mark_qualified_column,
    _mock_key_of,
    _select_cte,
    _splice_mock_ctes,
)
from ._body import has_text_bodies, render_text_bodies
from ._differences import fix_known_differences, fix_schema_decimals
from ._suggest import (
    describe_mock_suggestions,
    describe_with_suggestions,
    mock_suggestions,
    schema_suggestions,
)
from ._translate import (
    annotate_column_types,
    annotated_copy,
    fix_integer_division,
    is_session_zone_message,
    zoned_value_gaps,
)
from ._validate import (
    check_dialect,
    check_mocks,
    check_schemas,
    check_sql,
    strip_ansi,
)
from .errors import (
    LargeMockWarning,
    MockKeyError,
    MultipleStatementsError,
    ParseError,
    SchemaTypeError,
    UnknownCTEError,
)
from .matching import normalize_key, normalize_table, normalize_table_parts
from .types import SchemaType, SqlglotType

# A mock with this many rows or more draws a `LargeMockWarning` when rendered.
LARGE_MOCK_ROWS = 100_000


class RewritePlan:
    """The result of analysing a query against a set of mocks.

    Carries the facts a caller can act on — which tables were `mocked`,
    which were left as `passthrough` (resolved against the real
    connection), which mock keys were unused (`unused_mocks`: matched no
    table) and which schema keys were unused (`unused_schemas`: no mock of
    that name) — plus `to_sql`, which renders the rewritten statement.

    Names in all four sets are normalized qualified names, matching
    `querytest.matching.normalize_table`.

    `suggestions` maps each unused mock to the passthrough tables it was
    probably meant for, as mock keys you could write: a table of the same
    name, the same name ignoring case, or a name a few edits away
    (``{"invoices": ("billing.invoices",)}`` when the query reads
    ``billing.invoices``). Unused mocks with no suggestion are left out. The
    strict-mode errors use it, and so does the plan's printed form, which
    lists all of the above.
    """

    def __init__(
        self,
        tree: exp.Expression,
        source_dialect: str,
        norm_mocks: dict[str, Sequence[Mapping[str, Any]]],
        norm_schemas: dict[str, dict[str, exp.DataType]],
        mocked_order: list[str],
        passthrough: frozenset[str],
        cte_names: tuple[str, ...],
        mock_labels: dict[str, str] | None = None,
    ) -> None:
        self._tree = tree
        # Normalized name -> the mock key as the user wrote it, for messages.
        self._mock_labels = mock_labels or {}
        self._source_dialect = source_dialect
        self._norm_mocks = norm_mocks
        self._norm_schemas = norm_schemas
        # Insertion-ordered list drives deterministic CTE emission; the public
        # `mocked` set is derived from it.
        self._mocked_order = mocked_order

        self.mocked: frozenset[str] = frozenset(mocked_order)
        self.passthrough: frozenset[str] = passthrough
        self.unused_mocks: frozenset[str] = frozenset(norm_mocks) - self.mocked
        # Schema keys with no mock of that name: the type pin never applies.
        self.unused_schemas: frozenset[str] = frozenset(norm_schemas) - frozenset(
            norm_mocks
        )
        # Top-level CTE names a `select_cte` may target, in declaration order.
        # Normalized like every other identifier, so callers compare against
        # them the same way mocks match tables.
        self.cte_names: tuple[str, ...] = cte_names
        # Each unused mock -> the passthrough tables it was probably meant
        # for, as mock keys you could write.
        self.suggestions: dict[str, tuple[str, ...]] = mock_suggestions(
            self.unused_mocks, self.passthrough, source_dialect
        )

        # Rendered SQL + translation gaps, memoized per (target dialect,
        # select_cte, pretty).
        self._render_cache: dict[
            tuple[str, str | None, bool], tuple[str, frozenset[str]]
        ] = {}
        # Gaps by target dialect, from the first whole-query render to reach
        # it. The generator reports the same constructs however it lays the SQL
        # out, so `translation_gaps` after a `to_sql(pretty=True)` need not
        # render the statement a second time. A `select_cte` render is not a
        # source: it drops the query's final SELECT, and with it any construct
        # the generator would have reported there.
        self._gaps_cache: dict[str, frozenset[str]] = {}
        # Mocks already warned about as large, so a plan warns once per mock
        # however many times it is rendered.
        self._warned_large: set[str] = set()

    def __repr__(self) -> str:
        def show(names: Any) -> str:
            return ", ".join(names) if names else "(none)"

        lines = [f"<RewritePlan> source dialect: {self._source_dialect}"]
        if self.unused_mocks:
            lines += [
                f"! unused mocks: {show(sorted(self.unused_mocks))}",
                "  These mock keys matched no table in the query. Usually a typo.",
                *(f"  {line}" for line in describe_mock_suggestions(self.suggestions)),
            ]
        else:
            lines.append("  unused mocks: (none)")
        if self.unused_schemas:
            unused = sorted(self.unused_schemas)
            near = schema_suggestions(unused, self._mock_labels)
            lines += [
                f"! unused schemas: {show(unused)}",
                "  These `schemas` keys matched no mock, so they do nothing.",
                *(
                    f"  {line}"
                    for line in describe_with_suggestions(
                        [u for u in unused if u in near], near
                    )
                ),
            ]
        return "\n".join(
            lines
            + [
                f"  mocked:       {show(sorted(self.mocked))}",
                f"  passthrough:  {show(sorted(self.passthrough))}",
                f"  CTEs:         {show(self.cte_names)}",
            ]
        )

    def to_sql(
        self,
        target_dialect: str | None = None,
        select_cte: str | None = None,
        *,
        pretty: bool = False,
    ) -> str:
        """Render the rewritten, self-contained statement.

        Builds the mock CTEs, splices them in, applies translation transforms
        (e.g. integer division) for the target, and emits SQL in
        `target_dialect` (defaulting to the source dialect). This is the place
        to ask for another dialect explicitly: `render_mocked` renders only in
        the source dialect, and `run_mocked` renders in the dialect of the
        database it runs on. Safe to call repeatedly and with different
        targets — the plan's own tree is left untouched. Raises the mock-shape
        errors from `build_cte` if the mock rows can't be rendered.

        With `select_cte`, the outermost query is rewritten to return that
        top-level CTE's rows (`SELECT * FROM <cte>`) instead of the query's own
        final SELECT, keeping every CTE definition. Raises `UnknownCTEError` if
        `select_cte` names no CTE in `cte_names`. This is a pure output rewrite:
        it does not affect `translation_gaps`, which still cover the whole
        query.

        With `pretty=True`, the SQL is formatted over multiple lines (sqlglot's
        pretty generator), for reading and for snapshot diffs. The default is
        a single line.
        """
        return self._render(target_dialect, select_cte, pretty)[0]

    def translation_gaps(self, target_dialect: str | None = None) -> frozenset[str]:
        """Constructs that translating to `target_dialect` could not render
        faithfully — the failure the `strict_translation` policy raises on.

        Two kinds: integer divisions querytest could not prove integer (left
        as-is), and the messages sqlglot's generator gives for constructs it
        says may not keep their meaning in the target (e.g. "RANDOM with seed
        is not supported in DuckDB"), which are returned here instead of being
        logged. Target-specific: empty when source and target are the same
        dialect. Independent of any `select_cte`: gaps cover the whole query,
        including unselected CTEs."""
        gaps = self._gaps_cache.get(target_dialect or self._source_dialect)
        if gaps is not None:
            return gaps
        return self._render(target_dialect, None, False)[1]

    def _resolve_cte(self, select_cte: str) -> str:
        """Normalize `select_cte` and confirm it names a top-level CTE, or
        raise `UnknownCTEError` listing the selectable names.

        The name folds through `normalize_key` — the same parse-based path mock
        keys take — so quoting and case fold identically to how tables match
        mocks. A `select_cte` that isn't even a valid identifier is treated as
        simply unknown."""
        try:
            target = normalize_key(select_cte, self._source_dialect)
        except ValueError:
            target = None
        if target is None or target not in self.cte_names:
            available = ", ".join(self.cte_names) or "(none)"
            raise UnknownCTEError(
                f"no top-level CTE named {select_cte!r}; available: {available}"
            )
        return target

    def _render(
        self, target_dialect: str | None, select_cte: str | None, pretty: bool
    ) -> tuple[str, frozenset[str]]:
        # Validate before caching so an unknown CTE always raises, and so the
        # cache key is the normalized name.
        target_cte = self._resolve_cte(select_cte) if select_cte is not None else None

        target = target_dialect or self._source_dialect
        cache_key = (target, target_cte, pretty)
        if cache_key in self._render_cache:
            return self._render_cache[cache_key]
        if target_dialect is not None:
            check_dialect(target_dialect, "target_dialect")

        self._warn_large_mocks()

        # Large mocks are written as text, which is checked against sqlglot's
        # own output on every render; if the two ever differ, the statement
        # is rendered again as a tree.
        result = self._render_once(target, target_cte, pretty, text_bodies=True)
        if result is None:
            result = self._render_once(target, target_cte, pretty, text_bodies=False)
        assert result is not None
        self._render_cache[cache_key] = result
        if target_cte is None:
            self._gaps_cache.setdefault(target, result[1])
        return result

    def _warn_large_mocks(self) -> None:
        for name in self._mocked_order:
            n = len(self._norm_mocks[name])
            if n < LARGE_MOCK_ROWS or name in self._warned_large:
                continue
            self._warned_large.add(name)
            warnings.warn(
                f"mock table {self._mock_labels.get(name, name)!r} has {n:,} "
                "rows. Mocks are meant to be small: one this large is slow to "
                "render and slower to run, and its SQL may exceed the "
                "statement-size limit of some engines. To test against this "
                "much data, load it into a table and leave that table unmocked.",
                LargeMockWarning,
                # Attribute the warning to the caller's line, not querytest's.
                skip_file_prefixes=(os.path.dirname(__file__),),
            )

    def _render_once(
        self, target: str, target_cte: str | None, pretty: bool, text_bodies: bool
    ) -> tuple[str, frozenset[str]] | None:
        """One render. None when `text_bodies` was asked for and the text path
        could not reproduce sqlglot's output."""
        schemas, schema_gaps = fix_schema_decimals(
            self._norm_schemas, self._source_dialect, target
        )
        if self._mocked_order:
            # `_splice_mock_ctes` returns a fresh copy, safe to transform.
            tree = _splice_mock_ctes(
                self._tree,
                self._mocked_order,
                self._norm_mocks,
                schemas,
                self._mock_labels,
                target,
                text_bodies=text_bodies,
            )
        else:
            tree = self._tree.copy()
        # `tree` is a fresh copy owned by this call, so the generator below
        # may mutate it (`copy=False`) instead of deep-copying it again.

        # Gaps are computed on the whole query, before the CTE-selection swap —
        # so selecting a CTE never changes which gaps are reported.
        tree, gaps = fix_integer_division(tree, self._source_dialect, target)
        gaps |= zoned_value_gaps(
            self._tree,
            [
                t
                for name in self._mocked_order
                for t in self._norm_schemas.get(name, {}).values()
            ],
            self._source_dialect,
            target,
        )
        tree, difference_gaps = fix_known_differences(
            tree, self._source_dialect, target, annotated_copy
        )
        gaps |= schema_gaps | difference_gaps
        if target_cte is not None:
            tree = _select_cte(tree, target_cte, self._source_dialect)
        generated = _generate(tree, self._source_dialect, target, pretty)
        if generated is None:
            return None
        sql_out, sqlglot_gaps = generated
        return sql_out, gaps | sqlglot_gaps


def _generate(
    tree: exp.Expression, source_dialect: str, target_dialect: str, pretty: bool
) -> tuple[str, frozenset[str]] | None:
    """Render `tree` in `target_dialect`, returning the SQL and the messages
    sqlglot's generator raised about constructs it could not render faithfully
    (e.g. "RANDOM with seed is not supported in DuckDB").

    When translating to a different dialect those messages are Translation
    gaps: they are collected from the generator, deduplicated, and not logged.
    When source and target are the same dialect nothing is translated, so the
    generator runs with sqlglot's default behaviour (it logs any message) and
    no gaps are reported.

    Mock bodies left as text (`build_cte(text_body=True)`) are written by
    `_body.render_text_bodies`. Returns None when that path could not
    reproduce sqlglot's output, and the caller must render without it.
    """
    source = Dialect.get_or_raise(source_dialect)
    target = Dialect.get_or_raise(target_dialect)
    if source == target:
        generator = target.generator(pretty=pretty)
    else:
        # Let the generator see mock columns' types, so it flags a construct
        # on a mocked column exactly as it would on a typed literal (#17).
        annotate_column_types(tree, target_dialect)
        generator = target.generator(pretty=pretty, unsupported_level=ErrorLevel.IGNORE)
    if has_text_bodies(tree):
        rendered = render_text_bodies(tree, generator)
        if rendered is None:
            return None
        sql_out, messages = rendered
    else:
        sql_out = generator.generate(tree, copy=False)
        messages = generator.unsupported_messages
    if source == target:
        return sql_out, frozenset()
    return sql_out, frozenset(m for m in messages if not is_session_zone_message(m))


def _mark_shared_names(tree: exp.Expression) -> None:
    """Mark each unaliased mocked reference whose bare table name another
    source in its scope also goes by (`FROM a.orders, b.orders`), so the splice
    leaves it unaliased rather than repeating an alias."""
    for scope in traverse_scope(tree):
        names = Counter(
            (src.alias_or_name if isinstance(src, exp.Table) else key).casefold()
            for key, src in scope.sources.items()
        )
        for src in scope.sources.values():
            if (
                isinstance(src, exp.Table)
                and _mock_key_of(src) is not None
                and not src.alias
                and names[src.name.casefold()] > 1
            ):
                _mark_keep_cte_name(src)


def _parse_one_statement(sql: str, dialect: str) -> exp.Expression:
    """Parse `sql`, which must hold exactly one statement.

    Empty statements (stray semicolons) and comment-only fragments are
    dropped. sqlglot's `parse_one` returns more than one statement as an
    opaque block, which nothing would rewrite, so the SQL would run unmocked
    against real tables; more than one statement raises
    `MultipleStatementsError` instead.
    """
    try:
        parsed = sqlglot.parse(sql, read=dialect)
        if not any(s is not None and not isinstance(s, exp.Semicolon) for s in parsed):
            # Nothing to rewrite: let sqlglot say why, as it does for "".
            sqlglot.parse_one(sql, read=dialect)
    except (sqlglot.errors.ParseError, sqlglot.errors.TokenError) as e:
        raise ParseError(
            f"`sql` could not be parsed as {dialect} SQL: {strip_ansi(str(e))}",
            errors=getattr(e, "errors", None),
        ) from e
    statements = [
        s for s in parsed if s is not None and not isinstance(s, exp.Semicolon)
    ]
    if len(statements) > 1:
        kinds = ", ".join(s.key.upper() for s in statements)
        raise MultipleStatementsError(
            f"querytest rewrites one statement; found {len(statements)} "
            f"({kinds}). Run setup statements yourself and pass the query on "
            "its own."
        )
    if not statements:  # parse_one accepted it after all
        return cast(exp.Expression, sqlglot.parse_one(sql, read=dialect))
    return cast(exp.Expression, statements[0])


def _resolve_schema(label: str, schema: Any, dialect: str) -> dict[str, exp.DataType]:
    """Resolve one table's schema to ``{column: DataType}``.

    A type may be a `SqlglotType` member, an ``exp.DataType`` (copied, so the
    caller's object is never attached to the rendered tree), or a type string
    parsed in `dialect`. Anything else raises `SchemaTypeError` naming the
    table (as the user wrote its key), the column and the value.
    """
    if not isinstance(schema, Mapping):
        raise SchemaTypeError(
            f"schemas key {label!r} must map column names to types; got "
            f"{type(schema).__name__}.",
            key=label,
            value=schema,
        )
    resolved: dict[str, exp.DataType] = {}
    for column, value in schema.items():
        dtype: exp.DataType | None = None
        if isinstance(value, SqlglotType):
            dtype = exp.DataType(this=value.value)
        elif isinstance(value, exp.DataType):
            dtype = value.copy()
        elif isinstance(value, str) and value.strip():
            try:
                dtype = exp.DataType.build(value, dialect=dialect)
            except (sqlglot.errors.SqlglotError, ValueError):
                dtype = None
        if dtype is None:
            raise SchemaTypeError(
                f"schemas key {label!r} column {column!r}: {value!r} is not a SQL "
                "type. Give a SqlglotType member, a sqlglot DataType, or a type "
                f"string in the {dialect} dialect such as 'DECIMAL(18, 2)'.",
                key=label,
                column=column,
                value=value,
            )
        resolved[column] = dtype
    return resolved


def _normalize_keys[V](
    mapping: Mapping[str, V], dialect: str, argument: str
) -> tuple[dict[str, V], dict[str, str]]:
    """Key `mapping` by normalized name, and map each normalized name back to
    the key as the user wrote it.

    Raises `MockKeyError` for a key that isn't one table name, or when two
    keys normalize to the same name — otherwise the later would silently
    replace the earlier, which would not even be reported as unused.
    """
    normalized: dict[str, V] = {}
    originals: dict[str, str] = {}
    for key, value in mapping.items():
        name = normalize_key(key, dialect, argument=argument)
        if name in originals:
            raise MockKeyError(
                f"{argument} keys {originals[name]!r} and {key!r} both normalize "
                f"to {name!r}; keep only one of them.",
                argument=argument,
                keys=(originals[name], key),
            )
        normalized[name] = value
        originals[name] = key
    return normalized, originals


def analyze(
    sql: str,
    mocks: Mapping[str, Sequence[Mapping[str, object]]],
    source_dialect: str,
    schemas: Mapping[str, Mapping[str, SchemaType]] | None = None,
) -> RewritePlan:
    """Analyse `sql` against `mocks`, returning a `RewritePlan`.

    Parses the query, discovers its real-table references, and matches them
    against the mocks. Does not build the mock CTEs — that happens lazily in
    `RewritePlan.to_sql` — so analysis never fails on a mock value that can't
    be rendered. It raises, always with a `QuerytestError`:

    - `InvalidArgumentError` if `sql` isn't a string or `source_dialect`
      isn't a sqlglot dialect (the message suggests the nearest names);
    - `InvalidMocksError` if `mocks` isn't a dict of lists of row dicts, and
      `MockShapeError` if a row's column name isn't a non-empty string;
    - `InvalidSchemasError` if `schemas` isn't a dict, and its subclass
      `SchemaTypeError` if a `schemas` entry isn't a SQL type;
    - `MockKeyError` if a key of `mocks` or `schemas` isn't exactly one table
      name, or two keys of one argument normalize to the same name;
    - `ParseError` if `sql` can't be parsed, and `MultipleStatementsError` if
      it holds more than one statement.

    A schema type is a `SqlglotType` member, a sqlglot ``exp.DataType``, or a
    type string read in `source_dialect` — the last two may carry parameters
    (``"DECIMAL(18, 2)"``, ``"VARCHAR(10)"``, ``"INT[]"``), emitted in the CAST
    as given.
    """
    check_sql(sql, mocks)
    check_mocks(mocks)
    check_schemas(schemas)
    check_dialect(source_dialect, "source_dialect")
    schemas = schemas or {}

    norm_mocks, mock_labels = _normalize_keys(mocks, source_dialect, "mocks")
    norm_raw_schemas, schema_labels = _normalize_keys(
        schemas, source_dialect, "schemas"
    )
    norm_schemas = {
        name: _resolve_schema(schema_labels[name], schema, source_dialect)
        for name, schema in norm_raw_schemas.items()
    }

    tree = _parse_one_statement(sql, source_dialect)
    cte_names = _cte_names(tree, source_dialect)
    real_tables = _find_real_tables(tree)

    mocked_order: list[str] = []
    mocked_seen: set[str] = set()
    passthrough: set[str] = set()
    mocked_parts: dict[tuple[str, ...], str] = {}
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
            mocked_parts[normalize_table_parts(table, source_dialect)] = qname
        else:
            passthrough.add(qname)

    _mark_shared_names(tree)

    # A column qualified with a mocked table's schema (`analytics.orders.id`,
    # or `wh.analytics.orders.id`) is marked so the splice can requalify it
    # with a name the mock CTE reference answers to. The qualifier may name the
    # table less fully than the FROM clause does, as engines allow, so it
    # matches the one mocked table whose trailing parts it equals.
    for column in tree.find_all(exp.Column):
        qualifier = _column_qualifier(column)
        if qualifier is None:
            continue
        parts = normalize_table_parts(qualifier, source_dialect)
        matches = {q for m, q in mocked_parts.items() if m[-len(parts) :] == parts}
        if len(matches) == 1:
            _mark_qualified_column(column, matches.pop())

    return RewritePlan(
        tree,
        source_dialect,
        norm_mocks,
        norm_schemas,
        mocked_order,
        frozenset(passthrough),
        cte_names,
        mock_labels,
    )
