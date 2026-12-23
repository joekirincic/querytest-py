# Column types travel with their mock

Status: accepted, 2026-12-21. Issue #109. Amends ADR 0003, which describes
`strict=False` as the way to pass schemas for tables a test does not mock.

## Context

Column types were a second argument, `schemas`, keyed by the same table names
as `mocks`. The two dicts could fall out of step, and the package carried
machinery whose only job was to police that: `UnusedSchemaError` and
`RewritePlan.unused_schemas`, the case of `MockShapeError` for a type whose
column the rows lack, suggestions for schema keys, key normalisation for both
dicts, and a `strict` flag that meant two things.

The cost showed when a team kept one dict of column types for its warehouse.
Passed whole, it raised `UnusedSchemaError` for the tables a test did not
mock; ADR 0003's answer, `strict=False`, then met `MockShapeError` for every
column of the table that the mock's rows left out, which no flag allowed. A
large registry also made `analyze` slow (about 370 ms a call with 500 tables),
let an unparseable type in an unrelated table fail the test, and could report
a translation gap for a type on a table the test never mocked.

## Decision

- **Types are attached to the mock they describe**, with
  `mock_table(rows, *, types=None)`. It returns a `MockTable`, an immutable
  value holding a copy of the rows (a list of row dicts, or a pandas or
  polars DataFrame's records) and the types. A value of `mocks` may be plain
  rows, a DataFrame or a `MockTable`, so only the mocks that need types are
  wrapped. The name is `mock_table` and not `mock`, which would shadow
  `unittest.mock` in Python and `mockery::mock()` in R; the R package is to
  use the same name (querytest-r#107).
- **Row values are converted when the mock is used, not when it is made.**
  `mock_table` checks the rows' shape and keeps their values as given, with
  the DataFrame library they came from. When the mock is used, numpy and
  pandas values are read as Python values by the same rules as unwrapped
  rows and DataFrames (#91, #110), a DataFrame's by a DataFrame's rules, so
  a pandas `NaN` is still `NULL`. Converting there lets a message about a
  value name the mock's key, which `mock_table` doesn't know.
- **The rows decide which columns a mock has.** A `types` entry for a column
  the rows lack is ignored, so a whole registry entry for a table can be
  passed for a mock with a few of its columns. With no rows, every entry is a
  column: an empty table has nothing else to take its columns from.
- **A `types` name matches a column when the query would resolve both to
  the same column.** Each name is read as a mock column name is emitted
  (bare when it can be, quoted when it can't or when written in double
  quotes) and folded as the source dialect folds column names. That is
  sqlglot's identifier folding, the rule mock keys follow to match tables,
  with one exception: sqlglot folds the MySQL family (MySQL, Doris,
  StarRocks, SingleStore) as case-sensitive, because their table names can
  be, while their column names are case-insensitive on every server, quoted
  or not (MySQL's and StarRocks' and SingleStore's documentation; Doris's
  catalog looks columns up case-insensitively). querytest folds those column
  names to lower case. ClickHouse and Fabric stay case-sensitive, as their
  column names are. An upper-case registry copied from Snowflake types
  lower-case rows, and on Postgres a quoted `"Amount"` stays distinct from
  `amount`, as it would in the query. The row key's spelling is the
  column's name. A name applies to at most one column and a column takes at
  most one name, the one written the same way first, so of degenerate rows
  holding both `id` and `ID` on Postgres, a type for `ID` goes to `ID`.
- **A name also matches a column whose exact name it is.** A registry copied
  from `information_schema` lists resolved names: a Postgres column the
  query reads as `"createdAt"` is listed as `createdAt`, which read bare
  folds to `createdat` and would match nothing, silently dropping its type.
  So a name that matches no column by the rule above also matches a row
  column whose resolved name equals the name read as a quoted identifier.
  The bare reading wins where both are possible. Every link is still one the
  query could make: the name, read bare or quoted, resolves to that column.
  This goes a step beyond "the same folding as mock keys", in service of
  passing a registry entry from `information_schema` whole. Two names raise
  `InvalidSchemasError` only when one of them can't apply: with rows, when
  they read the same bare and quoted (`x` and `X` on DuckDB), not when they
  name different columns quoted (`"Bb"` and `bb` on Postgres); with no rows,
  when they read the same bare, since both would be emitted as that column.
  (Amended: the rule is `mocks.link_types`, which links names to columns
  with no types involved; `match_types` calls it, and the R bridge is to
  call it too. ADR 0012 records it as a contract with the bridge.)
- **Only the entries that apply are read as types.** Matching comes first,
  and then only the matched entries are parsed (all of them for a mock with
  no rows). A registry entry may name a column whose type querytest can't
  read, such as a Postgres enum or `tsvector`; failing on it would make the
  table's whole entry unusable for every test of that table. When such an
  entry applies, `SchemaTypeError` names the column and says to leave it out
  of the rows, or, for a mock with no rows, to give rows or leave it out of
  `types`.
- **Three safeguards, and no more.** `types` that names none of the columns
  of the rows raises `MockShapeError` when the mock is rendered, since a
  correct registry entry always overlaps the rows. (`analyze` doesn't build
  the mock CTEs, so it reports the names in `ignored_types` instead.) An
  all-`NULL` column's `MissingSchemaError` suggests an ignored `types` name
  a few edits away; a near miss is never raised or warned on its own,
  because a table may have both `start_at` and `started_at`. `RewritePlan.ignored_types` lists the ignored names per mock,
  and the printed plan shows them.
- **`schemas` is removed** from `run_mocked`, `render_mocked`, `analyze` and
  `assert_query_result`, with no compatibility form. Passing it, by keyword
  or as `analyze`'s fourth argument, raises `InvalidArgumentError`, also a
  `TypeError` as an unknown argument was, saying to write
  `mock_table(rows, types=...)` instead.
- **`UnusedSchemaError` and `RewritePlan.unused_schemas` are removed.** Types
  can no longer name a table with no mock.
- **`strict` governs mocks only.** ADR 0003's `strict=False` allowed unused
  mocks *and schemas*; now it allows unused mocks, and a registry needs no
  flag at all. Ignored `types` entries never raise. Mock tables shared by
  tests that read fewer tables still raise under `strict=True`: that is a
  separate decision (querytest-r#95).
- **querytest has no registry of its own.** A registry is an ordinary dict,
  looked up per mock: `mock_table(rows, types=WAREHOUSE["sales.orders"])`.
  The docs show a small helper that does so. Types are not read from a
  DataFrame's dtypes.

### What happens to the other classes

- `SchemaTypeError` keeps its meaning, a type that isn't a usable SQL type,
  now in a mock's `types`. `mock_table` raises it for a value that is
  neither a `QueryTestType` member nor a non-blank string, before the mock
  has a key, so `key` is None. `analyze` raises it for a string that is not a
  type in the source dialect, with `key` set to the mock key as written, but
  only for an entry that applies: an ignored entry is never parsed.
- `InvalidSchemasError` is no longer raised for a `schemas` container of the
  wrong shape, which is gone. It remains the base class of `SchemaTypeError`,
  as R gives a schema type error both classes, and is raised itself when two
  `types` names are one column and only one of them could apply (above).
- `MockKeyError` is raised for `mocks` keys only, so its `argument` is
  always `"mocks"`.

## The R and Python packages tell the same story

ADR 0001 keeps the public APIs identical, and querytest-r is to make the same
change, `mock_table(df, types = list(...))`, tracked in querytest-r#107.
Until then the R package has `schemas` and Python does not, and R's bridge,
which passes `schemas=` to `analyze`, fails against a release with this
change.

ADR 0002 gives each R condition class that Python can meet a Python class of
the same name. Removing `UnusedSchemaError` keeps to that rule rather than
breaking it: Python can no longer meet the situation at all. R raises
`querytest_unused_schema_error` from its own key checks; its mapping from the
Python name is now never used, and the class goes from R in querytest-r#107.
The other classes ADR 0002 lists keep their names, and `SchemaTypeError` is
still an `InvalidSchemasError`. ADR 0002's note that `MockKeyError.argument`
tells R which of `mocks` and `schemas` a bad key came from now has one
answer, `"mocks"`.

## Consequences

- Breaking for every caller of `schemas`. Each `schemas` entry moves onto
  the mock of the same table: `mocks={"orders": mock_table(rows,
  types={...})}`.
- A whole registry can be passed per mock, and `analyze` only ever sees the
  types of the tables a test mocks, so a large registry costs nothing, a bad
  type in an unrelated table can't fail a test, and a type on an unmocked
  table can't make a translation gap. A misspelled table name in the lookup
  is the registry's own `KeyError`.
- A misspelled `types` name for a column that has values is ignored, and the
  column's type is inferred, unless no other name matches either, when
  `MockShapeError` is raised. This is the price of passing a registry entry
  whole; `RewritePlan.ignored_types` keeps it visible.
- With a full registry entry, an empty mock has every column of the table
  while a non-empty one has only the columns of its rows.
- An empty mock's columns are its `types` names as written, read bare unless
  in double quotes, so the exact-name match has no counterpart there: on
  Postgres an `information_schema` name `createdAt` is the column
  `createdat` of an empty mock. DuckDB ignores case, so this shows only on a
  case-sensitive engine, such as the user's own Postgres; there, the
  registry writes the name `'"createdAt"'`, which types the row key
  `'"createdAt"'` of a non-empty mock too.
