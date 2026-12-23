# Date-time mock types differ from the R package

Status: accepted, 2026-12-10. Issue #41.

## Context

A mock column with no schema entry takes its type from its values (#41). The
public R and Python APIs are meant to be identical (ADR 0001), and
querytest-r already types its date-times: an R `POSIXct`, which is an
instant, becomes a `TIMESTAMP` holding the UTC wall clock.

## Decision

In Python, a naive `datetime` becomes a `TIMESTAMP` and an aware one a
`TIMESTAMPTZ`, written in UTC. This is a deliberate exception to parity.

The two packages answer the same question, "how does an instant round-trip?",
with the driver each has. DuckDB's R driver returns a `TIMESTAMP` as a
`POSIXct` labelled UTC, the same instant, so R round-trips with `TIMESTAMP`.
DuckDB's Python driver returns a `TIMESTAMP` as a naive `datetime`, so an
aware value put in would come back naive and compare unequal; a `TIMESTAMPTZ`
comes back aware and equal. A naive `datetime` has no R counterpart.

## Consequences

- The same fixture, built in each language from the same instant, is a
  `TIMESTAMP` in R and a `TIMESTAMPTZ` in Python. Each package's docs say so
  where a user picks a fixture's type.
- A schema entry pins the type in either package, as before. (Amended for
  #109: in Python the type is given with `mock_table(rows, types=...)`, as
  the `schemas` argument is removed; see ADR 0010.)
