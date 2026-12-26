# Changelog

All notable changes to querytest are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project
uses [Semantic Versioning](https://semver.org/) (pre-1.0: a minor bump may
break).

## [Unreleased]

## [0.4.0] - 2026-12-22

### Breaking

- **The `schemas` argument is removed** from `run_mocked`, `render_mocked`,
  `analyze` and `assert_query_result`. Column types now go with the mock they
  describe, through `mock_table` (below). There is no compatibility form:
  passing `schemas` at all, even `schemas=None`, by keyword or as `analyze`'s
  fourth argument, raises `InvalidArgumentError` (also a `TypeError`, as an
  unknown argument was) saying what to write, with `argument="schemas"`.
  (#109) To migrate, import `mock_table` from `querytest`, then:
  - For each table with a `schemas` entry, wrap its mock: write
    `mocks={"orders": mock_table(rows, types={"amount": "DECIMAL(12, 2)"})}`
    where you wrote `mocks={"orders": rows}, schemas={"orders": {"amount":
    "DECIMAL(12, 2)"}}`. With several tables, wrap each mock that had an
    entry and leave the others as they are.
  - An empty mock with its columns in `schemas` becomes
    `mock_table([], types={...})`.
  - One dict of types for many tables, passed whole as `schemas` (with
    `strict=False` so that unmocked tables didn't raise): look each mock up
    in it, `mock_table(rows, types=registry["orders"])`. Its entries for
    columns the rows lack are ignored. Drop `strict=False` if it was there
    only for the dict: `strict` now governs mocks only.
  - `analyze(sql, mocks, dialect, schemas)` becomes `analyze(sql, mocks,
    dialect)`; `render_mocked` and `assert_query_result` change as
    `run_mocked` does. A wrapper that forwards `schemas=None` must stop
    passing it.
- **`UnusedSchemaError` and `RewritePlan.unused_schemas` are removed.** Types
  can no longer name a table with no mock, so there is nothing for them to
  report. Delete an `except UnusedSchemaError` (importing it is now an
  `ImportError`) and checks of `plan.unused_schemas`; a misspelled table
  name in a registry lookup is the registry's own `KeyError`. For `types`
  names that matched no column, read `plan.ignored_types` (below). (#109)
- **A type for a column the rows lack is ignored**, where `schemas` raised
  `MockShapeError` for it. `MockShapeError` is raised instead when `types`
  names none of the rows' columns, and its `table` and `columns` then name
  the mock and those `types` names. (#109)
- **Messages that showed a `schemas={...}` to paste show the `mock_table`
  form**: `AmbiguousTypeError` prints
  `mocks={'orders': mock_table(rows, types={'id': '<TYPE>'})}`, and
  `MissingSchemaError` for an all-`NULL` column or an empty mock does the
  same. `SchemaTypeError.key` is the mock key when `analyze` raises it, and
  None when `mock_table` does. (#109)
- **`run_mocked` and `assert_query_result` return `Rows`, not a plain
  `list`.** `Rows` (below) is a subclass of `list[dict[str, Any]]` that
  compares equal to a list of the same dicts, so indexing, iterating, `len`,
  `==` against a list, `json.dumps`, pandas' and polars' own constructors and
  annotations of `list[dict[str, Any]]` keep working. Code that checks or
  serialises the exact type does not:
  - `type(rows) is list` is `False`.
  - `yaml.safe_dump(rows)` raises `RepresenterError`, and so does
    pytest-regressions' `data_regression.check(rows)`, which uses it.
  - A syrupy snapshot of the result is written `Rows([...])`, so a snapshot
    stored as `list([...])` no longer matches.
  - DeepDiff reports a `type_changes` difference between the result and a
    plain list of the same rows.
  - mypy reports `Incompatible types in assignment` when the variable that
    held the result is reassigned a list, as in `rows = [r for r in rows if
    ...]`, since its inferred type is `Rows`; a type checker's
    `assert_type(rows, list[dict[str, Any]])` fails too.
  - unittest's `assertEqual(rows, [...])` no longer shows its element-by-
    element list diff, only the two reprs (`assertListEqual` still does).

  To migrate, convert the result where the exact type matters:
  `rows = list(run_mocked(...))`. (#110)
- **In `assert_query_result`, an integer or decimal never matches a
  different whole number.** An integer or decimal compared with a float
  within the float tolerance (a relative 1.5e-8), so a result of
  `3000000040`, or a `DECIMAL` `3000000040`, matched an expected
  `3000000000.0`: the float a pandas integer column holds once it has a
  missing value, so a pandas `expected` let wrong IDs pass. Now a float
  against an integer or decimal is compared exactly when both are whole
  numbers (`2` still equals `2.0`, and `Decimal("5.00")` equals `5.0`) or the
  float is `NaN` or infinite, and within the tolerance otherwise, so float
  rounding (`7.000000000000001` for `7`) still matches. Integers and decimals
  with each other, and floats with floats, compare as before, so two whole
  floats still match within the tolerance: keep ID columns integers. Tests
  that passed in 0.3.0 and now fail are those that compared a whole number
  with a different whole float within the tolerance, which takes magnitudes
  above about 67 million (2**26): an ID or total off by a little, or an
  integer beyond 2**53 against the float nearest it (`9007199254740993`
  against `9007199254740992.0`); and a decimal beyond the range of a float
  against `inf`. Each was a pass on a different value. (#110)
- **A query that returns two columns of the same name raises
  `InvalidArgumentError`** (`argument="sql"`) from `run_mocked` and
  `assert_query_result`, on any connection, naming the repeated names. Each
  row is a dict, which held only the last of the values, so `SELECT * FROM
  orders o JOIN users u ON o.user_id = u.id` returned one `id` (the user's),
  and `SELECT a AS x, b AS x` returned `[{"x": b}]`, which an `expected` of
  that one column passed. Give each column its own name with `AS`. (#110)

### Changed

- **A failing `assert_query_result` shows the query, not the mock rows.**
  In the rewritten SQL that ends the message, each mock CTE is now one line,
  `__qt_mock__orders AS (<6 mock rows>)`, so the 30 lines go to the query's
  own CTEs and final `SELECT`. The heading says the mock rows are left out.
  The last line names the call that gives the full SQL, now even when no
  lines were cut, and an `analyze(...).to_sql(...)` call there includes
  `select_cte` when the test passed one. If the SQL can't be shortened this
  way, the message shows it as before. (#75)
- **`expected` of the wrong type raises `InvalidArgumentError`** in
  `assert_query_result`, a `QuerytestError` with `argument="expected"`,
  instead of a bare `TypeError`. It is also a `TypeError`, so
  `except TypeError` still catches it. (#110)
- **A dict of column lists gets a hint that fits.** Given as a mock or as
  `expected`, `{"user_id": [1, 1, 2]}` was told to wrap it in a list, which
  only led to `AmbiguousTypeError`; the message now says it needs one dict
  per row and shows the first. (#110)

### Added

- **`mock_table(rows, *, types=None)` attaches column types to a mock.** It
  takes a list of row dicts or a pandas or polars DataFrame and returns a
  `MockTable`, an immutable value holding a copy of the rows and the types;
  a value of `mocks` may be plain rows, a DataFrame or a `MockTable`, so
  only the mocks that need types are wrapped. `types` maps column names to a
  type string read in the source dialect or a `QueryTestType` member, as a
  `schemas` entry did. Both names are exported. (#109)
  - The rows decide which columns a mock has. Entries of `types` for other
    columns are ignored, so the types of a whole table can be passed for a
    mock with a few of its columns; a mock with no rows takes every column
    of `types`.
  - A `types` name types the column the query would resolve it to, as the
    source dialect folds column names: on Snowflake `AMOUNT` types `amount`,
    and on MySQL, Doris, StarRocks and SingleStore any case does. A name in
    double quotes is a quoted name, and a name as `information_schema`
    lists it also types the column whose exact name it is (on Postgres,
    `createdAt` types the row key `'"createdAt"'`). With no rows, names are
    used as written. Two names raise `InvalidSchemasError` only when just
    one of them could apply. The Notes of `mock_table`'s reference give the
    full rule.
  - `RewritePlan.ignored_types` lists, per mock, the `types` names that
    matched no column, and the printed plan shows them. An all-`NULL`
    column's `MissingSchemaError` suggests an ignored name a few edits away.
  - Only the entries that apply are read as types, so an ignored entry may
    hold a type querytest can't read, such as a Postgres enum. One that
    applies raises `SchemaTypeError` from `analyze`, naming the mock key; a
    value that is neither a string nor a `QueryTestType` member raises it
    from `mock_table`.
  - A `MockTable` holds a copy of its rows, lists and dicts in cells
    included, and two are equal only with their columns in the same order.
- **pandas and polars DataFrames are accepted as mocks and as `expected`**,
  wherever a list of row dicts is. querytest recognises a DataFrame by its
  class's module and converts it with `to_dict("records")` or `to_dicts()`,
  so it never imports pandas, polars or numpy and depends on neither. In a
  pandas DataFrame, `NaN`, `NaT` and `pd.NA` are `NULL` (so `NaN` in a pandas
  `expected` matches a `NULL` in the result), numpy values are their Python
  equivalents, and `Timestamp` and `Timedelta` are `datetime` and
  `timedelta`. In a polars DataFrame `null` is `NULL` and a float `NaN` stays
  `NaN`. A timestamp's nanoseconds are cut to microseconds, as a `datetime`
  holds no more. The index is not part of the rows. A pandas DataFrame whose
  column names repeat raises `MockShapeError`, where `to_dict` would drop
  columns. Column types come from the values, not the dtypes: an empty
  DataFrame mock needs `mock_table` types, as an empty list does, and a
  pandas integer column with a missing value is a `DOUBLE` unless its dtype
  is the nullable `Int64`. An `expected` DataFrame or `Rows` with no rows
  still has column names, and they must match the query's; `expected=[]`
  checks only that there are no rows, and a failing `expected` with no
  columns, such as `pd.DataFrame()`, says so. Supported: pandas 2.1 or
  later, numpy 1.26 or later, polars 1.22 or later (before 1.22,
  `to_polars()` drops a time zone; before 1.2, polars reads a `NULL` struct
  as a struct of `NULL`s). CI runs the tests on those versions and on the
  latest. (#110)
- **`Rows`, the result of `run_mocked` and `assert_query_result`**: a `list`
  of row dicts that compares equal to a plain list and also has:
  - `columns`, the column names, also when there are no rows, on any
    DB-API connection;
  - slices that keep the columns (an index still gives a `dict`), and
    `copy()`, `copy.copy` and pickling that keep them too;
  - `to_pandas(dtypes=None)` and `to_polars(dtypes=None)`, which import their
    library only when called. `dtypes` maps columns to the library's own
    types, for columns with no values to infer one from (an empty result, an
    all-`NULL` column); a name that is not a column raises
    `InvalidArgumentError` suggesting the one probably meant. `DECIMAL`
    values stay exact `Decimal` objects in pandas and are a `Decimal` column
    in polars.
  - in `to_pandas`, integers that stay exact: each column is built from the
    values with its `dtypes` entry, so `dtypes={"id": "Int64"}` keeps every
    integer, and with no entry an integer column with a `NULL` is pandas'
    nullable `Int64` (`UInt64` beyond it, Python ints in an `object` column
    beyond that) rather than `float64`, which would round integers beyond
    2**53. When pandas can't build a column with its `dtypes` entry,
    `InvalidArgumentError` names the column; for a `NULL` under a type with
    no missing value (`"int64"`) it says to use the nullable form
    (`"Int64"`). `"bool"` does not raise: pandas makes a `NULL` `False`, so
    use `"boolean"`. A time-zone type for a naive `TIMESTAMP` reads its
    values as wall-clock times in that zone in pandas, and as UTC in
    polars.
  - `InvalidArgumentError` from both conversions, naming the row and the
    keys that differ, for a row whose keys are not `columns` (a row edited
    or added by hand), where pandas and polars would drop or blank its
    values.

  Operations that build a new list (`rows + other`, `sorted(rows)`, a list
  comprehension) return a plain `list`, as for any `list` subclass. (#110)
- **For the R package only, not user API: `querytest.mocks.link_types`**,
  which says which `types` name types which column of a mock, by
  `mock_table`'s rule, without reading any type. It is not exported from
  `querytest`. To see which `types` names were ignored, read
  `plan.ignored_types` (above).
  `docs/adr/0012-link-types-is-a-contract-with-the-r-bridge.md` records what
  the R package may rely on in it and in the existing
  `querytest.matching.normalize_column`.

### Fixed

- **numpy and pandas values in a list of row dicts are read as Python
  values**, in a mock and in `expected`: a numpy scalar is its Python
  equivalent (on numpy 1.x too, whose bool scalar class has another name),
  `NaT` and `pd.NA` are `NULL`, and a `Timestamp` or `Timedelta`
  is a `datetime` or `timedelta`. Before, `pd.NaT` in a mock raised a bare
  `ValueError` and `np.int64(3)` needed a `schemas` entry. In `expected`,
  `np.int64(3)`, a `Timestamp` and `NaT` never matched the query's `3`,
  `datetime` and `NULL`. A value with no exact Python equivalent (a
  timestamp with nanoseconds, a `datetime64` in months, a structured numpy
  scalar) is kept, and a type given for its column with `mock_table`
  (#109) writes it as its own text, as a `schemas` entry did. A float `NaN`
  stays `NaN`, not `NULL`, as in a polars DataFrame: rows from
  `df.to_dict("records")` keep the `NaN` pandas uses for a missing value, so
  pass the DataFrame itself, or write `None`. The rows of a `mock_table` are
  read the same way, a DataFrame's by a DataFrame's rules. (#91)
- **A numpy array in a cell raises `UnsupportedColumnError`**, naming the
  table, row and column, in a list of rows or a DataFrame, in a
  `mock_table` too (in `expected`, `InvalidArgumentError`). Under a
  `schemas` entry it was written as its text, `'[1 2]'`. (#91)

## [0.3.0] - 2026-12-19

### Breaking

- **`SqlglotType` is renamed `QueryTestType`.** Write `QueryTestType.DATE`
  where you wrote `SqlglotType.DATE`, and import `QueryTestType` from
  `querytest`; the members are the same. There is no alias: the old name
  raises `ImportError` or `AttributeError`. The R package names the same
  thing `querytest_type()`.
- **A `schemas` entry can't be a sqlglot `exp.DataType` any more**, only a
  type string or a `QueryTestType` member. Write the type as a string:
  `"DECIMAL(18, 4)"` instead of `exp.DataType.build("DECIMAL(18, 4)")`. A
  `DataType` raises `SchemaTypeError`, whose message gives the string to
  write. `SchemaType` is `QueryTestType | str`.
- **`run_mocked` renders in the dialect of the database it runs on, worked out
  from the connection.** With no `connection` (an in-memory DuckDB database)
  or a DuckDB connection, that is DuckDB; with a `sqlite3.Connection`, SQLite;
  any other connection is taken to speak `source_dialect`, and nothing is
  translated. Before, `run_mocked` rendered in `source_dialect` unless told
  otherwise, so a Postgres, BigQuery or Snowflake query ran on DuckDB
  untranslated: sometimes an error, sometimes a silently wrong result that no
  strict flag caught (Postgres `7 / 2` returned `3.5`, BigQuery's
  `ORDER BY x` put `NULL` last). Now your dialect's semantics carry over as
  far as the translation provides them, and `strict_translation` applies. A
  source already in the engine's dialect is not translated. (#25)
- **`target_dialect` is removed from `run_mocked` and `render_mocked`.**
  Instead of `render_mocked(sql, mocks, "postgres", target_dialect="duckdb")`,
  write `analyze(sql, mocks, "postgres").to_sql("duckdb")`, and
  `.translation_gaps("duckdb")` on the same plan for what the translation
  could not keep faithful. For `run_mocked`, drop the argument: the
  connection decides the target. `RewritePlan.to_sql` and
  `RewritePlan.translation_gaps` keep their dialect argument. (#25)
- **`render_mocked` renders only in `source_dialect`, and no longer takes
  `strict_translation`.** It rewrites, it does not translate, so it has no
  translation gaps to be strict about. Drop the argument; for the check, use
  `analyze(...).translation_gaps(dialect)`. (#25)
- **Every argument of `run_mocked` and `render_mocked` after
  `source_dialect` is keyword-only.** A 0.2.0 call that passed the target as
  the fourth positional argument would otherwise have landed in `schemas`;
  it now raises `TypeError`. Name the arguments: `schemas=...`, `strict=...`.
  (#25)
- **A statement that is not a SELECT raises the new
  `UnsupportedStatementError`.** `CREATE TABLE ... AS SELECT` was rendered as
  `WITH ... CREATE ...`, which no engine parses, and `UPDATE ... FROM` and
  `DELETE ... USING` were left with the mock unapplied, so they ran against
  real tables. querytest tests SELECT statements: a `SELECT` (with or
  without `WITH`), a set operation or `VALUES`; for `CREATE ... AS SELECT`
  or `INSERT ... SELECT`, pass that `SELECT` on its own. See
  `docs/adr/0009-only-select-statements-are-tested.md`. (#39)

- **Malformed input raises querytest's own errors, all `QuerytestError`s.**
  Each new class matches one in the R package (#32, #48):
  - `ParseError` for SQL that doesn't parse, instead of sqlglot's
    `ParseError` or `TokenError`, which it keeps as `__cause__`. The message
    no longer carries sqlglot's terminal colour codes. It is also a
    `sqlglot.errors.ParseError`, so `except sqlglot.errors.ParseError` still
    catches it; `except sqlglot.errors.TokenError` no longer does.
  - `InvalidArgumentError` for an unknown dialect name, instead of
    `ValueError: Unknown dialect`, suggesting the nearest names (`"pg"` and
    `"Postgres"` suggest `"postgres"`, `"mssql"` suggests `"tsql"`), and for
    `sql` that isn't a string. It is also a `ValueError` and a `TypeError`,
    and carries `argument` and `dialect`. `RewritePlan.to_sql` and
    `translation_gaps` check their dialect the same way.
  - `InvalidMocksError` (a `ValueError`) for `mocks` that isn't a dict of
    lists of row dicts, instead of `KeyError` or `AttributeError`; and
    `MockShapeError` for a column name that isn't a non-empty string,
    instead of sqlglot's `ValueError`.
  - `InvalidSchemasError` (a `ValueError`) for `schemas` that isn't a dict,
    instead of `AttributeError`. `SchemaTypeError` is now a subclass.
  - `UnsupportedColumnError` (also a `TypeError`) for a mock value with no
    text that means its value: bytes, sets, and objects whose type defines
    neither `__str__` nor `__repr__`. Before, these raised
    `AmbiguousTypeError` without a schema, and with one were silently
    written as their Python repr (`b'x'`, `<object object at 0x...>`).
    Convert such values first. It carries `column` and `column_class`.

- **`strict` now defaults to `True` on `run_mocked` and `render_mocked`**,
  as it does in the R package. A mock key that matches no table raises
  `UnmockedTableError` and a `schemas` key with no mock raises
  `UnusedSchemaError` unless you pass `strict=False`. Before, both were
  silently ignored, and with no connection an unused mock usually surfaced
  as the engine's "table does not exist". To keep 0.2.0's behaviour, pass
  `strict=False`. (#28)
- **`run_mocked` with no `connection` refuses a query that reads a table
  with no mock**, raising the new `PassthroughError` before anything runs,
  instead of DuckDB's `CatalogException`. With a `connection`, passthrough
  tables are allowed as before. (#45)
- The strict-mode messages changed to the R package's wording, naming what
  each unused key was probably meant for. Code matching the old text
  (`"strict mode: schema keys with no mock of that name: ..."`) must be
  updated; better, read the new `unused` attribute. (#28)

- **An error from the database running the rewritten query is now an
  `ExecutionError`** (a `QuerytestError`), not the driver's own exception,
  which is kept as `__cause__`. `except duckdb.Error` (or your driver's
  class) around `run_mocked` no longer catches it; catch `ExecutionError`
  and read `__cause__` if you need the driver's. Opening the default
  connection is unchanged. (#33)

### Changed

- **`assert_query_result` takes the project-wide defaults**: left out,
  `source_dialect`, `strict` and `strict_translation` come from
  `querytest.options()`, as for `run_mocked`. `source_dialect` is optional
  when the option is set. (#46, #47)
- **The pytest guide and its example project use this release's API.** A
  `check_sql` fixture built on `assert_query_result` replaces the hand-made
  runners and the printed SQL; bind parameters go through `run_mocked`; the
  example of accepting a translation gap is a Postgres `NUMERIC` without
  precision, since time-zone reads are no longer gaps. CI runs the example
  project, in two time zones and with Postgres.
- **A user-guide page, What a passing test shows,** lists what a green test
  does not cover: the differences between engines that querytest corrects or
  reports, dialect by dialect, and where their behaviour comes from; result
  types that differ while values compare equal; session settings (time zone,
  collation); mocks standing in for the schema; and rows that can't expose a
  bug. Its examples live in `examples/passing-tests/`, and a test runs them.
  (#37)
- **Dialect arguments are documented by name, not as sqlglot dialects**, and
  a new user-guide page, Dialects, lists the names querytest accepts and the
  settings a name can carry after a comma
  (`"duckdb, normalization_strategy = case_sensitive"`).
- **The API reference documents each parameter, return value and error** of
  `run_mocked`, `render_mocked`, `analyze`, `RewritePlan.to_sql` and
  `RewritePlan.translation_gaps`. Summaries that were cut mid-sentence on the
  site are whole sentences, and `RewritePlan`'s page no longer shows the
  internal arguments `analyze` builds it with. The site's agent skill says to
  install `querytest[duckdb]`. (#40)
- **The default DuckDB connection's session time zone is now UTC.** Before,
  it was the machine's zone, so a `TIMESTAMPTZ` (what BigQuery `TIMESTAMP`,
  Postgres `TIMESTAMPTZ` and Snowflake `TIMESTAMP_TZ` translate to) was
  bucketed, extracted and returned in local time, and the same test gave
  different rows on a laptop and in CI: for `2024-03-01 23:30:00+00`,
  `DATE(ts)` was `2024-03-02` and `EXTRACT(HOUR FROM ts)` was `8` under
  `TZ=Asia/Tokyo`. Such a value now comes back as an aware `datetime` in UTC.
  To use another zone, pass your own DuckDB connection after running
  `SET TimeZone = '...'` on it; the query is translated to DuckDB for it just
  as for the default connection. (#26)
- `source_dialect` is optional on `analyze`, `render_mocked` and
  `run_mocked`: left out, it takes the `source_dialect` option, and with no option it is an
  `InvalidArgumentError` saying how to set one. `strict` and
  `strict_translation` default to None, meaning their options. (#46)
- The in-memory DuckDB database `run_mocked` opens when you pass no
  `connection` is now closed when the call returns. (#46)
- A `schemas` column the mock doesn't have raises `MockShapeError` in the R
  package's wording: every such column is named, with the mock column it was
  probably meant for, and the mock's columns are listed
  (`` `schemas` gives a type for a column that mock `orders` does not have:
  `amont` (did you mean `amount`?). Its columns are `amount`, `id`. ``). The
  error carries them as `table` and `columns`.
- **A mock column of floats is a `DOUBLE`.** A bare `0.1` was a `DECIMAL` in
  DuckDB (and a `NUMERIC` in Postgres), so `price * 3` came back as
  `Decimal('0.3')` rather than the float Python would give. Floats are now
  written as `CAST(0.1 AS DOUBLE)`, and a NaN or infinite float needs no
  schema entry. (#41)
- **querytest needs sqlglot 30.25.0 or later** (was 30.7.0). Older versions
  rendered a `TIMESTAMP` mock for SQLite as `CAST(... AS TIMESTAMP)`, which
  SQLite reads as a number, so `DATE()` of `2024-03-01 08:00:00` gave
  `-4707-06-09`; and before 30.24.0 sqlglot's own integer division to DuckDB
  rounded instead of truncating. CI now also tests every dependency at its
  floor. (#29)

### Fixed

- **Spark's `percentile` and `percentile_approx` got each other's answer.**
  Spark's `percentile` is exact and interpolates between values, and
  `percentile_approx` and `approx_percentile` return a value the data holds.
  sqlglot rendered the first as DuckDB's `QUANTILE`, which returns a value
  from the data, and the others as `APPROX_QUANTILE`, which interpolates: a
  Databricks query whose exact and approximate medians are 150 and 100
  returned 100 and 150. Each is now rewritten to the DuckDB function with
  Spark's semantics, `QUANTILE_CONT` and `QUANTILE_DISC`. (#80)

- **A DuckDB connection you pass now runs the query itself, not
  `connection.cursor()`.** In DuckDB, `cursor()` opens a new connection to the
  same database with default settings, so `SET TimeZone`, `TEMP` tables and
  `SET VARIABLE` values on your connection did not reach the query: a
  passthrough to a `TEMP` table failed with "Table ... does not exist". Other
  drivers still run on a cursor, which shares the connection's session. (#26)
- **On DuckDB 1.x, a query returning a `TIMESTAMPTZ` value raised**
  "Required module 'pytz' failed to import" unless pytz happened to be
  installed. The `duckdb` extra now installs pytz. DuckDB 2.x does not need
  it. (#26)
- **A `schemas` entry that is a mapping but not a `dict`** (a
  `MappingProxyType`, say) raised `SchemaTypeError`. Any mapping is accepted
  now, as it already was for `mocks` and their rows. (#31)
- **Time-zone translation gaps follow one rule.** sqlglot reported a gap for
  `EXTRACT` from a timestamp-with-zone only, so a first ordinary BigQuery or
  Postgres timestamp query on the default connection drew a
  `TranslationGapWarning` (and failed under `strict_translation=True`), while
  `DATE(ts)`, `CAST(ts AS DATE)` and `date_trunc`, which depend on the session
  zone in the same way, reported nothing. Now reading a local date or time
  from a value that holds an instant is never a gap: it happens in the
  session's time zone on both engines, and that zone is the connection's (UTC
  on the default one). A source type that keeps each value's own UTC offset,
  which DuckDB's `TIMESTAMPTZ` cannot (Snowflake `TIMESTAMP_TZ`, T-SQL
  `DATETIMEOFFSET`, Trino, Presto, Athena and Oracle `TIMESTAMP WITH TIME
  ZONE`), is one gap for the type wherever the query or a mock's schema uses
  it, whatever reads it. See
  `docs/adr/0004-time-zone-reads-and-translation-gaps.md`. (#50)
- **Translations that changed a query's result without a word are fixed or
  reported as gaps.** For a DuckDB target (#27):
  - Fixed: a `DECIMAL`/`NUMERIC` without precision gets the source engine's
    default instead of DuckDB's `DECIMAL(18,3)` (BigQuery `NUMERIC` is
    `DECIMAL(38, 9)`, so a `SUM` of 0.1234 and 0.0004 is 0.1238, not 0.123;
    Redshift and SQL Server `(18, 0)`, MySQL and Spark `(10, 0)`). Division by
    zero raises, as in Postgres, Redshift, Snowflake and BigQuery, where DuckDB
    returned infinity or `NULL`; the divisor is wrapped in a `CASE` when it
    can be zero and is safe to write twice (columns, literals, arithmetic,
    deterministic functions, plain aggregates). Any other divisor, such as a
    bind parameter, a subquery or `RANDOM()`, is a translation gap instead,
    since testing it would bind or evaluate it a second time. BigQuery's `DATE_ADD`, `DATE_SUB` and `DATE_TRUNC`
    and Snowflake's `DATEADD` and `DATE_TRUNC` on a `DATE` return a `DATE`,
    not a `TIMESTAMP`. BigQuery `EXTRACT(WEEK ...)` and `DATE_TRUNC(...,
    WEEK)` use BigQuery's Sunday-based week (or the day in `WEEK(<day>)`)
    instead of DuckDB's Monday-based one, and `EXTRACT(ISOWEEK ...)`, which
    DuckDB rejected, works.
  - Reported as translation gaps, so `strict_translation` raises on them:
    Postgres and Redshift division with a `NUMERIC` operand (it stays
    `NUMERIC` there and becomes a `DOUBLE` on DuckDB, so `NUMERIC(12, 2) / 3`
    differs after its 16th digit),
    Postgres `NUMERIC` without a precision (unbounded there), BigQuery
    `BIGNUMERIC`, a date format element sqlglot does not translate (Postgres
    `to_char(d, 'Mon YYYY')` printed `Mon 2024`), Postgres one-argument
    `ROUND` on an operand not provably `numeric` or integer (Postgres rounds a
    `double precision` half to even), `HASH`, Snowflake `FLATTEN` (rendered
    as SQL DuckDB cannot run), `AT TIME ZONE` for a SQLite target, and
    BigQuery or Snowflake date functions on an operand whose type querytest
    cannot see.
- **`None` inside a list or dict mock value is `NULL`.** Under an `ARRAY` or
  `STRUCT` schema, a nested value was cast from its Python repr, so `None`
  became the string `'None'` (or a conversion error in an `INT64` field). It
  is now written as an array or struct literal, typed for BigQuery
  (`ARRAY<STRING>['a', NULL]`). (#34)
- **A table-valued function in `FROM` is not a table.** `generate_series(1,
  3)` was reported as a passthrough table with an empty name, so a strict
  run failed, in querytest-r with an empty pair of backticks. It now reads
  no table, as `unnest(...)` already did. (#35)

### Added

- **The Dialects page says how well each dialect is supported**: run as
  written, checked against the engine (Postgres), checked against the
  documentation (Snowflake, BigQuery, Redshift) or translated only (every
  other dialect, including SQL Server and Databricks), with the known
  problems for each and what to do about them. (#93)

- **`assert_query_result(sql, mocks, expected, source_dialect, ...)`** runs
  the query with `run_mocked` and compares its rows with `expected`. On a
  difference it raises `AssertionError` with the rows that differ and the
  rewritten SQL that ran (its first 30 lines). Numbers compare by value,
  floats within a relative tolerance of about 1.5e-8; column names and their
  order, and row order, must match unless `ignore_col_order=True` or
  `ignore_row_order=True`; when only the order differs, the failure says so.
  It is strict by default and takes `run_mocked`'s other arguments by name.
  The counterpart of the R package's `expect_query_result()`. (#47)
- **`run_mocked(..., params=...)` passes bind parameters** to the driver's
  `execute`: a sequence for positional placeholders, a mapping for named
  ones. When the query is translated to DuckDB or SQLite, its placeholders
  are translated too (`%(name)s` becomes `$name` on DuckDB and `:name` on
  SQLite; `%s` becomes `?`; a numbered `$1` becomes `?1` on SQLite, so a
  sequence binds it by number wherever it is written, #73). On any other
  connection they stay as written,
  and for a driver of paramstyle `format` or `pyformat` (psycopg, psycopg2,
  PyMySQL) querytest writes each `%` in a mock value as `%%`, so the driver
  doesn't misread it. Without `params`, `execute` is called with the SQL
  alone, as before. (#30)
- `docs/adr/0005-bind-parameters.md` records how parameters and
  placeholders are handled.
- `TranslationGapWarning` (a `UserWarning`): when `run_mocked` translated a
  query to the dialect of the database it runs on and the translation left
  gaps, it warns, naming them, unless `strict_translation=True`, which raises
  `UnfaithfulTranslationError` as before. (#25)
- `docs/adr/0001-the-connection-decides-the-target-dialect.md` records the
  decision above.
- **querytest is a typed package** (PEP 561: it ships `py.typed`), so mypy
  and pyright use its annotations instead of reporting it as untyped. The
  annotations accept what the code always accepted: `mocks` and `schemas`
  are any `Mapping`, and a mock's rows any `Sequence` of mappings, so a `list`
  of `TypedDict` rows type-checks. `run_mocked` returns
  `list[dict[str, Any]]`. `QueryTestType` members such as `QueryTestType.DATE`
  are visible to type checkers. (#31)
- Exceptions `ParseError`, `InvalidArgumentError`, `InvalidMocksError`,
  `InvalidSchemasError` and `UnsupportedColumnError`, described under
  Breaking, so that `except QuerytestError` catches every failure querytest
  can explain. (#32, #48)
- `docs/adr/0002-error-classes-follow-the-r-package.md` records how the
  classes map to the R package's.
- `RewritePlan.suggestions`: each unused mock mapped to the passthrough
  tables it was probably meant for, as mock keys you could write
  (`{"invoices": ("billing.invoices",)}`), by the R package's rules. (#49)
- `RewritePlan` has a printed form listing its source dialect, unused mocks
  and schemas with suggestions, mocked and passthrough tables, and CTE names,
  as the R package's plan does. (#49)
- `UnmockedTableError.unused` and `UnusedSchemaError.unused`: the unused
  keys, normalized and sorted. `PassthroughError.passthrough`: the tables
  with no mock. (#28, #45)
- `docs/adr/0003-strict-by-default.md` records the decisions above.
- `ExecutionError` carries the rewritten SQL as `sql` and shows it in
  tracebacks and pytest failures, translates mock CTE names in the
  database's message back to table names, and adds hints (`hint`) where
  querytest can be sure, as the R package's `querytest_execution_error`
  does. (#33)
- `run_mocked` logs the SQL it is about to run at DEBUG level on the
  `querytest` logger. (#33)
- `querytest.options(...)` sets project-wide defaults for `source_dialect`,
  `strict`, `strict_translation`, and a `connection` factory for the default
  DuckDB database, the settings the R package reads from
  `options(querytest.* = )`. An argument you pass wins over its option. It
  returns the previous values and works as a context manager.
  `docs/adr/0006-project-wide-defaults.md` records the design. (#46)
- **`date`, `datetime` and `Decimal` mock values need no schema entry.** A
  `date` is a `DATE`, a naive `datetime` a `TIMESTAMP`, an aware one a
  `TIMESTAMPTZ` (querytest-r types an R `POSIXct` as a `TIMESTAMP`; see
  `docs/adr/0008-datetime-mock-types-differ-from-r.md`), and a `Decimal`
  column the narrowest `DECIMAL` that holds its values. Values querytest still can't type (a `UUID`, a `dict`, a mix of
  naive and aware datetimes) raise one `AmbiguousTypeError` naming every such
  column, with a `schemas={...}` to start from, instead of one column per run.
  (#41)
- **A mock column key written with double quotes is a quoted, case-sensitive
  name**: `{'"OrderId"': 1}` matches `SELECT "OrderId"` on Postgres, the way a
  quoted mock key names a quoted table. Bare keys, mixed-case ones included,
  are unchanged. (#12)
- `UnsupportedStatementError` (a `QuerytestError`), raised by `analyze` for a
  statement other than a SELECT. (#39)
- **`querytest.normalize_key(key, dialect)`**, public: the normalized name a
  `mocks` or `schemas` key matches tables by, as the plan's name sets report
  it. Raises `MockKeyError` for a key that isn't one table name. (#18)
- **`RewritePlan.mock_cte_names`**: a read-only mapping from each mocked
  table's normalized name to the CTE the rewrite injects for it, so an engine
  error naming `__qt_mock__analytics__orders` can be traced to
  `analytics.orders` without re-deriving the naming rule. (#18)

## [0.2.0] - 2026-12-06

The first release on PyPI. The entries below compare it with 0.1.0, which
was not published there.

### Breaking

These inputs used to be accepted and now raise. Each error message names
what to change.

- **DuckDB is now an optional extra, `querytest[duckdb]`.** Plain `querytest`
  installs sqlglot only. `run_mocked` with no `connection` still runs on an
  in-memory DuckDB database, so it needs the extra: without it, it raises a
  `ModuleNotFoundError` that names the extra and the `connection=`
  alternative. `analyze`, `render_mocked`, `RewritePlan` and `run_mocked`
  with your own connection never needed DuckDB and are unaffected. To keep
  the old behaviour, install `querytest[duckdb]`. (#4)
- **A mock or schema key that isn't exactly one table name** raises
  `MockKeyError` from `analyze` (and so from `render_mocked` / `run_mocked`).
  The key must be `[catalog.][schema.]table`, quoting any part that isn't a
  plain identifier. Keys that were silently reinterpreted before:
  `"raw orders"` (read as table `raw`), `"raw.orders AS o"`, `"raw.orders, x"`
  and `"raw.orders WHERE 1=1"` (all matched `raw.orders`),
  `"raw.orders.extra.x"` (a part was dropped), `"x()"`. Keys that already
  failed now fail with `MockKeyError` instead of `ValueError` or sqlglot's
  `ParseError`: `"raw."`, `""`, `"(SELECT 1)"`, `"1abc"`. `MockKeyError` is
  a `ValueError`, so existing `except ValueError` handlers still catch it.
- **Two keys of `mocks`, or two of `schemas`, that normalize to the same
  name** (`"Orders"` and `"orders"` on Postgres) raise `MockKeyError`. Before,
  the later key silently replaced the earlier one.
- **SQL holding more than one statement** (`"SELECT 1 FROM t; SELECT 2 FROM t"`,
  `"CREATE TEMP TABLE x AS ...; SELECT ..."`) raises `MultipleStatementsError`.
  Before, it was returned unrewritten and ran against real tables. A trailing
  `;`, repeated semicolons and trailing comments are not extra statements.
- **A NaN or infinite float in a mock column without a schema** raises
  `AmbiguousTypeError`. Before, `render_mocked` returned SQL with a bare
  `nan` / `inf` token, which the engine read as a column reference.
- **A NaN float in a schema'd column for a SQLite target** raises
  `AmbiguousTypeError`: SQLite cannot store NaN.
- **`strict=True` with a `schemas` key that has no mock of that name** raises
  the new `UnusedSchemaError`. Before, the schema was silently ignored.
- **`strict_translation=True` on a construct sqlglot reports it can't
  translate faithfully** (for example Snowflake `RANDOM(42)` to DuckDB, or
  `EXTRACT` from a `TIMESTAMPTZ`) raises `UnfaithfulTranslationError`. Before,
  sqlglot only logged a warning.
- **A mock of more than 500 rows rendered for a SQLite target** raises the
  new `MockTooLargeError`, naming the mock. SQLite allows 500 terms in a
  compound SELECT and a mock is one term per row, so such a mock never ran:
  it failed in SQLite with "too many terms in compound SELECT". What changes
  is that `render_mocked` and `RewritePlan.to_sql` now raise too. (#20)

### Changed

- **Rendering a mock is much faster and uses much less memory.** A mock of 20
  rows or more is written as text: each distinct cell value is rendered once
  by the target dialect's generator and the rows are joined as strings, where
  before every cell was a node in one large sqlglot tree. The SQL is the same,
  character for character, and every render checks itself against sqlglot's
  own output for a sample of rows, falling back to the tree if they differ.
  Needless deep copies on the tree path are gone too. A 10,000-row, 7-column
  mock renders in about 0.11 s (was 1.75 s) at about 26 MB of peak memory
  (was about 200 MB); 100,000 rows take about 1.4 s (was 20 s). (#19)
- `to_sql(pretty=True)` followed by `translation_gaps()`, which is what
  `render_mocked(pretty=True, strict_translation=True)` does, no longer
  renders the statement twice. (#19)
- An unaliased mocked table reference is now rendered with the table's own
  name as its alias: `FROM orders` becomes `FROM __qt_mock__orders AS orders`.
  The exception is a reference whose table name another source in the same
  scope also uses (`FROM a.orders, b.orders`): it stays unaliased, since a
  repeated alias is an error on Postgres.
- Columns qualified with a mocked table's schema or catalog
  (`analytics.orders.id`) are rendered with just the table name (`orders.id`),
  or with the mock CTE name when the reference stayed unaliased.
- Mock CTE names that would collide get a `_2`, `_3`, ... suffix, and
  characters that can't appear in a bare identifier become `_`. Ordinary
  names keep the `__qt_mock__<schema>__<table>` shape.
- Mock column names that can't be bare identifiers (a space, a leading digit,
  a keyword the target rejects) are now quoted. Case is still left to the
  engine's folding.
- A schema'd NaN or infinity renders as a string under the CAST, spelled for
  the target: `'NaN'` / `'Infinity'` / `'-Infinity'`, or `'NaN'` / `'inf'` /
  `'-inf'` for Snowflake. On SQLite, infinity renders as `9e999` / `-9e999`.
- Mock error messages name the mock key as you wrote it
  (`mock table 'analytics.events' ...`) instead of the internal
  `__qt_mock__analytics__events`. `AmbiguousTypeError` messages now name the
  mock and the column.
- For a cross-dialect render, sqlglot's "unsupported" messages are returned as
  translation gaps instead of being logged to the `sqlglot` logger.
- For a cross-dialect render, sqlglot now sees the types of mock columns (from
  the schema's CAST or the literal values), as it already did for typed
  literals. Where sqlglot's translation depends on an operand's type, the
  rendered SQL can differ accordingly. For example, Snowflake
  `DATE_TRUNC('month', ts)` on a `TIMESTAMP_TZ` mock column becomes
  `CAST(DATE_TRUNC('MONTH', ts) AS TIMESTAMPTZ)` on DuckDB, and BigQuery
  `FORMAT_DATE('%Y', d)` on a `DATE` mock column drops a redundant
  `CAST(d AS DATE)`.

### Fixed

- Rendering a mock was quadratic in its row count. 5,000 rows now render in
  about 0.1 s instead of more than two minutes. (#5)
- `SELECT orders.id FROM orders` and joins qualified the same way failed with
  "Referenced table orders not found". (#11)
- Distinct tables such as `a.b` and `a__b`, or a table and a CTE the query
  declares, could share a mock CTE name, which the engine rejected. (#8)
- Mock column names with spaces, leading digits or reserved words produced
  invalid SQL. (#6)
- NaN and infinity rendered as bare tokens with or without a schema. (#1)
- Mock errors named the internal mock CTE instead of your table. (#3)
- Duplicate-normalizing keys silently last-won and evaded `strict`. (#2)
- Malformed mock keys were parsed as SQL. (#9)
- Multi-statement SQL, and one statement followed by `;;` or a trailing
  comment, came back unrewritten. (#7)
- sqlglot's translation messages were missed for constructs on mocked columns
  (`EXTRACT(epoch FROM ts)` with a `TIMESTAMPTZ` schema entry), because sqlglot
  couldn't see the mock column's type. (#17)
- Typing a large mock for translation (integer division, #17) ran sqlglot's
  superlinear qualify/annotate over every UNION branch. A cross-dialect
  render of 10,000 rows took about 46 s and now takes under a second.
- Chained integer division translated to DuckDB (`a / b / c`,
  `sum(a) / count(*) / 2`) rewrote only the outermost `/` to `//` and left
  the inner one as float division, with no translation gap reported, so
  `strict_translation` did not catch it. Every level is now rewritten.

### Added

- Support for Python 3.12 and 3.13. Before, 3.14.3 or later was required.
- Schema types may be a `SqlglotType` member, a sqlglot `exp.DataType`, or a
  type string read in the source dialect, so parameterized types work:
  `"DECIMAL(18, 2)"`, `"VARCHAR(10)"`, `"TIMESTAMP(3)"`, `"INT[]"`. An entry
  that isn't a SQL type raises the new `SchemaTypeError`. The type alias
  `querytest.SchemaType` names the accepted forms. (#10)
- `RewritePlan.unused_schemas`: schema keys with no mock of that name. (#13)
- `pretty=True` (keyword-only) on `RewritePlan.to_sql`, `render_mocked` and
  `run_mocked` renders multi-line SQL. The default output is unchanged. (#14)
- `RewritePlan.translation_gaps()` includes sqlglot's own messages about
  constructs that may not keep their meaning in the target. (#15)
- `querytest.__version__`, read from the package metadata.
- `MockKeyError` carries `argument` (`"mocks"` or `"schemas"`) and `keys` (a
  tuple of the offending keys as written). `SchemaTypeError` carries `key`,
  `column` (None when the table's schema isn't a mapping) and `value`.
- Rendering a mock of 100,000 rows or more emits the new `LargeMockWarning`
  (a `UserWarning`), once per plan and mock: mocks are meant to be small. The
  render still happens. (#21)
- New exceptions, all subclasses of `QuerytestError`: `MockKeyError` (also a
  `ValueError`), `MockTooLargeError`, `MultipleStatementsError`,
  `SchemaTypeError` (also a `ValueError`), `UnusedSchemaError`.

## [0.1.0]

- Initial release (not published to PyPI).
