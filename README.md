# querytest

<p align="left"><img src="https://raw.githubusercontent.com/joekirincic/querytest-py/main/assets/logo.png" height="139" alt="" /></p>

[![CI](https://github.com/joekirincic/querytest-py/actions/workflows/ci.yml/badge.svg)](https://github.com/joekirincic/querytest-py/actions/workflows/ci.yml)
[![Docs](https://img.shields.io/badge/docs-site-blue)](https://joekirincic.github.io/querytest-py/)
[![PyPI](https://img.shields.io/pypi/v/querytest)](https://pypi.org/project/querytest/)
![Python versions](https://img.shields.io/badge/python-3.12%20%7C%203.13%20%7C%203.14-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](https://github.com/joekirincic/querytest-py/blob/main/LICENSE)

Unit-test SQL queries by replacing real table references with CTEs built
from Python-supplied mock data. The rewritten query is self-contained, so
it runs against any DB-API connection — or just gets handed off to your
own engine as a string.

Once the quick start below works, [Testing with
pytest](https://joekirincic.github.io/querytest-py/user-guide/testing-with-pytest.html)
shows how to set up a test suite: a shared `conftest.py`, `.sql` files, and CI.

## Install

```bash
uv add "querytest[duckdb]"
```

The `duckdb` extra brings in DuckDB, which `run_mocked` uses when you don't
pass a connection. If you only render SQL (`render_mocked`, `analyze`), or
always pass your own `connection=`, plain `querytest` is enough: its one
dependency is sqlglot. pandas and polars DataFrames work without an extra
(see [DataFrames](#dataframes)).

## Quick start

```python
from querytest import run_mocked

rows = run_mocked(
    "SELECT user_id, COUNT(*) AS n FROM analytics.events "
    "GROUP BY user_id ORDER BY user_id",
    mocks={
        "analytics.events": [
            {"user_id": 1},
            {"user_id": 1},
            {"user_id": 2},
        ],
    },
    source_dialect="postgres",
)
# [{'user_id': 1, 'n': 2}, {'user_id': 2, 'n': 1}]
```

With no `connection=`, `run_mocked` runs the rewritten query on a fresh
in-memory DuckDB database, which is what the `duckdb` extra is for. Because
querytest knows the SQL will meet DuckDB, it first translates the query from
your `source_dialect` to DuckDB, so your dialect's semantics carry over as far
as the translation can provide them: Postgres `7 / 2` is still `3`, and
BigQuery still sorts `NULL` first. Where the translation can't promise that, a
`TranslationGapWarning` names the construct (see
[Dialect translation](#dialect-translation)).

Pass `connection=` to run against your own DB-API 2.0 connection (Postgres via
`psycopg`, SQLite via the standard library, etc.) so dialect-specific functions
and types behave exactly as they would in production. The query is always
rendered in the dialect of the database it runs on, worked out from the
connection: DuckDB for a DuckDB connection, SQLite for a `sqlite3`
connection. Any other connection is taken to speak your `source_dialect`, and
nothing is translated.

## Time zones

The default DuckDB connection runs with its session time zone set to UTC,
whatever the machine's zone, so a test gives the same rows on a laptop and in
CI. The session zone matters for zone-aware timestamps: DuckDB's
`TIMESTAMPTZ`, which BigQuery `TIMESTAMP`, Postgres `TIMESTAMPTZ` and
Snowflake `TIMESTAMP_TZ` translate to. `DATE(ts)`, `EXTRACT(HOUR FROM ts)`
and `date_trunc` on one work in UTC, and it comes back as an aware `datetime`
in UTC. A `TIMESTAMP` without a zone does not depend on the session zone until
it is cast to `TIMESTAMPTZ`.

To use another zone, pass your own DuckDB connection with that zone set. It
is still DuckDB, so the query is translated to DuckDB exactly as for the
default connection; only the session differs. querytest runs the query on that
connection itself, not on a `cursor()` (which in DuckDB opens a fresh session
with default settings), so its settings and its `TEMP` tables apply:

```python
import duckdb

from querytest import mock_table, run_mocked

sql = "SELECT DATE(ts) AS d FROM e"
mocks = {
    "e": mock_table([{"ts": "2024-03-02 03:30:00+00"}], types={"ts": "TIMESTAMP"}),
}

run_mocked(sql, mocks, "bigquery")
# [{'d': datetime.date(2024, 3, 2)}]   UTC, as in BigQuery

con = duckdb.connect()
con.execute("SET TimeZone = 'America/New_York'")
run_mocked(sql, mocks, "bigquery", connection=con)
# [{'d': datetime.date(2024, 3, 1)}]   22:30 on 1 March in New York
```

Any other connection you pass runs in whatever zone its session has; querytest
does not change it.

Because the zone is the connection's, reading a local date or time from such a
value is not a translation gap. A source type that keeps each value's own UTC
offset is: Snowflake `TIMESTAMP_TZ`, T-SQL `DATETIMEOFFSET`, and Trino, Presto,
Athena and Oracle `TIMESTAMP WITH TIME ZONE` lose the offset in DuckDB's
`TIMESTAMPTZ`, so querytest reports one gap for the type wherever the query or
a mock's `types` uses it.

## Giving column types with `mock_table`

Without types, a column's type comes from its values. Integers, strings
and booleans are bare literals the engine types; a `float` is a `DOUBLE`, a
`date` a `DATE`, a naive `datetime` a `TIMESTAMP`, an aware one a
`TIMESTAMPTZ`, and a `Decimal` the narrowest `DECIMAL` that holds every value
of its column, each written as a `CAST`. (querytest-r makes an R `POSIXct` a
`TIMESTAMP` holding the UTC wall clock instead, because DuckDB's R driver
returns that as the same instant, while its Python driver returns a naive
`datetime`; see `docs/adr/0008-datetime-mock-types-differ-from-r.md`.)

To give a column its type, wrap that mock's rows in `mock_table` with
`types`. Every value of the column is then written as a `CAST` to the type. A
type is a type string read in `source_dialect`, so a type copied from
`information_schema` works as written, or a `QueryTestType` member. Mocks
that need no types stay plain rows or DataFrames:

```python
from querytest import QueryTestType, mock_table, run_mocked

run_mocked(
    "SELECT o.amount, o.placed_on, c.region "
    "FROM orders AS o JOIN customers AS c USING (id)",
    mocks={
        "orders": mock_table(
            [{"id": 1, "amount": "19.99", "placed_on": "2024-01-31"}],
            types={"amount": "NUMERIC(18, 2)", "placed_on": QueryTestType.DATE},
        ),
        "customers": [{"id": 1, "region": "EU"}],
    },
    source_dialect="postgres",
)
```

Types are needed for a mock with zero rows, for a column whose values are all
`None`, and for values querytest can't type: a `UUID`, a `timedelta`, a `list`
or `dict` (for an `ARRAY` or `STRUCT` column), or a column mixing kinds, such
as naive and aware datetimes. For values it can't type, one
`AmbiguousTypeError` names every such column and shows the
`mock_table(rows, types={...})` calls to start from. A mock with no rows or an
all-`None` column raises `MissingSchemaError`, for one of them at a time.
Under an `ARRAY` or `STRUCT` type, a list or dict is written as an array or
struct literal, so `None` inside it is `NULL`.

`mock_table` replaces the `schemas` argument of querytest 0.3: the
[changelog](https://github.com/joekirincic/querytest-py/blob/main/CHANGELOG.md)
shows how to move each use of it.

The rows decide which columns a mock has, and `types` entries for other
columns are ignored. So you can keep the types of your warehouse in one dict
and pass a table's whole entry, for a mock that fills in only the columns a
query reads. A small helper is all such a registry needs:

```python
from querytest import mock_table, run_mocked

WAREHOUSE = {
    "sales.orders": {
        "id": "BIGINT",
        "customer_id": "BIGINT",
        "amount": "DECIMAL(12,2)",
        "placed_at": "TIMESTAMP",
        "status": "VARCHAR",
    },
}


def typed(table, rows):
    return {table: mock_table(rows, types=WAREHOUSE[table])}


orders = [{"customer_id": 1, "amount": 10}, {"customer_id": 1, "amount": 5}]
run_mocked(
    "SELECT customer_id, SUM(amount) AS total FROM sales.orders GROUP BY customer_id",
    mocks=typed("sales.orders", orders),
    source_dialect="postgres",
)
# [{'customer_id': 1, 'total': Decimal('15.00')}]   amount is DECIMAL(12,2)
```

A `types` name types the column the query would resolve it to, so a registry
copied from Snowflake in upper case (`AMOUNT`) types lower-case rows
(`amount`). A mock with no rows takes every column in `types`, since it has
nothing else to take them from: `typed("sales.orders", [])` is the whole
table, empty. The [`mock_table`
reference](https://joekirincic.github.io/querytest-py/reference/mock_table.html)
gives the full rule: quoted names, MySQL, names as `information_schema` lists
them, and empty mocks.

The cost of ignoring names is that a misspelled one is ignored too, and its
column's type is inferred from its values. Printing the plan, or
`analyze(...).ignored_types`, shows what each mock ignored:

```python
from querytest import analyze, mock_table

analyze(
    "SELECT customer_id, SUM(amount) AS total FROM orders GROUP BY customer_id",
    {
        "orders": mock_table(
            [{"customer_id": 1, "amount": 10}],
            types={"customer_id": "BIGINT", "amout": "DECIMAL(12,2)"},
        ),
    },
    "postgres",
)
# <RewritePlan> source dialect: postgres
#   unused mocks: (none)
#   ignored types: `types` names that match no column of the mock's rows
#     orders: amout
#   mocked:       orders
#   passthrough:  (none)
#   CTEs:         (none)
```

When no name matches any of a mock's columns, it most likely has another
table's types, and running or rendering the query raises `MockShapeError`.

A mock column name is folded like an unquoted name in the query: on Postgres
`OrderId` is `orderid`. To mean a case-sensitive, quoted name, write the
double quotes into the key, as for a quoted table: `{'"OrderId"': 1}` is the
column `"OrderId"`.

## Bind parameters

Application SQL usually has placeholders. Pass their values as `params`:

```python
from querytest import run_mocked

run_mocked(
    "SELECT id FROM orders WHERE customer_id = %(customer_id)s ORDER BY id",
    mocks={"orders": [{"id": 1, "customer_id": 7}, {"id": 2, "customer_id": 8}]},
    source_dialect="postgres",
    params={"customer_id": 7},
)
# [{'id': 1}]
```

The values go to the driver's `execute` as given: a sequence for positional
placeholders, a mapping for named ones. When `run_mocked` translates the query,
it translates the placeholders too: on DuckDB `%(name)s` becomes `$name` and
`%s` becomes `?`; on SQLite `%(name)s` becomes `:name` and `%s` becomes `?`. On
any other connection the query keeps the placeholders you wrote. A driver such
as psycopg reads `%` as the start of a placeholder once it has parameters, so
querytest writes each `%` in a mock value as `%%`, which the driver turns back
into `%`; a literal `%` in your own SQL needs `%%` there, as it does in
production.

## Asserting on the result

`assert_query_result` runs the query and compares its rows with the ones you
expect. On a difference it raises `AssertionError`, which pytest shows with the
failure: the rows that differ, then the rewritten SQL that ran, with each mock
as one line, `<name> AS (<N mock rows>)`. The guide's [When a test
fails](https://joekirincic.github.io/querytest-py/user-guide/testing-with-pytest.html#when-a-test-fails)
shows one and how to read it.

```python
from querytest import assert_query_result

assert_query_result(
    "SELECT status, SUM(amount) AS total FROM orders GROUP BY status",
    mocks={
        "orders": [
            {"status": "paid", "amount": 10},
            {"status": "refunded", "amount": 7},
        ]
    },
    expected=[{"status": "paid", "total": 10}, {"status": "refunded", "total": 7}],
    source_dialect="postgres",
    ignore_row_order=True,
)
```

Numbers compare by value: a `COUNT(*)` equals `2` or `2.0`, and float
rounding is allowed, but an integer or decimal never matches a different
whole number (the [`assert_query_result`
reference](https://joekirincic.github.io/querytest-py/reference/assert_query_result.html)
gives the exact rule). Column names and their order must match, and so must
row order, unless you pass `ignore_row_order=True` (or `ignore_col_order=True`
for columns). An `expected` DataFrame (or `Rows`, below) has its column names
compared even when it has no rows; `expected=[]` checks only that there are no
rows. Like `run_mocked`, it takes `source_dialect` and `strict` from
`querytest.options()` when you leave them out, and is strict unless set
otherwise, so a mock that matches no table fails the test. It is the
counterpart of `expect_query_result()` in the R package.

## DataFrames

A mock, or `expected` in `assert_query_result`, can be a pandas or polars
DataFrame instead of a list of row dicts, and the rows that come back convert
to either:

```python
import pandas as pd

from querytest import run_mocked

events = pd.DataFrame({"user_id": [1, 1, 2], "amount": [10.0, None, 5.0]})

rows = run_mocked(
    "SELECT user_id, COUNT(amount) AS n FROM events "
    "GROUP BY user_id ORDER BY user_id",
    mocks={"events": events},
    source_dialect="postgres",
)
rows          # [{'user_id': 1, 'n': 1}, {'user_id': 2, 'n': 1}]
rows.columns  # ('user_id', 'n')
rows.to_pandas()
#    user_id  n
# 0        1  1
# 1        2  1
```

A missing value in a pandas DataFrame (`NaN`, `NaT`, `pd.NA`) is `NULL`, as
`None` is in a list of dicts, in a mock and in `expected` alike, and a numpy
value is its Python equivalent. In a polars DataFrame `null` is `NULL`, and a
float `NaN` stays `NaN`. The index is not part of the rows: call
`reset_index()` first to keep it. Column types come from the values, as for a
list of dicts, not from the dtypes, so an empty DataFrame needs `types`, as an
empty list does: `mock_table(frame, types={...})`. A pandas integer column with
a missing value holds floats, so it is a `DOUBLE` unless its dtype is the
nullable `Int64`.

A list of row dicts may hold numpy and pandas values too, such as rows from
`df.to_dict("records")`. querytest reads each as the Python value it stands
for: `np.int64(3)` is `3`, a `Timestamp` is a `datetime`, and `NaT` and
`pd.NA` are `NULL`. Three things differ from passing the DataFrame itself:

- **A float `NaN` is `NULL` only in a pandas DataFrame.** In a list of rows it
  is a value, so `x IS NULL` is false for it in a mock, and in `expected` it
  does not match a `NULL`. pandas marks a missing value with `NaN`, so pass
  the DataFrame itself, or write `None`.
- **Only a DataFrame cuts nanoseconds**, to microseconds, as a Python
  `datetime` holds no more. In a list of rows, a value with no exact Python
  equivalent, such as a timestamp with nanoseconds, is kept as it is, and a
  type given for its column with `mock_table` writes it as its own text: a
  DuckDB `TIMESTAMP_NS` column keeps the nanoseconds.
- **A float32 is the decimal it prints as only in a list of rows.**
  `np.float32(1.1)` there is `1.1`; in a DataFrame's float32 column it is
  `1.100000023841858`, the float32's exact value as a Python float.

`run_mocked` and `assert_query_result` return `Rows`, a list of row dicts: it
compares equal to a plain list, and indexing it gives a `dict`, so code
written for a list keeps working. It also holds the column names as
`columns`, even when there are no rows, and a slice keeps them. Each row is a
dict, so a query that returns two columns of the same name, such as `SELECT *`
of a join whose tables both have `id`, raises `InvalidArgumentError`: give
each its own name with `AS`.

An integer column with a `NULL` among its values comes out as pandas' nullable
`Int64`, not as `float64`, so no integer is rounded. A column with no values to
infer a type from, because there are no rows or every value is `NULL`, comes
out as `object` in pandas and `Null` in polars; name the types you need with
`dtypes` (for a pandas integer or boolean column that may hold a `NULL`, the
nullable `"Int64"` or `"boolean"`: numpy's `"int64"` raises for a `NULL`, and
its `"bool"` makes it `False`):

```python
import polars as pl

none = run_mocked(
    "SELECT user_id, COUNT(amount) AS n FROM events "
    "WHERE user_id > 10 GROUP BY user_id",
    mocks={"events": events},
    source_dialect="postgres",
)
none.to_polars(dtypes={"user_id": pl.Int64, "n": pl.Int64})  # 0 rows, both Int64
none.to_pandas(dtypes={"user_id": "Int64", "n": "Int64"})
```

querytest depends on neither library. It recognises a DataFrame without
importing pandas or polars, and `to_pandas()` and `to_polars()` import theirs
only when you call them.

DataFrames work with pandas 2.1 or later, numpy 1.26 or later and polars 1.22
or later; CI runs the tests on pandas 2.1, numpy 1.26 and polars 1.22, and on
the latest versions. Older versions are not supported: before polars 1.22,
`to_polars()` drops a timestamp's time zone, and before 1.2 polars reads a
`NULL` struct as a struct of `NULL`s; pandas before 2.1 has no wheels for
Python 3.12, the oldest querytest supports.

## Just the rewritten SQL

If you want the rewritten query as a string — for example, to run it from
R via reticulate, or hand it to your own engine — use `render_mocked`. It
rewrites, it does not translate: the SQL comes back in `source_dialect`.

```python
from querytest import render_mocked

sql = render_mocked(
    "SELECT * FROM analytics.events",
    mocks={"analytics.events": [{"user_id": 1}]},
    source_dialect="postgres",
)
```

Pass `pretty=True` for multi-line SQL, handy for reading or for snapshot tests.

To get the rewritten query in another dialect — say, DuckDB SQL to run
yourself — ask the plan for it with `analyze(...).to_sql("duckdb")` (see
[Dialect translation](#dialect-translation)).

## Inspect what happened

`analyze` returns a `RewritePlan` describing the rewrite *without* running it:
which tables were **mocked**, which were left as **passthrough** (resolved
against your real connection), and which mock keys went **unused** — a mock
that matched nothing, usually a typo. Call `to_sql()` on the plan to render the
rewritten statement.

```python
from querytest import analyze

plan = analyze(
    "SELECT * FROM analytics.events e JOIN dim_date d ON e.d = d.d",
    mocks={"analytics.events": [{"d": 1}]},
    source_dialect="duckdb",
)

plan.mocked        # frozenset({'analytics.events'})
plan.passthrough   # frozenset({'dim_date'})  — runs against the real connection
plan.unused_mocks  # frozenset()              — no dead mock keys
```

`plan.ignored_types` lists, for each mock made with `mock_table`, the `types`
names that matched no column of its rows; `plan.suggestions` maps each unused
mock to the table it was probably meant for; and `plan.mock_cte_names` maps
each mocked table to the CTE injected for it
(`{'analytics.events': '__qt_mock__analytics__events'}`), which is the name
an engine error mentions. `querytest.normalize_key(key, dialect)` gives the
normalized name a mock key matches by. Printing the plan shows the rest:

```python
from querytest import analyze

analyze("SELECT * FROM billing.invoices", {"invoices": [{"a": 1}]}, "postgres")
# <RewritePlan> source dialect: postgres
# ! unused mocks: invoices
#   These mock keys matched no table in the query. Usually a typo.
#   mock `invoices` matched no table; did you mean `billing.invoices`?
#   mocked:       (none)
#   passthrough:  billing.invoices
#   CTEs:         (none)
```

`run_mocked` and `render_mocked` are strict by default: an unused mock raises
`UnmockedTableError`, naming the table it was probably meant for, instead of
giving a silently wrong result. Pass `strict=False` to allow it, say to pass
one shared fixture dict to many tests. Passthrough tables are allowed when you
pass a `connection`: leaving real tables to resolve against it is a supported
workflow. With no
`connection`, the query runs on an empty in-memory DuckDB database where no
real table exists, so a table with no mock raises `PassthroughError` before
anything runs.

## Project-wide defaults

Set the arguments you would otherwise repeat on every call once, with
`querytest.options`, for example at the top of pytest's `conftest.py`:

```python
import querytest

querytest.options(source_dialect="postgres")
```

Then `source_dialect` can be left out: `run_mocked(sql, mocks)`. An argument
you pass always wins over its option, and an option you haven't set takes the
built-in default. The settings are `source_dialect` (unset: querytest never
guesses a dialect), `strict` (`True`), `strict_translation` (`False`), and
`connection`, a function that returns a DuckDB connection for the in-memory
database `run_mocked` opens when you pass none. `querytest.options` returns
the previous values, so it also works as a context manager:

```python
import querytest

with querytest.options(strict=False):
    ...  # unused mocks are allowed in this block only
```

The R package reads the same settings from `options(querytest.* = )`.

## Seeing the SQL that ran

When the database rejects the rewritten query, `run_mocked` raises
`ExecutionError`. Its message is the database's, with querytest's internal
mock CTE names translated back to your table names, plus a hint where
querytest can give one (a column no mock has, a function from another
dialect). The rewritten SQL is the error's `sql` attribute and is shown with
the traceback, so a failing test's output includes it; the driver's own
exception is `__cause__`.

`run_mocked` also logs the SQL it is about to run at DEBUG level on the
`querytest` logger. To see it for every failing test, including one whose
rows are simply wrong, turn that logger up in your `conftest.py`; pytest then
prints it under "Captured log call":

```python
import logging

logging.getLogger("querytest").setLevel(logging.DEBUG)
```

Pass `pretty=True` to `run_mocked` to log it over multiple lines.

## Errors

Every error querytest raises is a `QuerytestError`, so one `except` clause
catches every failure querytest can explain. Malformed input gets a specific
class: `ParseError` for SQL that doesn't parse, `InvalidArgumentError` for an
unknown dialect (with a suggestion: `"pg"` gives *Did you mean "postgres"?*),
`InvalidMocksError` for mocks of the wrong shape, `SchemaTypeError` (an
`InvalidSchemasError`) for a column type that isn't a SQL type,
`UnsupportedColumnError` for a mock value querytest can't write as
SQL, `PassthroughError` for a table with no mock when there is no
connection, and `ExecutionError` when the database rejects the rewritten
query. The [`QuerytestError`
reference](https://joekirincic.github.io/querytest-py/reference/QuerytestError.html)
lists every error, and which are also a `ValueError` or `TypeError`. The R package raises the same classes, as `querytest_parse_error` and so
on.

## How it works

`querytest` parses your SQL with `sqlglot`, finds every real-table
reference (CTEs already in the query are left alone), and rewrites the
query so each mocked table is replaced by an injected CTE built from the
mock rows. The output is a single self-contained statement — no temp
tables, no schema setup, no DB state to clean up.

querytest tests SELECT statements: a `SELECT` (with or without `WITH`), a
set operation such as `UNION`, or `VALUES`. `CREATE TABLE ... AS SELECT`,
`INSERT`, `UPDATE`, `DELETE` and other statements raise
`UnsupportedStatementError`; to test the `SELECT` a `CREATE TABLE ... AS` or
`INSERT` runs, pass that `SELECT` on its own. A table-valued function in
`FROM`, such as Postgres `generate_series`, is not a table and needs no mock.

Mocks are meant to be small. Every mock row becomes a line of SQL, so a
handful of rows that exercise the logic is the intended use. Rendering stays
fast well beyond that (10,000 rows take about a tenth of a second), but the
engine still has to run the statement, and some engines cap its size: SQLite
takes at most 500 rows in one mock (more raises `MockTooLargeError`), and
Snowflake and BigQuery recommend statements under 1 MB, a few thousand rows.
A mock of 100,000 rows or more draws a `LargeMockWarning`. To test against
that much data, load it into a table and leave the table unmocked.

## Dialect translation

`run_mocked` translates whenever the database it runs on speaks another
dialect than your query: with no `connection` (DuckDB), a DuckDB connection,
or a `sqlite3` connection. Only those two engines are recognized, because a
driver names a wire protocol, not a dialect: `psycopg` reaches Postgres,
Redshift and CockroachDB alike, so guessing from it could translate into the
wrong dialect without a word. Any other connection gets your SQL in
`source_dialect`.

To translate a query yourself, ask the plan: `analyze(...).to_sql("duckdb")`
renders it for DuckDB, and `analyze(...).translation_gaps("duckdb")` lists what
that translation could not keep faithful. `render_mocked` does not translate.

```python
from querytest import analyze

plan = analyze(
    "SELECT a / b AS q FROM t",
    mocks={"t": [{"a": 7, "b": 2}]},
    source_dialect="postgres",
)
plan.to_sql("duckdb")
# "WITH __qt_mock__t AS (SELECT 7 AS a, 2 AS b) SELECT a // CASE WHEN b = 0
#  THEN ERROR('division by zero') ELSE b END AS q FROM __qt_mock__t AS t"
```

The conversion is delegated to `sqlglot`'s transpiler, with a few targeted fixes where sqlglot would translate
unfaithfully. For instance, Postgres/Redshift integer division (`7 / 2 = 3`)
silently becomes true division (`3.5`) on DuckDB; querytest rewrites it to `//`
when it can prove the operands are integers (from your mocks' types or rows),
and makes a zero divisor raise, as it does in Postgres (DuckDB would return
`NULL` or infinity).

Other differences querytest fixes for a DuckDB target: a `DECIMAL` without a
precision gets the source engine's default instead of DuckDB's `DECIMAL(18,3)`
(BigQuery `NUMERIC` is `DECIMAL(38, 9)`); division by zero raises for
Snowflake and BigQuery too; BigQuery's and Snowflake's date arithmetic and
truncation on a `DATE` return a `DATE`; and BigQuery's Sunday-based `WEEK` is
kept in `EXTRACT` and `DATE_TRUNC`. Differences it can detect but not fix are
reported as translation gaps: Postgres and Redshift division with a `NUMERIC`
operand (a `DOUBLE` on DuckDB), Postgres `NUMERIC` without a precision
(unbounded), BigQuery `BIGNUMERIC`, a date format element sqlglot does not
translate (Postgres `to_char(d, 'Mon YYYY')`), Postgres `ROUND(x)` when `x`
may be a `double precision` (Postgres rounds those half to even), `HASH`,
Snowflake `FLATTEN`, `AT TIME ZONE` for SQLite, and a division whose divisor
could be zero but can't be tested without evaluating it twice (a bind
parameter, a subquery, `RANDOM()`).

Where faithfulness can't be guaranteed — say a division on a passthrough table
whose column types are unknown, or a construct sqlglot itself reports it can't
translate faithfully (such as Snowflake's seeded `RANDOM(42)` on DuckDB) — the
construct is left as rendered and reported as a translation gap, instead of
sqlglot logging a warning. When `run_mocked` translates and the translation
leaves gaps, it emits a `TranslationGapWarning` naming them, since you never
asked for a translation. Pass `strict_translation=True` to raise
`UnfaithfulTranslationError` instead, or inspect
`analyze(...).translation_gaps(dialect)` to see them without running anything.

Translation fidelity is guarded by a stress-test suite that replays a catalog of
Postgres/Redshift constructs against DuckDB and compares results to *goldens*
authored from the real source engines. When comparing numeric results, floats
are treated as equal within a **relative tolerance of ~1e-9** — tight enough to
catch genuine divergence, loose enough to absorb floating-point representation
noise. Integers, decimals, strings, and timestamps are compared exactly.
