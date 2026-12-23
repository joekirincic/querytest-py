---
name: querytest
description: >
  Unit-test SQL queries from Python by replacing the tables they read with
  mock rows. Use when writing or reviewing tests of SQL with the querytest
  package (run_mocked, render_mocked, analyze, mock_table).
license: MIT
compatibility: Requires Python >=3.12.
---

# querytest

querytest rewrites a SQL query so that each table it reads is replaced by a
CTE built from Python rows, then runs it (on DuckDB by default) or returns the
SQL. The query under test stays exactly as it ships; only its inputs change.

## Installation

```bash
uv add --dev "querytest[duckdb]"     # or: pip install "querytest[duckdb]"
```

The `duckdb` extra is what `run_mocked` runs on when no `connection` is
given. Plain `querytest` is enough for `render_mocked` and `analyze`, or when
you always pass your own connection.

## Core pattern

```python
from querytest import run_mocked

rows = run_mocked(
    "SELECT user_id, COUNT(*) AS n FROM analytics.events "
    "GROUP BY user_id ORDER BY user_id",
    mocks={"analytics.events": [{"user_id": 1}, {"user_id": 1}, {"user_id": 2}]},
    source_dialect="postgres",
)
assert rows == [{"user_id": 1, "n": 2}, {"user_id": 2, "n": 1}]
```

- `source_dialect` is the dialect the SQL is written in. `run_mocked`
  translates the query to the engine it runs on (DuckDB with no `connection`
  or a DuckDB connection, SQLite for a `sqlite3` connection). Any other
  connection gets the query untranslated, in `source_dialect`.
- Mock keys are table names as the query writes them. `strict=True` is the
  default, so a mistyped key raises `UnmockedTableError`, naming the table it
  was probably meant for; `strict=False` allows unused mocks.
- With no `connection`, every table the query reads needs a mock: one without
  raises `PassthroughError`, since the in-memory database is empty.
- In `run_mocked` and `render_mocked`, arguments after `source_dialect` are
  keyword-only.

## Rules that save time

- **Column types.** Without types a column takes the type of its Python
  values (`float` DOUBLE, `date` DATE, `datetime` TIMESTAMP or TIMESTAMPTZ,
  `Decimal` the narrowest DECIMAL); a string is text. Give the real types by
  wrapping that mock's rows: `{"orders": mock_table(rows, types={"amount":
  "NUMERIC(10, 2)", "created_at": "TIMESTAMPTZ"})}`, read in
  `source_dialect`. Required for values querytest can't type (a UUID, a
  dict), where `AmbiguousTypeError` names every such column, and for a mock
  with no rows or an all-`None` column, where `MissingSchemaError` names one
  at a time. `schemas=` was removed in favour of
  `mock_table`; passing it raises `InvalidArgumentError`.
- **A registry of types.** `types` entries for columns the rows lack are
  ignored, so a table's whole entry from one dict of warehouse types can be
  passed: `mock_table(rows, types=WAREHOUSE["sales.orders"])`. A mock with
  no rows takes every column of `types`, each name as written (bare unless
  in double quotes). With rows, a name types the column the query would
  resolve it to (Snowflake `AMOUNT` types `amount`). If no name
  matches, `MockShapeError`; a misspelled name is ignored silently, so check
  `analyze(...).ignored_types`.
- **Translation gaps.** When a construct may not keep its meaning on the
  engine, `run_mocked` warns with `TranslationGapWarning`;
  `strict_translation=True` raises `UnfaithfulTranslationError` instead.
- **Time zones.** The default DuckDB connection is UTC. A DuckDB connection
  you open uses the machine's zone: run `SET TimeZone = 'UTC'` on it.
- **Your own database.** Pass `connection=` (any DB-API 2.0 connection).
  With psycopg, open it with `autocommit=True`, or one failing query aborts
  the transaction for every later test. Unmocked tables are read from it.
- **Rows compare in order.** Give the query an `ORDER BY`, or sort the rows
  before comparing.
- **How `assert_query_result` compares.** Float rounding passes, but an
  integer or decimal never matches a different whole number. Two floats
  compare within a relative 1.5e-8 even when both are whole, so keep ID
  columns integers. An `expected` DataFrame or `Rows` has its column names
  checked even with no rows; `expected=[]` checks only that there are none.
- **One name per column.** A query that returns two columns of the same name
  (`SELECT *` of a join whose tables both have `id`) raises
  `InvalidArgumentError`: alias them with `AS`.
- **Just the SQL.** `render_mocked` returns the rewritten query in
  `source_dialect` and never translates; `analyze(...).to_sql("duckdb")`
  renders it for another dialect.
- **One CTE.** `select_cte="name"` returns the rows of that top-level CTE
  instead of the final `SELECT`.
- **DataFrames.** A mock, or `expected`, can be a pandas or polars DataFrame
  instead of a list of row dicts. In pandas, `NaN`, `NaT` and `pd.NA` are
  `NULL`; in polars, `null` is `NULL` and `NaN` stays `NaN`. In a list of
  row dicts, numpy and pandas values work and `pd.NaT`/`pd.NA` are `NULL`,
  but a float `NaN` stays `NaN`: when it means `NULL`, pass the pandas
  DataFrame itself, not `df.to_dict("records")`, or write `None`. A DataFrame
  cuts nanoseconds; a list of row dicts keeps them under a type such as
  DuckDB's `TIMESTAMP_NS`, given with `mock_table`. The same holds for the
  rows in a `mock_table`. The result converts back with `rows.to_pandas()`
  or `rows.to_polars()`; pass `dtypes={"col": type}` for columns with no
  rows or only `NULL`s. An integer column with a `NULL` is pandas' `Int64`;
  in `dtypes`, use `"Int64"` and `"boolean"` where a `NULL` may be (`"int64"`
  raises for one, `"bool"` makes it `False`). A pandas mock column of
  integers with a missing value is a `DOUBLE` unless its dtype is `Int64`.
  querytest does not depend on either library; DataFrames need pandas 2.1+,
  numpy 1.26+ and polars 1.22+ (older polars drops a time zone in
  `to_polars()`).

## API

- `run_mocked(sql, mocks, source_dialect, *, strict, strict_translation,
  select_cte, connection, params, pretty)`: run the
  rewritten query and return its rows as `Rows`, a `list` of dicts that
  compares equal to a plain list and also has `columns`, `to_pandas(dtypes)`
  and `to_polars(dtypes)`. `params` holds the values for the query's
  placeholders, passed to the driver as given.
- `assert_query_result(sql, mocks, expected, source_dialect, *, ...,
  ignore_row_order, ignore_col_order)`: run it and assert the rows equal
  `expected`; a failure shows the rows that differ and the SQL that ran,
  each mock CTE as one line, `<name> AS (<N mock rows>)`, and names the call
  that gives the full SQL. Returns the rows as `run_mocked` does.
- `render_mocked(sql, mocks, source_dialect, *, strict, select_cte,
  pretty)`: the rewritten SQL, in `source_dialect`.
- `analyze(sql, mocks, source_dialect)`: a `RewritePlan` with `mocked`,
  `passthrough`, `unused_mocks`, `ignored_types`, `cte_names`,
  `to_sql(dialect)` and `translation_gaps(dialect)`.
- `mock_table(rows, *, types)`: a `MockTable`, rows (a list of dicts or a
  DataFrame) with column types, as a value of `mocks`.
- `QueryTestType`, `SchemaType`: the types `types` accepts.
- Errors subclass `QuerytestError`; warnings are `TranslationGapWarning` and
  `LargeMockWarning`.

## More

- Get started: https://joekirincic.github.io/querytest-py/user-guide/get-started.html
- Testing with pytest: https://joekirincic.github.io/querytest-py/user-guide/testing-with-pytest.html
- Mocks and column types: https://joekirincic.github.io/querytest-py/user-guide/mocks-and-column-types.html
- Recipes: https://joekirincic.github.io/querytest-py/user-guide/recipes.html
- Dialect names: https://joekirincic.github.io/querytest-py/user-guide/dialects.html
- What a passing test shows: https://joekirincic.github.io/querytest-py/user-guide/what-a-passing-test-shows.html
- Reference: https://joekirincic.github.io/querytest-py/reference/
