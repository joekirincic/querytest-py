# Time-zone reads and translation gaps

Status: accepted, 2026-12-10. Issue #50.

## Context

sqlglot's DuckDB generator flags every `EXTRACT` from a `TIMESTAMPTZ` or
`TIMESTAMPLTZ` as "may produce different results due to timezone handling
differences", and no other construct with the same dependence on the session
time zone (`DATE(ts)`, `CAST(ts AS DATE)`, `date_trunc`, `TO_CHAR`, ...).
querytest returned that message as a translation gap, so since
`TranslationGapWarning` (ADR 0001) an ordinary BigQuery or Postgres
timestamp query on the default connection warned, and failed under
`strict_translation=True`, even though the default connection is UTC and gives
BigQuery's answer, while the other constructs passed silently.

## Decision

One rule for every read of a local date or time from a timestamp-with-zone:
it is a translation gap only when the source type keeps something the
target's type does not.

- **A value that holds an instant is read in the session's time zone, on the
  source engine as on DuckDB.** Postgres and Redshift `TIMESTAMPTZ`, BigQuery
  `TIMESTAMP` (whose functions default to UTC), Snowflake `TIMESTAMP_LTZ`,
  Spark and Databricks `TIMESTAMP`. The answer depends on the session zone,
  which belongs to the connection, not to the translation: the default
  connection is UTC, and a caller who means another zone passes a DuckDB
  connection set to it. None of these is a gap, and sqlglot's `EXTRACT`
  message is dropped.
- **A type that keeps each value's own UTC offset or zone loses it.**
  Snowflake `TIMESTAMP_TZ`, T-SQL `DATETIMEOFFSET`, and Trino's, Presto's,
  Athena's and Oracle's `TIMESTAMP WITH TIME ZONE` read local dates and times
  in each value's own offset; DuckDB's `TIMESTAMPTZ` keeps only the instant.
  That is one gap, for the type, reported whenever the query (a `CAST` or
  typed literal) or a mock's schema uses it, whatever later reads it, and not
  when the target type keeps an offset too. (Amended for #109: a mock's
  types are its `mock_table` `types`, and an entry ignored because the rows
  lack its column reaches no SQL, so it is no gap; see ADR 0010.)

## Consequences

- A user who turns on `strict_translation` is told about every construct with
  a given dependence or none of them, never one in four.
- A caller's own DuckDB connection left in the machine's zone gives the
  machine's answer for BigQuery SQL without a gap. That is the documented
  way to choose a zone, so it is not reported.
- A passthrough column of an offset-keeping type is not seen, since querytest
  does not know its type.
- The engines' behaviour above is from their documentation; querytest's
  tests check the rule and DuckDB's side, not Snowflake, SQL Server, Trino,
  Presto, Athena or Oracle themselves.
