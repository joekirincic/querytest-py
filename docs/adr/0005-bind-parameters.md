# Bind parameters go to the driver; placeholders follow the translation

Status: accepted, 2026-12-10. Issue #30.

## Context

Application SQL has placeholders, and `run_mocked` had no way to pass their
values, so a backend developer could not test most of their queries with it.
The workaround was to render the SQL and execute it by hand, which loses
`run_mocked`'s translation, its strict checks and its choice of connection.

## Decision

- **`params` is a keyword-only argument of `run_mocked`,** after `connection`,
  default `None`. It is passed to the driver's `execute` unchanged: a
  sequence for positional placeholders, a mapping for named ones. querytest
  does not read, count or check the values; a mismatch is the driver's error.
- **With `params=None`, `execute` gets the SQL alone,** as before. Some drivers
  read `%` in the SQL only when they are given parameters.
- **Placeholders follow the translation.** When `run_mocked` translates the
  query (to DuckDB or SQLite, decided by the connection; ADR 0001), sqlglot
  translates its placeholders with the rest of it: `%(name)s` to `$name` on
  DuckDB and `:name` on SQLite, `%s` to `?`. A numbered `$1` stays `$1` on
  DuckDB and becomes `?1` on SQLite, which binds by number: a sequence gives
  `$1` its first value wherever it is written, and a mapping keyed `"1"`
  works too. (Amended for #73: sqlglot's own output for SQLite is `@1`, a
  parameter *named* "1", which `sqlite3` binds to a sequence by order of
  appearance and refuses from Python 3.14. querytest rewrites it.) On any other connection nothing is translated,
  so placeholders reach the driver as written.
- **`%` in mock values is doubled for a driver that reads `%`.** A driver of
  DB-API paramstyle `format` or `pyformat` (psycopg, psycopg2, PyMySQL) treats
  every `%` in SQL it is given parameters for as a placeholder or an escape,
  and turns `%%` into `%`. querytest writes the mock literals, so when such a
  driver gets `params`, it writes each `%` in a mock value as `%%`. The user's
  own SQL is left as written: it already escapes `%` for that driver, because
  it runs with parameters in production. The paramstyle is read from the
  driver module of the connection's class.
- `render_mocked` and `RewritePlan.to_sql` take no `params`: they return SQL,
  and binding is the business of whoever executes it.

## Consequences

- Amended for #149. When `run_mocked` translates `%s` or `%(name)s` with
  `params` to DuckDB or SQLite, it reads each `%%` in the query as one `%`,
  as the source driver would. This happens before parsing the query and
  adding mock rows, so a mock value containing `%%` keeps both characters.
- The R package gets the same argument (`params`, after `connection`), passed
  to `DBI::dbGetQuery(conn, sql, params = params)`. DBI drivers don't read
  `%`, so the doubling has no R counterpart.
