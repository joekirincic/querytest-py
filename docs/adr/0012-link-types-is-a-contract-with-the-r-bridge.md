# `link_types` is a contract with the R bridge

Status: accepted, 2026-12-22. Follows ADR 0010; the R side is querytest-r#107.

## Context

The R package checks a mock's `types` itself, with its own suggestions, so its
bridge needs to know which `types` name types which column of a data frame,
by querytest's rule (ADR 0010). `mocks.match_types` holds that rule, but it
returns the parsed types and the ignored names, not the link between a name
and a column. The bridge recovered the links by calling `match_types` with a
placeholder type for every name, on a stand-in row, and re-implementing the
order of preference beside it. A review showed this would go wrong without an
error if Python's handling of types changed, for example if a placeholder
type stopped parsing or `match_types` started to read types before matching.

## Decision

- **`querytest.mocks.link_types(label, columns, names, dialect)` returns the
  links, and never involves a type.** It is the rule itself: `match_types`
  calls it and then parses only the entries it linked, so there is one
  implementation, and the bridge and `analyze` cannot disagree.
- **It is a contract with the bridge, not user API.** Its name has no leading
  underscore, but it is not in `querytest.__all__` or the top-level namespace,
  and the user docs don't mention it. ADR 0001 keeps the two packages' user
  APIs in parity, and R has no counterpart to export.
- **What R may rely on**, which changes only with this ADR:
  - the function `link_types` and the named tuple `TypeLinks`, in the module
    `querytest.mocks`;
  - the parameters `label`, `columns`, `names`, `dialect`, in that order, all
    required. `label` is the mock's key, used only in messages. `columns` is
    the mock's column names in order, or None for a mock with no rows, whose
    columns are then `names`. `names` is the `types` names in order.
    `dialect` is the source dialect and is not checked;
  - the result, `TypeLinks(columns, ignored)`: `columns` a `dict` from each
    column a name types to that name, in column order (with `columns` None,
    each name to itself, in order); `ignored` a `tuple` of the names that type
    no column, in order (with `columns` None, empty);
  - for two names of which only one could apply, `InvalidSchemasError`, with
    `match_types`' message, which the bridge maps to
    `querytest_invalid_schemas_error` by name (ADR 0002);
  - that no type is read: the function takes none.
- **Malformed arguments are the caller's bug**, and raise a plain `TypeError`
  or `ValueError`, not a `QuerytestError`, so the bridge reports them as an
  error in Python rather than as the user's: `TypeError` when `label` isn't a
  string, or `columns` or `names` isn't a sequence of strings (a lone string
  is refused rather than read as its characters, since reticulate sends a
  length-1 R vector as one); `ValueError` for an empty name, or one that
  appears twice in `columns` or in `names`. A mock's columns and its `types`
  names are each distinct (a row's keys, a mapping's keys; R checks both
  before calling), so a repeat means information was lost on the way.
- **Tests pin the contract**: the signature, the field names, the error class,
  that it is not exported, and that `match_types` links as it does on
  generated inputs across a dozen dialects (`tests/test_link_types.py`). A
  change that would break R fails there first.

## Consequences

- The bridge can drop its placeholder types, its stand-in row and its copy of
  the order of preference, and call `link_types` directly. That is a separate
  change to querytest-r, which needs a querytest release with this function.
- `columns` is separate from the rows so that the caller decides what a mock
  with no rows has. The bridge today gives a data frame with columns but no
  rows those columns, and only one with no columns every `types` name;
  `match_types` passes None for any mock with no rows. The function supports
  both.
- The function is public in name only. Changing it means changing the bridge
  in step, and amending this ADR.
