# Context — querytest

querytest unit-tests SQL by replacing real-table references with CTEs built
from Python-supplied mock data. This file is the project's glossary: the
ubiquitous language that code, tests, issues, and design docs should use.

## Glossary

**Query** — the SQL statement under test, supplied to `analyze` /
`render_mocked` / `run_mocked` as a string in a given source dialect. Exactly
one statement: stray semicolons and trailing comments are ignored, and a
second statement raises `MultipleStatementsError`. And a query: a `SELECT`
(with or without `WITH`), a set operation such as `UNION`, or `VALUES`;
`CREATE TABLE ... AS`, `INSERT`, `UPDATE`, `DELETE`, `MERGE` and the rest
raise `UnsupportedStatementError` (`docs/adr/0009-only-select-statements-are-tested.md`).

**Mock** — Python-supplied rows standing in for a table, with optional column
types. Keyed by a table name; the key is normalized before matching. The rows
are a list of row dicts or a pandas or polars DataFrame; a DataFrame becomes
row dicts first (`_frames.frame_rows`), recognised by its class's module so
that querytest never imports pandas, polars or numpy. A polars frame's values
are already Python's. A numpy or pandas value, in a pandas DataFrame or a list
of row dicts, is made the Python value it stands for when one means exactly
the same (`_frames.python_rows`); otherwise it is kept, and written as its own
text under a type given for its column. `NaT` and `pd.NA` become None. A float
`NaN` becomes None only in a pandas DataFrame, where it marks a missing value;
in a list of row dicts and in a polars frame it stays `NaN`. A DataFrame cuts
nanoseconds to microseconds, as Python's `datetime` holds no more; a list of
row dicts keeps them. A mock that needs types is a **Mock table**; any other is
its rows as they are.

**Mock table** (`MockTable`) — a mock's rows together with its column
**types**, made by `mock_table(rows, types=...)`: an immutable value holding a
copy of the rows (a DataFrame's records) and a read-only `types` mapping. Types
travel with the mock they describe, so no second argument keyed by the same
table names can fall out of step with `mocks` (the removed `schemas` argument
did, #109; `docs/adr/0010-types-travel-with-their-mock.md`). `mock_table`
checks what it can without the source dialect or the mock's key (rows of the
right shape; `types` a mapping of non-empty names to a `QueryTestType` member
or a non-blank string). Its rows' values are made Python values when the mock
is used (`_validate.check_mocks`), by the rules above, a DataFrame's by a
DataFrame's, so that a message about one names the mock's key; `analyze`
parses each type string in the source dialect. `types=None` and `types={}`
both mean none, and a `MockTable` can't wrap another.

**Types** (of a Mock table) — `types` maps a column name to a `QueryTestType`
member or a type string read in the source dialect; a string may carry
parameters (`DECIMAL(18, 2)`), emitted in the CAST as given. The rows decide
the columns: a `types` name applies to the row column it resolves to
(**Column name matching**), and is **ignored** when it resolves to none, so a
whole registry entry for a table can be passed for a mock with a few of its
columns. Ignored names are reported per mock by `RewritePlan.ignored_types`.
With no rows, every `types` name is a column, emitted as written: bare unless
written with literal double quotes, as a mock column name is. So the
exact-name match below has no counterpart there: an `information_schema` name
`createdAt` on an empty Postgres mock is the column `createdat` (which DuckDB,
ignoring case, doesn't mind), and a registry meant for an empty mock on a
case-sensitive engine writes it `'"createdAt"'`. Only the entries that apply
are parsed: a string that isn't a SQL type querytest can read (a Postgres
enum, `tsvector`) raises `SchemaTypeError` when it applies, and does nothing
in an ignored entry; for a mock with no rows every entry applies, and the
error says to give rows or leave that column out. Two names of which only one
could apply raise `InvalidSchemasError` (**Column name matching**).

**Column name matching** — a `types` name matches a row column when the query
would resolve both to the same column in the source dialect
(`matching.normalize_column`): each is read as a mock column name is emitted
(bare when it can be, quoted when it can't, quoted when written with literal
double quotes) and folded as the dialect folds column names. That is sqlglot's
identifier folding, as for mock keys, except for the MySQL family (MySQL,
Doris, StarRocks, SingleStore), which sqlglot folds as case-sensitive because
its table names can be, while its column names are case-insensitive, quoted or
not; querytest folds those to lower case. So on Snowflake `AMOUNT` matches
`amount`, on MySQL `Amount` does too, on Postgres `'"Amount"'` matches only a
row column `'"Amount"'`, on DuckDB (which folds quoted names too) it matches
`amount`, and on ClickHouse and Fabric only the same case matches. A name that
matches no column that way also matches a column whose exact name it is: read
as a quoted identifier (`matching.normalize_quoted_column`), as
`information_schema` lists names, so on Postgres a registry name `createdAt`
types the row key `'"createdAt"'`. In full, a name types, in this order of
preference, the row key written the same way, the column it resolves to read
bare, and the column it is the exact name of; each name types at most one
column and each column takes at most one name, so the bare reading wins where
both are possible, and every link is one the query could make. Of Postgres
rows with both `id` and `ID`, a type for `ID` goes to `ID`; a Postgres
registry with distinct columns `"Bb"` and `bb`, written `{"Bb": ..., "bb":
...}`, types each row column it names. Two names raise `InvalidSchemasError`
only when one of them can't apply: with rows, when they read the same bare and
quoted (`x` and `X` on DuckDB); with no rows, when they read the same bare,
since both would be emitted as that column. The row key's spelling is the
column's name. The rule is `mocks.link_types`, which links names to columns
without looking at a type; `mocks.match_types` calls it, then parses the
entries it linked. `link_types` and `normalize_column` are a contract with the
R bridge, not user API (`docs/adr/0012-link-types-is-a-contract-with-the-r-bridge.md`).

**Mock shape** — the ordered columns and resolved types a Mock resolves to,
after coherence checks. Columns come from the first row (or from `types`, when
there are no rows); a column's type is its matched `types` entry, or
*inferred* from its values when it has none (`cte.infer_type`): a bare
literal, no CAST, for integers, strings and booleans; a CAST to `DOUBLE` for
floats, `DATE` for dates, `TIMESTAMP` or `TIMESTAMPTZ` for naive or aware
datetimes, and the narrowest `DECIMAL` for Decimals. Produced by
`cte.resolve_mock` (from the types `mocks.match_types` matched) and consumed by
`cte.build_cte`. Its failure modes are `MockShapeError` (rows and types are
incoherent — a row's keys don't match, or `types` names none of the rows'
columns) and `MissingSchemaError` (a type can't be inferred — zero rows
without types, or an all-NULL column with no type; the message suggests an
ignored `types` name a few edits away, the only place such a near miss is
mentioned). Distinct from whether the mock's *values* can render, which
surfaces as one `AmbiguousTypeError` naming every column that needs a type,
at emission time.

**Mock column name** — a key of a mock row, emitted as the mock CTE's column
alias. Names are data, so one that can't be a bare identifier (a space, a
leading digit, a keyword the target rejects) is quoted. Otherwise it is
emitted bare, and a case-folding engine folds it as it would an unquoted name:
on Postgres a mock column `OrderId` is `orderid`, so the query's unquoted
`OrderId` matches it but a quoted `"OrderId"` does not. A key written with
literal double quotes (`'"OrderId"'`) is a quoted identifier, case-sensitive
where the engine is, as a quoted mock key names a quoted table.

**Rows** — what `run_mocked` and `assert_query_result` return: a `list` of
row dicts, equal to a plain list of the same dicts, that also carries the
result's `columns` from the cursor's description (so an empty result still
has them). A query that returns a name twice, such as `SELECT *` of a join
whose tables both have `id`, raises `InvalidArgumentError` naming it, as a row
dict could hold only one of the values. A slice is a `Rows` with the same
columns; `to_pandas` and `to_polars` convert it, importing their library only
then, with `dtypes` for columns that have no values to infer a type from; a
row whose keys are not `columns` (edited by hand) makes them raise rather
than drop or blank values. In `to_pandas`, an integer column with a `NULL` is
nullable `Int64` rather than `float64`.
(`docs/adr/0011-rows-is-a-list-that-knows-its-columns.md`)

**Expected** — the rows `assert_query_result` compares a result with: a list
of row dicts, a DataFrame or a `Rows`, read as a mock's rows are. A DataFrame
or `Rows` carries column names, compared with the result's even when there are
no rows; a plain `[]` has none and checks only that there are no rows. Numbers
compare by value (`assertions._same_number`): ints and `Decimal`s exactly with
each other, floats within `sqrt(machine epsilon)` relative, and a float with
an int or `Decimal` exactly when both are whole (or the float is NaN or
infinite), else within the tolerance; a `bool` is not a number
(`docs/adr/0007-assert-query-result.md`).

**Real table** — a table reference in the query. Each is either *mocked* or
left as *passthrough*. A table-valued function in `FROM`
(`generate_series(1, 3)`) is not one: it reads no table.

**Mocked table** — a real table whose normalized name matched a mock, so it is
replaced by an injected CTE. Reported by `RewritePlan.mocked`. The reference
keeps its alias, or takes the table's own name as one (`FROM orders` becomes
`FROM __qt_mock__orders AS orders`), so columns qualified with the table name
— or with its schema, `analytics.orders.id` — still resolve. When another
source in the same scope goes by the same table name (`FROM a.orders,
b.orders`), the reference stays unaliased and schema-qualified columns are
pointed at the mock CTE name instead, since a repeated alias is an error on
Postgres.

**Mock CTE name** — the name of the CTE injected for a mocked table:
`__qt_mock__` plus its normalized name with `.` as `__` and other characters
that can't be bare as `_`, and `_2`, `_3`, ... on a clash with another mock CTE,
a CTE the query declares, or a table it references. `RewritePlan.mock_cte_names`
maps each mocked table to it, so an engine error naming one can be traced back.

**Passthrough table** — a real table left untouched because no mock matched it.
It resolves against whatever connection runs the rewritten SQL. Passing some
tables through to a real database while mocking others is a supported
workflow, not an error. Reported by `RewritePlan.passthrough`.

**Default connection** — the in-memory DuckDB connection `run_mocked` opens
when no `connection` is passed (it needs the `querytest[duckdb]` extra). Its
session time zone is UTC, not the machine's, so a `TIMESTAMPTZ` is computed and
returned the same way wherever a test runs. A connection the caller passes
keeps its own session, time zone included, whatever dialect the query is
rendered in (a DuckDB connection gets DuckDB, like the default one). A DuckDB
connection runs the query itself, because DuckDB's `cursor()` opens a fresh
session with default settings; any other driver runs it on a cursor, which
shares the connection's session.

**Unused mock** (informally, *dead mock*) — a mock key that matched no table in
the query, usually a typo. Silent by default; it produces confidently-wrong
results because the intended substitution never happened. Reported by
`RewritePlan.unused_mocks`. This is a failure `strict` guards against.

**Normalized name** — the canonical qualified-name string used to match tables
against mock keys, produced by `matching.normalize_table` /
`normalize_key` (public as `querytest.normalize_key`, for wrappers that need
to match keys as querytest does; column names have no public counterpart, see
`docs/adr/0012-link-types-is-a-contract-with-the-r-bridge.md`). Folds case
per dialect (e.g. Postgres lowercases unquoted identifiers) and joins
catalog/db/table with dots. All four `RewritePlan` name sets report names in
this form.

**Mock key** — a key of `mocks`: exactly one table name,
`[catalog.][schema.]table`, quoting any part that isn't a plain identifier.
Anything else — an alias, a second table, a clause, a fourth part — raises
`MockKeyError` from `analyze`, as do two keys that normalize to the same
name.

**Unsupported value** — a mock value with no text that means its value
(bytes, a set, an object whose type defines neither `__str__` nor `__repr__`).
querytest writes a value as a literal, or under a CAST to its column's type as
its text, so it can write such a value neither way: `UnsupportedColumnError`,
raised when the mock is rendered. Distinct from an ambiguous value (a date, a
list), which a type in `types` makes writable.

**Large mock** — a mock of 100,000 rows or more. Mocks are meant to be small,
so rendering one draws a `LargeMockWarning`; the render still happens. Separate
from an engine's own limit: a SQLite target takes at most 500 rows in one mock
and raises `MockTooLargeError` beyond that.

**Rewrite Plan** (`RewritePlan`) — the result of analysing a query against a
set of mocks: the facts above (`mocked` / `passthrough` / `unused_mocks` /
`ignored_types`), the query's `cte_names`, plus `to_sql(target_dialect,
select_cte)`, which renders the rewritten, self-contained statement. Analysis
is lazy — the plan matches tables up front but builds the mock CTEs only when
`to_sql` is called, so inspecting which tables matched never depends on
whether the mock rows are renderable.

**Selected CTE** — a top-level CTE of the query, named via `select_cte` on
`to_sql` / `render_mocked` / `run_mocked`, whose rows the output returns
*instead of* the query's own final SELECT. The rewrite is a single swap: the
outermost query's body becomes `SELECT * FROM <cte>`, keeping every CTE
definition exactly as written (later CTEs simply go unreferenced). It is a
pure output rewrite — it never prunes analysis, so `unused_mocks` and
translation gaps still cover the whole query, including CTEs you didn't
select. Only top-level CTEs of a row-returning query (a `SELECT` or a set
operation) are selectable — reported by `cte_names`; nested CTEs and the
injected mock CTEs are not. Matching folds the name dialect-aware, like every
other identifier. `select_cte` naming an absent CTE (or any name when the
query has none) raises `UnknownCTEError`. Distinct from the SQL `SELECT`
keyword: it selects *which CTE* to read, not columns.

**cte_names** — the ordered top-level CTE names of the query, in declaration
order, as reported by `RewritePlan.cte_names`. The set of names `select_cte`
accepts. Computed from the parsed query before mock CTEs are spliced, so it
lists only the CTEs the user wrote.

**analyze** — the function that produces a `RewritePlan`. Pure: it never raises
on policy (passthrough, unused mocks, ignored types), only on genuine errors:
unparseable SQL, more than one statement (`MultipleStatementsError`), a bad
mock key (`MockKeyError`) or a bad type in a mock's `types`
(`SchemaTypeError`, or `InvalidSchemasError` for two names of one column).
`types` that names none of a mock's columns is found when the mock CTE is
built (`MockShapeError` from `to_sql`, like a row whose keys don't match),
not by `analyze`. Policy is the caller's to decide.

**Dialect** — a SQL dialect understood by sqlglot. `source_dialect` parses the
query. What it is rendered in depends on the entry point: `render_mocked`
renders in `source_dialect` (it rewrites, it does not translate);
`RewritePlan.to_sql(target_dialect)` renders in the dialect asked for, the one
place a caller names a target; `run_mocked` renders in the **engine dialect**.

**Engine dialect** — the dialect of the database `run_mocked` runs on, worked
out from the connection: DuckDB with no `connection` (an in-memory DuckDB
database) or a DuckDB connection, SQLite for a `sqlite3.Connection`. Any other
connection is taken to speak `source_dialect`: a driver names a wire protocol,
not a dialect, so querytest does not guess. A source already in the engine
dialect keeps its own dialect string, settings included. See
`docs/adr/0001-the-connection-decides-the-target-dialect.md`.

## Translation

**Translation** — rendering a Query from its `source_dialect` into a different
dialect: the engine dialect in `run_mocked` (in practice DuckDB or SQLite), or
the `target_dialect` given to `RewritePlan.to_sql`. Delegated entirely to sqlglot's
transpile: querytest parses in the source dialect and renders in the target,
adding nothing of its own to the conversion.

**Translation gap** — a construct that Translation renders *unfaithfully*, in
three tiers of increasing danger: **T1** — transpile or parse raises; **T2** —
the translated SQL is emitted but fails to execute on the target; **T3** — the
translated SQL executes yet is semantically divergent from the source. T3 is
silent and the highest priority: a test that passes against a T3-mistranslated
query is worse than one that errors.

`RewritePlan.translation_gaps(target)` reports the gaps querytest can detect,
and `strict_translation` raises `UnfaithfulTranslationError` on them: integer
divisions it can't prove integer, and every construct sqlglot's generator says
may not keep its meaning in the target (e.g. "RANDOM with seed is not supported
in DuckDB"), returned verbatim and deduplicated instead of being logged, and the
known differences querytest detects but cannot fix (`_differences.py`: Postgres
and Redshift `NUMERIC` division, `NUMERIC` without precision, BigQuery
`BIGNUMERIC`, untranslated date format elements, Postgres `ROUND` on a possible
double, `HASH`, Snowflake `FLATTEN`,
`AT TIME ZONE` for SQLite, a division by zero whose divisor can't be tested
without evaluating it twice).
**Time zones** follow one rule (`docs/adr/0004-time-zone-reads-and-translation-gaps.md`):
reading a local date or time from a value that holds an instant (Postgres
`TIMESTAMPTZ`, BigQuery `TIMESTAMP`, Snowflake `TIMESTAMP_LTZ`, ...) happens in
the session's time zone on both engines, so it is never a gap, and sqlglot's
message about `EXTRACT` from a `TIMESTAMPTZ` is dropped; a source type that keeps
each value's own offset (Snowflake `TIMESTAMP_TZ`, T-SQL `DATETIMEOFFSET`,
Trino, Presto, Athena and Oracle `TIMESTAMP WITH TIME ZONE`) loses it in the
translation, which is one gap for the type wherever the query or a mocked
column's type uses it (an ignored `types` entry reaches no SQL, so it is no
gap).
sqlglot sees mock columns' types (from the CAST to a given type or the literal
values)
for this, so a construct on a mocked column is flagged as it would be on a
typed literal. When
source and target are the same dialect nothing is translated, so there are no
gaps. When `run_mocked` translated to the engine dialect and the translation
left gaps, it emits a `TranslationGapWarning` naming them, since the caller
never asked for a translation; `strict_translation` raises instead.

**Remediation class** — how a Translation gap is resolved. **R0** faithful (no
gap). **R1** a sqlglot bug, fixable upstream. **R2** a sqlglot gap querytest can
close with its own rewrite. **R3** irreconcilable — the target has no faithful
equivalent, so the gap must be *surfaced*, never silently mistranslated.

**Golden** — the committed expected rows for a translation case, authored
offline by running the case against the real source engine (Postgres or
Redshift). Goldens are the oracle the DuckDB-only test suite compares against,
so users never need a source engine in their own pipelines.

**Option** — a project-wide default set with `querytest.options`
(`source_dialect`, `strict`, `strict_translation`, `connection`). An argument
left as None takes its option, and an unset option its built-in default; an
argument you pass always wins. The R package's `options(querytest.* = )` are the
same settings. `source_dialect` has no built-in default: unset, it is an error.

## Policy: `strict`

`strict=True`, the default on `render_mocked` / `run_mocked` (as in the R
package), means no mock you passed may go unused: it raises
`UnmockedTableError` when `unused_mocks` is non-empty (a mock you supplied
matched nothing), with its `unused` keys and a **suggestion**. `strict=False`
allows them. `strict` governs mocks only: ignored `types` entries never raise
(#109). Strict does **not** raise on passthrough tables; leaving real tables
unmocked is intentional. Callers
wanting finer policy inspect the `RewritePlan` directly (e.g.
`assert plan.mocked == {...}`, `assert not plan.passthrough`).

**Suggestion** — for an unused mock, the passthrough tables it was probably
meant for (`RewritePlan.suggestions`), as mock keys you could write: the first
rule that finds any wins — the same table name, the same name ignoring case, a
name a few edits away (none for names of three characters or fewer, one for
up to five, else two). For an all-NULL mock column with no type, the ignored
`types` names a few edits away, inside `MissingSchemaError` only. The rules
are the R package's.

**Execution error** — the database rejecting the rewritten query in
`run_mocked`: `ExecutionError`, carrying the SQL as `sql`, the driver's
exception as `__cause__`, and **hints**, said only where querytest can be sure
(a column no mock has, a function from another dialect, a passthrough table the
connection lacks, a value that can't be cast). Mock CTE names in the database's
message are translated back to table names. Opening the default connection is
not part of execution: its errors are not wrapped.

**Passthrough error** — `run_mocked` with no `connection` runs on an empty
in-memory DuckDB database, where a passthrough table can never resolve, so it
raises `PassthroughError` naming the tables (and suggestions) before running.
With a `connection`, passthrough tables are allowed.
