# Error classes follow the R package's

Status: accepted, 2026-12-10. Issues #32 and #48.

## Context

Input outside querytest's own checks surfaced as `KeyError`,
`AttributeError`, sqlglot's `ParseError` (with terminal colour codes in the
message) or `ValueError: Unknown dialect`, none of them a `QuerytestError`.
The R package already has a class for each of these failures, and the public
R and Python APIs are meant to be identical (ADR 0001).

## Decision

Each R condition class that Python can meet has a Python exception of the
same name by the existing rule (`querytest_unfaithful_translation_error` is
`UnfaithfulTranslationError`), under `QuerytestError`:

| R class | Python class | Also a |
| --- | --- | --- |
| `querytest_parse_error` | `ParseError` | `sqlglot.errors.ParseError` |
| `querytest_invalid_argument_error` | `InvalidArgumentError` | `ValueError`, `TypeError` |
| `querytest_invalid_mocks_error` | `InvalidMocksError` | `ValueError` |
| `querytest_invalid_schemas_error` | `InvalidSchemasError` | `ValueError` |
| `querytest_unsupported_column_error` | `UnsupportedColumnError` | `TypeError` |

- **The extra bases keep 0.2.0's handlers working**: each class is also the
  exception the same input raised before, where that was a sensible one.
- **Attributes match R's fields**: `argument` and `dialect` on
  `InvalidArgumentError`; `column` and `column_class` on
  `UnsupportedColumnError`.
- **The original exception is `__cause__`**, and sqlglot's colour codes are
  removed from the message.
- **Dialect suggestions use R's rule**: an alias (`pg`, `postgresql`,
  `mssql`, `sqlserver`), then a case-insensitive match, then names within an
  edit distance of 2 (or a third of the name's length), at most three.
- **`SchemaTypeError` is a subclass of `InvalidSchemasError`**, as R gives it
  both classes. `MockKeyError` is not a subclass of either invalid-argument
  class: it is raised for both `mocks` and `schemas` keys, and its
  `argument` attribute says which, the field R uses to choose the class.
  (Amended for #109: `schemas` is removed, so `MockKeyError` is raised for
  `mocks` keys only and `argument` is always `"mocks"`; `InvalidSchemasError`
  and `SchemaTypeError` now concern a mock's `types`, and `UnusedSchemaError`
  is gone, which keeps to this rule since Python can no longer meet the
  situation. See ADR 0010.)
- **An unsupported value is one with no text that means its value**: bytes,
  sets, and objects whose type defines neither `__str__` nor `__repr__`.
  R's unsupported classes are R column classes; in Python the boundary is
  where querytest's write-it-as-text rule breaks. Lists, dicts, UUIDs, numpy
  scalars and the like keep working under a schema. (Amended for #91: a
  numpy array is unsupported too, as its text, `[1 2]`, is not its value. A
  numpy or pandas scalar is first made the Python value it stands for when
  one means exactly the same, and is otherwise written as its text, as
  before.)
- The Python class names are what the R bridge maps by name, so its
  existing mapping (`ParseError` to `querytest_parse_error`) still holds.

## Consequences

- `except QuerytestError` catches every failure querytest can explain.
- `except sqlglot.errors.TokenError` no longer catches a tokenizer error.
- The R classes about the bridge itself (`not_installed`, `python`,
  `python_version`, `dependency`) have no Python counterpart.
