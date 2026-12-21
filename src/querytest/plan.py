from __future__ import annotations

import os
import warnings
from collections import Counter
from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, cast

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
    _mock_cte_names,
    _mock_key_of,
    _select_cte,
    _splice_mock_ctes,
)
from ._body import has_text_bodies, render_text_bodies
from ._differences import fix_known_differences, fix_schema_decimals
from ._excerpt import generate_collapsed
from ._options import resolve_source_dialect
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
    number_sqlite_placeholders,
    zoned_value_gaps,
)
from ._validate import (
    check_dialect,
    check_mocks,
    check_schemas,
    check_sql,
    strip_ansi,
)
from .cte import needs_schema, raise_needs_schema
from .errors import (
    LargeMockWarning,
    MockKeyError,
    MultipleStatementsError,
    ParseError,
    SchemaTypeError,
    UnknownCTEError,
    UnsupportedStatementError,
)
from .matching import normalize_key, normalize_table, normalize_table_parts
from .types import QueryTestType, SchemaType

if TYPE_CHECKING:  # type hints only; querytest never imports either library
    import pandas as pd
    import polars as pl

# A mock with this many rows or more draws a `LargeMockWarning` when rendered.
LARGE_MOCK_ROWS = 100_000


class RewritePlan:
    """The result of analysing a query against a set of mocks.

    `analyze` returns one; you don't construct it. It says which tables of the
    query are mocked and which pass through to the real database, which mocks
    and schemas went unused, and which CTEs `select_cte` can name, and renders
    the rewritten statement with `to_sql`.

    Table names in these sets are qualified names as the source dialect
    resolves them: unquoted parts folded to its case (lower case for Postgres,
    upper case for Snowflake), quoted parts as written, joined with dots, as
    in ``"analytics.events"``; `normalize_key` gives a mock key's name in
    this form. Printing a plan lists all of the above.
    """

    mocked: frozenset[str]
    """Tables of the query that a mock replaces."""

    passthrough: frozenset[str]
    """Tables of the query with no mock, left to resolve against the database
    the query runs on."""

    unused_mocks: frozenset[str]
    """Mock keys that match no table in the query, usually a typo. `strict=True`
    raises `UnmockedTableError` for them."""

    unused_schemas: frozenset[str]
    """Schema keys with no mock of that name, so their types never apply.
    `strict=True` raises `UnusedSchemaError` for them."""

    cte_names: tuple[str, ...]
    """The query's top-level CTEs, in declaration order: the names `select_cte`
    accepts."""

    suggestions: dict[str, tuple[str, ...]]
    """For each unused mock, the tables of the query it was probably meant for,
    as mock keys you could write: a table of the same name, the same name in
    another case, or a name a few edits away. ``{"invoices":
    ("billing.invoices",)}`` when the query reads ``billing.invoices``. Unused
    mocks with no suggestion are left out. The strict-mode errors use it."""

    mock_cte_names: Mapping[str, str]
    """For each mocked table, the name of the CTE the rewrite injects for it,
    such as ``{"analytics.orders": "__qt_mock__analytics__orders"}``: the name
    an engine error mentions when it rejects the rewritten SQL. Read-only."""

    _tree: exp.Expression
    _mock_labels: dict[str, str]
    _source_dialect: str
    _norm_mocks: dict[str, Sequence[Mapping[str, Any]]]
    _norm_schemas: dict[str, dict[str, exp.DataType]]
    _mocked_order: list[str]
    _render_cache: dict[tuple[str, str | None, bool, bool], tuple[str, frozenset[str]]]
    _gaps_cache: dict[str, frozenset[str]]
    _warned_large: set[str]

    @classmethod
    def _create(
        cls,
        tree: exp.Expression,
        source_dialect: str,
        norm_mocks: dict[str, Sequence[Mapping[str, Any]]],
        norm_schemas: dict[str, dict[str, exp.DataType]],
        mocked_order: list[str],
        passthrough: frozenset[str],
        cte_names: tuple[str, ...],
        mock_labels: dict[str, str] | None = None,
    ) -> RewritePlan:
        # Not __init__: a plan comes from `analyze`, and the reference docs
        # show a class's constructor arguments as its signature.
        self = cls.__new__(cls)
        self._tree = tree
        # Normalized name -> the mock key as the user wrote it, for messages.
        self._mock_labels = mock_labels or {}
        self._source_dialect = source_dialect
        self._norm_mocks = norm_mocks
        self._norm_schemas = norm_schemas
        # Insertion-ordered list drives deterministic CTE emission; the public
        # `mocked` set is derived from it.
        self._mocked_order = mocked_order

        self.mocked = frozenset(mocked_order)
        # Normalized mocked name -> the CTE name injected for it (#18): the
        # names the rewrite uses, so callers need not re-derive the rule.
        self.mock_cte_names = MappingProxyType(_mock_cte_names(tree, mocked_order))
        self.passthrough = passthrough
        self.unused_mocks = frozenset(norm_mocks) - self.mocked
        # Schema keys with no mock of that name: the type pin never applies.
        self.unused_schemas = frozenset(norm_schemas) - frozenset(norm_mocks)
        # Top-level CTE names a `select_cte` may target, in declaration order.
        # Normalized like every other identifier, so callers compare against
        # them the same way mocks match tables.
        self.cte_names = cte_names
        self.suggestions = mock_suggestions(
            self.unused_mocks, self.passthrough, source_dialect
        )

        # Rendered SQL + translation gaps, memoized per (target dialect,
        # select_cte, pretty).
        self._render_cache = {}
        # Gaps by target dialect, from the first whole-query render to reach
        # it. The generator reports the same constructs however it lays the SQL
        # out, so `translation_gaps` after a `to_sql(pretty=True)` need not
        # render the statement a second time. A `select_cte` render is not a
        # source: it drops the query's final SELECT, and with it any construct
        # the generator would have reported there.
        self._gaps_cache = {}
        # Mocks already warned about as large, so a plan warns once per mock
        # however many times it is rendered.
        self._warned_large = set()
        return self

    def _mock_columns(self) -> dict[str, list[str]]:
        """Each mocked table -> its mock's column names: the first row's keys,
        or the schema's columns for a mock with no rows."""
        out: dict[str, list[str]] = {}
        for name in self._mocked_order:
            rows = self._norm_mocks[name]
            out[name] = (
                list(rows[0]) if rows else list(self._norm_schemas.get(name, {}))
            )
        return out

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

        Builds the mock CTEs, splices them in, and emits SQL in
        `target_dialect`, applying querytest's translation fixes (such as
        integer division) for it. This is the place to ask for another dialect
        explicitly: `render_mocked` renders only in the source dialect, and
        `run_mocked` renders in the dialect of the database it runs on. Safe to
        call repeatedly and with different targets; the plan is not changed.

        Parameters
        ----------
        target_dialect
            The dialect to render in, named as for `source_dialect`. Defaults
            to the source dialect.
        select_cte
            Return the rows of this top-level CTE (``SELECT * FROM <cte>``)
            instead of the query's final ``SELECT``, keeping every CTE
            definition. This does not change `translation_gaps`, which cover
            the whole query.
        pretty
            Format the SQL over multiple lines, for reading and for snapshot
            diffs. The default is a single line.

        Returns
        -------
        str
            The rewritten statement.

        Raises
        ------
        UnknownCTEError
            If `select_cte` names no CTE in `cte_names`.
        MockShapeError, MissingSchemaError, AmbiguousTypeError
            If the mock rows can't be rendered.
        """
        return self._render(target_dialect, select_cte, pretty)[0]

    def translation_gaps(self, target_dialect: str | None = None) -> frozenset[str]:
        """Constructs that may not keep their meaning in `target_dialect`.

        These are what `strict_translation` raises on. There are two kinds:
        integer divisions querytest could not prove integer (left as they are),
        and the messages sqlglot gives for constructs it says may not keep
        their meaning in the target, such as "RANDOM with seed is not
        supported in DuckDB", which are returned here instead of being logged.
        The gaps cover the whole query, whatever `select_cte` a render uses.

        Parameters
        ----------
        target_dialect
            The dialect to translate to, named as for `source_dialect`.
            Defaults to the source dialect, for which there are no gaps.

        Returns
        -------
        frozenset[str]
            One description per construct; empty when nothing is in doubt.
        """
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
        self,
        target_dialect: str | None,
        select_cte: str | None,
        pretty: bool,
        escape_percent: bool = False,
    ) -> tuple[str, frozenset[str]]:
        """The rendered SQL and the translation gaps. `escape_percent` doubles
        ``%`` in the mock literals, for a driver of paramstyle ``format`` or
        ``pyformat`` that is given parameters (see `run_mocked`)."""
        # Validate before caching so an unknown CTE always raises, and so the
        # cache key is the normalized name.
        target_cte = self._resolve_cte(select_cte) if select_cte is not None else None

        target = target_dialect or self._source_dialect
        cache_key = (target, target_cte, pretty, escape_percent)
        if cache_key in self._render_cache:
            return self._render_cache[cache_key]
        if target_dialect is not None:
            check_dialect(target_dialect, "target_dialect")

        self._warn_large_mocks()
        self._check_renderable()

        # Large mocks are written as text, which is checked against sqlglot's
        # own output on every render; if the two ever differ, the statement
        # is rendered again as a tree.
        result = self._render_once(target, target_cte, pretty, True, escape_percent)
        if result is None:
            result = self._render_once(
                target, target_cte, pretty, False, escape_percent
            )
        assert result is not None
        self._render_cache[cache_key] = result
        if target_cte is None:
            self._gaps_cache.setdefault(target, result[1])
        return result

    def _render_collapsed(
        self,
        target_dialect: str | None,
        select_cte: str | None,
        escape_percent: bool = False,
    ) -> str:
        """The statement as `_render` writes it pretty-printed, but with each
        mock CTE collapsed to ``<name> AS (<N mock rows>)`` on a line of its
        own: the excerpt `assert_query_result` shows when it fails (#75).
        Not cached, and warns about nothing: the query has already run."""
        target = target_dialect or self._source_dialect
        target_cte = self._resolve_cte(select_cte) if select_cte is not None else None
        rows = {
            self.mock_cte_names[name]: len(self._norm_mocks[name])
            for name in self._mocked_order
        }
        result = self._render_once(
            target, target_cte, True, True, escape_percent, collapse=rows
        )
        assert result is not None  # collapsing never takes the text path
        return result[0]

    def _check_renderable(self) -> None:
        """Raise one AmbiguousTypeError naming every mocked column whose type
        can't be inferred, rather than one column per attempt."""
        missing = [
            (label, col, value)
            for name in self._mocked_order
            for label in [self._mock_labels.get(name, name)]
            for col, value in needs_schema(
                label, self._norm_mocks[name], self._norm_schemas.get(name)
            )
        ]
        raise_needs_schema(missing)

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
        self,
        target: str,
        target_cte: str | None,
        pretty: bool,
        text_bodies: bool,
        escape_percent: bool = False,
        collapse: Mapping[str, int] | None = None,
    ) -> tuple[str, frozenset[str]] | None:
        """One render. None when `text_bodies` was asked for and the text path
        could not reproduce sqlglot's output. With `collapse` (each mock CTE's
        name mapped to its row count), mock CTEs are collapsed as for
        `_render_collapsed`."""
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
                escape_percent=escape_percent,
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
        tree = number_sqlite_placeholders(tree, self._source_dialect, target)
        if target_cte is not None:
            tree = _select_cte(tree, target_cte, self._source_dialect)
        if collapse is not None:
            return _generate_collapsed(tree, self._source_dialect, target, collapse)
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


def _generate_collapsed(
    tree: exp.Expression,
    source_dialect: str,
    target_dialect: str,
    mock_rows: Mapping[str, int],
) -> tuple[str, frozenset[str]]:
    """Render `tree` pretty-printed in `target_dialect` as `_generate` does,
    but with each mock CTE collapsed to one line (see
    `_excerpt.generate_collapsed`). Reports no gaps."""
    target = Dialect.get_or_raise(target_dialect)
    if Dialect.get_or_raise(source_dialect) != target:
        # As `_generate` does, so the generator sees the types it saw then.
        annotate_column_types(tree, target_dialect)
    return generate_collapsed(tree, target, mock_rows, pretty=True), frozenset()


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
    statement = cast(exp.Expression, statements[0])
    _check_statement(statement)
    return statement


def _check_statement(statement: exp.Expression) -> None:
    """Raise `UnsupportedStatementError` unless `statement` is a query.

    Mock CTEs are put in the statement's top ``WITH``, which only a query has:
    a ``CREATE TABLE ... AS SELECT`` came out as ``WITH ... CREATE ...``, which
    no engine parses, and ``UPDATE ... FROM`` or ``DELETE ... USING`` were left
    unmocked (#39)."""
    if isinstance(statement, (exp.Query, exp.Values)):
        return
    if isinstance(statement, exp.Command):
        kind = str(statement.this).upper()
    elif isinstance(statement, exp.Create):
        kind = f"CREATE {statement.args.get('kind') or ''}".strip()
    else:
        kind = statement.key.upper()
    inner = (
        statement.expression
        if isinstance(statement, (exp.Create, exp.Insert))
        else None
    )
    hint = (
        " To test the SELECT it runs, pass that SELECT on its own."
        if isinstance(inner, exp.Query)
        else ""
    )
    raise UnsupportedStatementError(
        "querytest tests SELECT statements (with or without WITH, set "
        "operations such as UNION, and VALUES), and this statement is "
        f"{kind}.{hint}"
    )


def _resolve_schema(label: str, schema: Any, dialect: str) -> dict[str, exp.DataType]:
    """Resolve one table's schema to ``{column: DataType}``.

    A type may be a `QueryTestType` member or a type string parsed in
    `dialect`. Anything else raises `SchemaTypeError` naming the table (as the
    user wrote its key), the column and the value; a sqlglot ``exp.DataType``,
    which schemas took before, gets a message spelling it as a string.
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
        if isinstance(value, QueryTestType):
            dtype = exp.DataType(this=value.value)
        elif isinstance(value, exp.DataType):
            raise SchemaTypeError(
                f"schemas key {label!r} column {column!r}: write the type as a "
                f"string, {value.sql(dialect=dialect)!r}, or as a QueryTestType "
                "member. Schemas don't take sqlglot DataType objects.",
                key=label,
                column=column,
                value=value,
            )
        elif isinstance(value, str) and value.strip():
            try:
                dtype = exp.DataType.build(value, dialect=dialect)
            except (sqlglot.errors.SqlglotError, ValueError):
                dtype = None
        if dtype is None:
            raise SchemaTypeError(
                f"schemas key {label!r} column {column!r}: {value!r} is not a SQL "
                "type. Give a QueryTestType member or a type string in the "
                f"{dialect} dialect, such as 'DECIMAL(18, 2)'.",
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
    mocks: Mapping[str, Sequence[Mapping[str, object]] | pd.DataFrame | pl.DataFrame],
    source_dialect: str | None = None,
    schemas: Mapping[str, Mapping[str, SchemaType]] | None = None,
) -> RewritePlan:
    """Analyse `sql` against `mocks`, returning a `RewritePlan`.

    Parses the query, finds its real-table references and matches them
    against the mocks. The mock CTEs are built later, by
    `RewritePlan.to_sql`, so a mock value that can't be rendered doesn't fail
    the analysis.

    Parameters
    ----------
    sql
        One SQL statement, in `source_dialect`.
    mocks
        Rows for each table to replace, keyed by the table's name as the query
        writes it, such as ``"analytics.events"``: a list of row dicts, or a
        pandas or polars DataFrame, as for `run_mocked`.
    source_dialect
        The dialect `sql` is written in: a dialect name such as
        ``"postgres"``, ``"bigquery"`` or ``"snowflake"``, optionally followed
        by settings. The user guide's Dialects page lists the names and
        settings. Left out, the `source_dialect` option (see `options`);
        with neither, `InvalidArgumentError`.
    schemas
        Column types for mocked tables, keyed like `mocks`: a type string read
        in `source_dialect`, or a `QueryTestType` member. A string may carry
        parameters (``"DECIMAL(18, 2)"``, ``"VARCHAR(10)"``, ``"INT[]"``),
        which the cast keeps.

    Returns
    -------
    RewritePlan
        What the rewrite would do, and the rewritten SQL on request.

    Raises
    ------
    InvalidArgumentError
        If `sql` isn't a string or `source_dialect` isn't a dialect name; the
        message suggests the nearest names.
    InvalidMocksError
        If `mocks` isn't a mapping of table names to sequences of rows or
        DataFrames.
    MockShapeError
        If a row's column name isn't a non-empty string, or a pandas
        DataFrame's column names repeat.
    InvalidSchemasError
        If `schemas` isn't a mapping of table names to column types.
    SchemaTypeError
        If a `schemas` entry isn't a SQL type.
    MockKeyError
        If a key of `mocks` or `schemas` isn't exactly one table name, or two
        keys of one argument name the same table.
    ParseError
        If `sql` can't be parsed in `source_dialect`.
    MultipleStatementsError
        If `sql` holds more than one statement.
    UnsupportedStatementError
        If `sql` is not a query: a ``CREATE TABLE ... AS``, ``INSERT``,
        ``UPDATE`` or other statement that isn't a ``SELECT``.
    """
    check_sql(sql, mocks)
    # DataFrames become rows here; everything after sees only row dicts.
    rows = check_mocks(mocks)
    check_schemas(schemas)
    source_dialect = resolve_source_dialect(source_dialect)
    check_dialect(source_dialect, "source_dialect")
    schemas = schemas or {}

    norm_mocks, mock_labels = _normalize_keys(rows, source_dialect, "mocks")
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

    return RewritePlan._create(
        tree,
        source_dialect,
        norm_mocks,
        norm_schemas,
        mocked_order,
        frozenset(passthrough),
        cte_names,
        mock_labels,
    )
