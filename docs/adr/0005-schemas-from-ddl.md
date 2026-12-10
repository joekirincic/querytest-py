# Schemas from DDL, not from a live connection (yet)

Status: accepted, 2026-12-10. Issue #38.

## Context

A mock column's type comes from its values unless `schemas` says otherwise,
so a test can pass on types production doesn't have (an integer `amount`
where production has `NUMERIC(12, 2)`). Writing `schemas` by hand for every
column is tedious. #38 asks for a helper that builds them from DDL or from a
live connection's catalog, in both packages.

## Decision

- **One function, `schemas_from_ddl(ddl, dialect, mocks = None)`**, the same
  in R and Python. It reads CREATE TABLE statements with sqlglot and skips
  every other statement, so `pg_dump --schema-only` output works as is.
- **Given the mocks, it returns exactly what they need**: one entry per
  mock, under the mock key, typing only the columns that mock has. Strict
  mode (now the default) refuses a schema without a mock, and the mock shape
  check refuses a schema column the rows lack, so the whole catalog can't be
  passed as `schemas`. A mock key names a DDL table by the same normalized
  name, or by its trailing parts when only one table matches (`orders` for
  `billing.orders`). A mock whose table the DDL doesn't define is an error,
  not an omission: silently falling back to inferred types is what the
  helper exists to prevent.
- **Types are written in `dialect`**, the test's `source_dialect`. Columns
  with no type (SQLite allows it) or a user-defined type (an enum or domain
  no other engine knows) are left to inference. Postgres's serial types
  become the integers they stand for, since a value can't be cast to them.
- **No live-connection variant for now.** Catalogs differ by engine (SQLite
  has no `information_schema`; BigQuery's is per dataset; type names and
  precision are spelled per engine), and it would need two implementations,
  over DB-API in Python and DBI in R. DDL is what teams keep in their
  repositories, and every database can print it.

## Consequences

- The R wrapper needs this function in the Python package, so it works only
  with a querytest release after 0.2.0; against 0.2.0 it signals that a
  newer Python package is needed.
- A catalog-based variant can be added later beside this one, sharing its
  result shape.
