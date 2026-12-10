# The connection decides the target dialect

Status: accepted, 2026-12-09. Supersedes the caller-facing `target_dialect`
argument of `run_mocked` and `render_mocked` (querytest 0.2.0). Issue #25.

## Context

In 0.2.0, `target_dialect` defaulted to `source_dialect`. `run_mocked` with no
connection runs on DuckDB, so Postgres, BigQuery or Snowflake SQL ran there
untranslated and could return silently wrong results (Postgres `7 / 2` gave
`3.5`). A first fix kept `target_dialect` and changed its default, which left
the caller able to name a target that contradicts the engine, and needed an
error for those combinations.

## Decision

- **`run_mocked` renders in the dialect of the database it runs on**, worked
  out from the connection: DuckDB with no connection or a DuckDB connection,
  SQLite for a `sqlite3.Connection`. Any other connection is taken to speak
  `source_dialect`, and nothing is translated. A source already in the engine's
  dialect keeps its own dialect string, settings included.
- **Only DuckDB and SQLite are detected.** Their connection classes identify
  the engine. Other drivers identify a wire protocol, not a dialect: psycopg
  reaches Postgres, Redshift and CockroachDB; pyodbc reaches anything. Guessing
  from them could translate into the wrong dialect without a word, which is the
  failure this decision exists to remove.
- **`render_mocked` does not translate.** It renders the rewritten query in
  `source_dialect`. Being able to transpile through it muddied its purpose, and
  with no translation it has no gaps, so it has no `strict_translation`.
- **`RewritePlan.to_sql(dialect)` and `RewritePlan.translation_gaps(dialect)`
  are the one explicit place to ask for another dialect.**
- `target_dialect` is removed from `run_mocked` and `render_mocked` with no
  deprecation period, and every argument after `source_dialect` is
  keyword-only, so a 0.2.0 call passing the target positionally fails instead
  of landing in `schemas`.
- Every translation `run_mocked` makes is implicit, so when one leaves gaps it
  emits a `TranslationGapWarning`; `strict_translation=True` raises instead.

## The R and Python packages tell the same story

The public R and Python APIs should be identical. querytest-r makes the same
change: the connection decides the target, by the same rule, and its
`render_mocked` does not translate.

## Consequences

- Breaking for 0.2.0 callers who pass `target_dialect`. They write
  `analyze(...).to_sql(dialect)` for SQL in another dialect, or pass a
  connection of the engine they mean.
- Running one dialect's SQL untranslated on DuckDB or SQLite is no longer
  possible through `run_mocked`; render with `render_mocked` and execute it
  yourself if that is really wanted.
- A new engine is supported by adding its connection class and dialect to the
  detection table, never by inferring from a generic driver.
