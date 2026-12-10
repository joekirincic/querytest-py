# Only SELECT statements are tested

Status: accepted, 2026-12-10. Issue #39.

## Context

querytest puts each mock CTE in the statement's top `WITH`, which only a query
has. A `CREATE TABLE ... AS SELECT` came out as `WITH ... CREATE ...`, which no
engine parses, and `UPDATE ... FROM` and `DELETE ... USING` were left with the
mock unapplied and an empty `passthrough`, so they would have run against real
tables. The owner has set the scope: the querytest packages are meant to test
SELECT statements only.

## Decision

`analyze` (and so `render_mocked` and `run_mocked`) accepts a SELECT statement:
a `SELECT` with or without `WITH`, a set operation such as `UNION`, a
parenthesized query, or `VALUES`. Any other statement raises
`UnsupportedStatementError`, a `QuerytestError`, whose message says querytest
tests SELECT statements, names the statement, and, for `CREATE ... AS SELECT`
and `INSERT ... SELECT`, says to pass the `SELECT` on its own.

There is no rewriting and no partial support of other statements, CTAS
included: the point of a test is the rows a SELECT returns.

## Consequences

- A statement that used to come back as invalid SQL, or to run unmocked,
  now raises before anything is rendered or run.
- querytest-r gets the same error through its bridge once it pins a release
  with it, mapped to its own condition class as for the others.
