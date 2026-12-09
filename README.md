# querytest

Unit-test SQL queries by replacing real table references with CTEs built
from Python-supplied mock data. The rewritten query is self-contained, so
it runs against any DB-API connection — or just gets handed off to your
own engine as a string.

## Install

```bash
uv add "querytest[duckdb]"
```

The `duckdb` extra brings in DuckDB, which `run_mocked` uses when you don't
pass a connection. If you only render SQL (`render_mocked`, `analyze`), or
always pass your own `connection=`, plain `querytest` is enough: its one
dependency is sqlglot.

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

By default, `run_mocked` executes the rewritten query against a fresh in-memory
DuckDB connection, which is what the `duckdb` extra is for. Pass `connection=`
to run against your own DB-API 2.0 connection (Postgres via `psycopg`, SQLite
via the standard library, etc.) so dialect-specific functions and types behave
as they would in production.

## Time zones

The default DuckDB connection runs with its session time zone set to UTC,
whatever the machine's zone, so a test gives the same rows on a laptop and in
CI. The session zone matters for zone-aware timestamps: DuckDB's
`TIMESTAMPTZ`, which BigQuery `TIMESTAMP`, Postgres `TIMESTAMPTZ` and
Snowflake `TIMESTAMP_TZ` translate to. `DATE(ts)`, `EXTRACT(HOUR FROM ts)`
and `date_trunc` on one work in UTC, and it comes back as an aware `datetime`
in UTC. A `TIMESTAMP` without a zone does not depend on the session zone until
it is cast to `TIMESTAMPTZ`.

To use another zone, pass your own DuckDB connection with that zone set.
querytest runs the query on that connection itself, so its settings and its
`TEMP` tables apply:

```python
import duckdb

con = duckdb.connect()
con.execute("SET TimeZone = 'America/New_York'")
run_mocked(sql, mocks, "bigquery", target_dialect="duckdb", connection=con)
```

Any other connection you pass runs in whatever zone its session has; querytest
does not change it.

## Pinning column types with a schema

Without a schema, each mock value is emitted as a bare literal and the engine
infers its type. Pass `schemas` to pin a column's type: every value is then
wrapped in a `CAST`. A type is a `SqlglotType` member, a sqlglot
`exp.DataType`, or a type string read in `source_dialect`, so parameterized
types copied from `information_schema` work as written:

```python
from querytest import SqlglotType, run_mocked

run_mocked(
    "SELECT amount, placed_on FROM orders",
    mocks={"orders": [{"amount": "19.99", "placed_on": "2024-01-31"}]},
    schemas={"orders": {"amount": "NUMERIC(18, 2)", "placed_on": SqlglotType.DATE}},
    source_dialect="postgres",
    target_dialect="duckdb",
)
```

A schema is required for a mock with zero rows, and for a column whose values
are all `None`, a `date`, a `Decimal`, or a NaN or infinite float.

## Just the rewritten SQL

If you want the rewritten query as a string — for example, to run it from
R via reticulate, or hand it to a different engine — use `render_mocked`:

```python
from querytest import render_mocked

sql = render_mocked(
    "SELECT * FROM analytics.events",
    mocks={"analytics.events": [{"user_id": 1}]},
    source_dialect="postgres",
)
```

Pass `pretty=True` for multi-line SQL, handy for reading or for snapshot tests.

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

`plan.unused_schemas` likewise lists schema keys with no mock of that name.
Pass `strict=True` to `run_mocked` or `render_mocked` to turn an unused mock into an
`UnmockedTableError`, and an unused schema into an `UnusedSchemaError`, instead
of a silently wrong result. Passthrough tables are
always allowed — leaving real tables to resolve against your connection is a
supported workflow, not an error.

## How it works

`querytest` parses your SQL with `sqlglot`, finds every real-table
reference (CTEs already in the query are left alone), and rewrites the
query so each mocked table is replaced by an injected CTE built from the
mock rows. The output is a single self-contained statement — no temp
tables, no schema setup, no DB state to clean up.

Mocks are meant to be small. Every mock row becomes a line of SQL, so a
handful of rows that exercise the logic is the intended use. Rendering stays
fast well beyond that (10,000 rows take about a tenth of a second), but the
engine still has to run the statement, and some engines cap its size: SQLite
takes at most 500 rows in one mock (more raises `MockTooLargeError`), and
Snowflake and BigQuery recommend statements under 1 MB, a few thousand rows.
A mock of 100,000 rows or more draws a `LargeMockWarning`. To test against
that much data, load it into a table and leave the table unmocked.

## Dialect translation

Set `target_dialect` on `render_mocked` / `run_mocked` to translate a query from
its `source_dialect` to another engine — for example, write Postgres- or
Redshift-flavored SQL and run it against DuckDB. The conversion is delegated to
`sqlglot`'s transpiler, with a few targeted fixes where sqlglot would translate
unfaithfully. For instance, Postgres/Redshift integer division (`7 / 2 = 3`)
silently becomes true division (`3.5`) on DuckDB; querytest rewrites it to `//`
when it can prove the operands are integers (from your mock schemas or rows).

Where faithfulness can't be guaranteed — say a division on a passthrough table
whose column types are unknown, or a construct sqlglot itself reports it can't
translate faithfully (such as Snowflake's seeded `RANDOM(42)` on DuckDB) — the
construct is left as rendered and reported as a translation gap, instead of
sqlglot logging a warning. Pass
`strict_translation=True` to raise `UnfaithfulTranslationError` rather than
translate such a construct silently, or inspect
`analyze(...).translation_gaps(target)` to see them.

Translation fidelity is guarded by a stress-test suite that replays a catalog of
Postgres/Redshift constructs against DuckDB and compares results to *goldens*
authored from the real source engines. When comparing numeric results, floats
are treated as equal within a **relative tolerance of ~1e-9** — tight enough to
catch genuine divergence, loose enough to absorb floating-point representation
noise. Integers, decimals, strings, and timestamps are compared exactly.
