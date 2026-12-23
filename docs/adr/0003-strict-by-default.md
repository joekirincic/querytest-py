# Strict by default, and no passthrough without a connection

Status: accepted, 2026-12-10. Issues #28, #45 and #49.

## Context

In 0.2.0, `strict` defaulted to `False`. A mistyped mock key was ignored,
the real table name stayed in the query, and with no connection the first
sign of trouble was DuckDB's "table does not exist". The R package defaults
`strict` to `TRUE`, suggests the table a mock was probably meant for, and
refuses a passthrough table before running when there is no connection. The
public R and Python APIs are meant to be identical (ADR 0001).

## Decision

- **`strict=True` is the default** on `run_mocked` and `render_mocked`.
  `strict=False` allows unused mocks and schemas, for a fixture dict shared
  by many tests. (Amended for #109: `schemas` is removed and column types go
  with their mock, so `strict` governs mocks only, and a dict of types for
  many tables needs no flag; see ADR 0010.)
- **Suggestions follow the R package's rules** and are exposed as
  `RewritePlan.suggestions`: for each unused mock, the passthrough tables
  with the same name, else the same name ignoring case, else a name a few
  edits away (none for names of three characters or fewer, one for up to
  five, else two), written as mock keys that would match. The strict errors,
  the passthrough error and the plan's printed form all use them.
- **With no connection, a passthrough table raises `PassthroughError`.**
  Only `run_mocked` knows the query will meet an empty database, so
  `render_mocked` and `analyze` still allow passthrough tables.
- **The checks run in the R package's order**: strict checks, then
  rendering (and the translation check), then the passthrough check, then
  execution. An unused mock is the likelier mistake, and its error names the
  table it was meant for, so it comes first.
- **The class names stay as in R**, `UnmockedTableError` included, though
  it is raised for an unused mock rather than an unmocked table (#28 points
  this out). Renaming it would break both packages for a better name.

## Consequences

- Breaking for 0.2.0 callers who relied on unused mocks being ignored; they
  pass `strict=False`.
- The strict messages now carry suggestions and R's wording, and the
  errors carry `unused` (and `passthrough`) attributes to match on instead.
