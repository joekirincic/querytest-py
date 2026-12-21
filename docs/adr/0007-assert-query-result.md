# An assertion helper, named for each language's test idiom

Status: accepted, 2026-12-10. Issue #47.

## Context

querytest-r exports `expect_query_result()`, a testthat expectation that runs
a query and compares its rows, showing a row diff and the SQL that ran when
they differ. Python had nothing like it: a test was
`assert run_mocked(...) == [...]`, and a failure showed pytest's diff of two
lists with no SQL. The public R and Python APIs are meant to be identical.

## Decision

- **Python gets `assert_query_result(sql, mocks, expected, source_dialect,
  *, ...)`.** Same arguments and order as R's `expect_query_result()`, the
  rest by name as in `run_mocked`. The names differ only by each language's
  idiom: testthat expectations are `expect_*`, a Python check that raises
  `AssertionError` is `assert_*`.
- **No test framework is needed.** A failure raises `AssertionError`, which
  pytest and unittest both report; the helper sets `__tracebackhide__` so
  pytest points at the caller's line.
- **Strict by default**, as R's is: a mock that matches no table fails the
  test rather than testing the wrong table.
- **The same comparison and message as R.** Numbers compare by value and
  floats within testthat's default tolerance (`sqrt(machine epsilon)`).
  (Amended for #110: a float against an int or a `Decimal` is compared
  exactly when both are whole numbers, or the float is NaN or infinite, and
  within the tolerance otherwise; ints and `Decimal`s compare exactly with
  each other, as before. So `3000000040` does not equal `3000000000.0`, the
  float a pandas integer column with a missing value holds, while float
  rounding, `7.000000000000001` for `7`, still matches. testthat applies
  the tolerance to any two numbers; in Python two different whole numbers
  are different IDs or counts, and a pandas `expected` would otherwise pass
  on wrong ones. Two floats still compare within the tolerance, whole or
  not, so a `DOUBLE` column of IDs can pass on a nearby one.)
  Column names and order, and row order, count unless `ignore_col_order`
  or `ignore_row_order` (named as in R). (Amended for #110: an `expected`
  DataFrame or `Rows` has its columns compared with the result's even when
  neither has rows; a plain `[]` has no columns and checks only that there
  are no rows. See ADR 0011.) Ignoring column order puts the query's
  columns in the order of `expected`, only when the names are the
  same. The message gives a hint for each order that must be fixed and, with
  the other fixed too, is enough to match. The message ends with the rewritten SQL that
  ran, pretty-printed and cut to 30 lines, and says where to see the rest.
  (Amended for #75: each mock CTE is shown as one line, `<name> AS (<N mock
  rows>)`, so the 30 lines go to the query rather than to mock rows. The
  heading says the mock rows are left out, and the message says where to see
  the full SQL even when nothing is cut; an `analyze(...).to_sql(...)` call
  there names `select_cte` when one was given. If the collapsed form can't
  be built, the full SQL is shown as before. R's `expect_query_result()` is
  to match, querytest-r#79.)
- **Python's own equality where R has none to mirror.** A `bool` is not a
  number (Python's `True == 1` would hide a type difference R reports), a
  `date` never equals a `datetime`, and aware datetimes compare as instants
  while a naive one never equals an aware one.
- `expected` that isn't a sequence of mappings raises `TypeError`, with a hint
  when it looks like the dialect passed third. (Amended for #110: it is
  `InvalidArgumentError`, which is also a `TypeError`, and a pandas or
  polars DataFrame is accepted as `expected` too.)

## Consequences

- R has no `params` argument yet and Python does (ADR 0005); the R helper
  passes its `...` to `run_mocked()`, so it gains `params` with it.
