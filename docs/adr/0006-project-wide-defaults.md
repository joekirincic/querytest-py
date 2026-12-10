# Project-wide defaults: `querytest.options`

Status: accepted, 2026-12-10. Issue #46.

## Context

The R package reads project-wide defaults from `options(querytest.* = )`:
`source_dialect`, `strict`, `strict_translation` and `connection`, a factory
for the default DuckDB connection. Python had none, so the same test needed
every argument on every call, and the pytest guide began with a wrapper. The
public R and Python APIs are meant to be identical (ADR 0001).

## Decision

- **`querytest.options(**settings)`**, the same four settings under the same
  names, without R's `querytest.` prefix. It is R's `options()` in Python's
  idiom: it sets the named settings and returns their previous values, which
  restore them when passed back (`querytest.options(**previous)`); with no
  settings it returns all four.
- **The returned value is also a context manager** that restores the
  previous values on exit, the Python counterpart of
  `withr::local_options()`, so a test or a pytest fixture can scope a
  setting.
- **Precedence as in R**: an argument you pass, then the option, then the
  built-in default. The arguments that read an option default to None
  (`source_dialect`, `strict`, `strict_translation`), as R's default to
  `getOption(...)`. `source_dialect` has no built-in default: unset, it is an
  `InvalidArgumentError` saying how to set it.
- **Values are checked when set** (a dialect name, a bool, a callable), and
  unknown names are refused with a suggestion. R checks when the option is
  used, since anything can be put in `options()`; the factory's result is
  checked when called in both.
- **The `connection` factory** is called once per `run_mocked` call with no
  `connection`, must return a DuckDB connection, and that connection is
  closed afterwards, as in R. The default connection is now closed after
  each call too. Without the factory, the default database's session time
  zone is UTC; with it, the factory decides.
- **No environment variables.** R has none either, and one mechanism is
  easier to explain in both packages.

## Consequences

- `run_mocked(sql, mocks)` works in both packages once the dialect is set.
- Options are process-wide state; a test suite that changes them should
  scope the change with the context manager or a fixture.
