# `link_types` and `normalize_column` are a contract with the R bridge

Status: accepted, 2026-12-22. Follows ADR 0010; the R side is querytest-r#107.

## Context

The R package checks a mock's `types` itself, with its own suggestions, so its
bridge needs to know which `types` name types which column of a data frame,
by querytest's rule (ADR 0010). `mocks.match_types` holds that rule, but it
returns the types it parsed and the ignored names, not which name went to
which column.

The bridge gets the pairing out of it indirectly: it gives each name a
`QueryTestType` member of its own as a stand-in type, on a stand-in row, and
reads back which member landed on which column. That needs every member to
come back from `match_types` distinct. If two ever came back as the same type,
the bridge would pair a column with the wrong name and raise nothing. It
also caps a mock's `types` at the square of the number of members, since with
more names than members it needs two runs to tell them apart.

The bridge also calls `matching.normalize_column`, to refuse a data frame
with no rows two of whose columns are one column in the source dialect, in
words about the data frame rather than about `types` names the user never
wrote. Nothing here said that R depends on it.

## Decision

- **`querytest.mocks.link_types` returns the pairing, and never involves a
  type.** It is the rule itself: `match_types` calls it and then parses only
  the entries it linked, so there is one implementation, and the bridge and
  `analyze` cannot disagree.
- **`link_types` and `normalize_column` are a contract with the bridge, not
  user API.** Their names have no leading underscore, but they are not in
  `querytest.__all__` or the top-level namespace, and the user docs don't
  mention them. ADR 0001 keeps the two packages' user APIs in parity, and R
  has no counterpart to export.
- **`normalize_key` was exported, and these are not.** It is in the top-level
  namespace "for wrappers" (#18), although R doesn't export it either. The
  difference is that public results are in its form: a `RewritePlan`'s name
  sets hold normalized names, so anyone comparing a mock key with them needs
  it. No public result is in the form of these two. What a user would ask
  `link_types` is answered by `RewritePlan.ignored_types`, and only a caller
  that checks `types` before `analyze` does, as R does, needs the pairing.

### What R may rely on: `link_types`

`querytest.mocks.link_types(label, columns, names, dialect) -> TypeLinks`,
with the four parameters in that order, all required, by position or name.

**Arguments**

- `label` is the mock's key as written, used only in messages.
- `columns` is the mock's column names, in order, or None:
  - None is a mock with no rows: every name is a column.
  - `[]` is a mock with rows but no columns: every name is ignored.

  An empty R `list()` reaches Python as `[]`, so the bridge must send None
  itself when it means that the columns come from `types`.
- `names` is the `types` names, in order.
- `dialect` is the source dialect: a name, with settings after a comma or
  not, or a sqlglot `Dialect`. `querytest.options` is not read, so it must be
  given.

**The result** is the named tuple `querytest.mocks.TypeLinks`:

- `columns`, a `dict` from each column that a name types to that name, in the
  order of the argument `columns`. With `columns` None, each name to itself,
  in the order of `names`.
- `ignored`, a `tuple` of the names that type no column, in the order of
  `names`. With `columns` None, empty.

**The rule**, when `columns` is given. A name can type a column by one of
three links:

1. the two are written the same way;
2. the name read bare, as `normalize_column` reads it, is the column as
   `normalize_column` reads it;
3. the name read as a quoted identifier, that is, the exact name that
   `information_schema` lists, is the column as `normalize_column` reads it.

Each name types at most one column and each column takes at most one name.
The link comes first, then the order of the names, then that of the columns:
every name is tried by link 1 before any is tried by link 2, and so on. By
each link, the names still without a column are taken in order, and each
takes the first column still without a name. So on Postgres, of the names
`Amount` and `amount`, the column `amount` takes `amount`, though it is
later, because link 1 comes first; of `AMOUNT` and `Amount` it takes
`AMOUNT`, the earlier, because both link by 2.

**`InvalidSchemasError`** is raised for two names of which only one could
apply. The test for that depends on `columns`:

- With None, when two names read the same bare, whatever they are quoted: both
  would be emitted as that column. `Bb` and `bb` on Postgres raise.
- With columns given, when a name is left with no column, one it links to was
  taken by another name, and the two names read the same both bare and
  quoted. `x` and `X` on DuckDB raise for the column `x`. `Bb` and `bb` on
  Postgres don't, as they differ quoted: for the column `"Bb"` (written with
  its double quotes), `Bb` types it and `bb` is ignored. Two names that link to
  no column are both ignored, however alike: `x` and `X` for the column `y`.

It is the class and message `analyze` raises for the same mock, and the
bridge maps the class by name to `querytest_invalid_schemas_error` (ADR 0002).

**A bug in the caller** raises a plain `TypeError` or `ValueError`:

- `TypeError` when `label` isn't a string, or `columns` or `names` isn't a
  sequence of strings. A lone string is refused rather than read as its
  characters, since reticulate sends a length-1 R vector as one.
- `ValueError` for an empty name, or one that appears twice in `columns` or in
  `names`. A mock's columns and its `types` names are each distinct (a
  row's keys, a mapping's keys; R checks both before calling), so a repeat
  means that something was lost on the way.
- `ValueError` for a `dialect` that is None, blank or not one sqlglot knows,
  even when there are no names. sqlglot reads None and a blank name as its
  own generic dialect, whose folding is no database's.

`InvalidSchemasError` is itself a `ValueError`, so a caller that separates the
user's errors from its own must catch `QuerytestError` first, as the bridge
does.

### What R may rely on: `normalize_column`

`querytest.matching.normalize_column(name, dialect) -> str`, with the two
parameters in that order, both required, by position or name. The bridge
calls it once per column, by position.

It returns the name that a mock column name, a non-empty string, resolves to
in `dialect`: read bare, or as a quoted name when it is written in double
quotes or can't be bare, and folded as the dialect folds column names. On
Postgres `Amount` gives `amount` and `'"Amount"'` gives `Amount`; on Snowflake
`amount` gives `AMOUNT`; on DuckDB and in the MySQL family both spellings give
`amount`; on ClickHouse `Amount` stays `Amount`. Two names are the same column
of a mock with no rows exactly when it returns the same string for both,
which is when `link_types` raises for them with `columns` None.

`dialect` is as for `link_types`, but is not checked: sqlglot reads None or a
blank name as its generic dialect, and an unknown one raises its `ValueError`.

### What may change, and when

- **An incompatible change to either comes only in a minor release** (0.5.0,
  not 0.4.1), with an amendment here. The R package takes every 0.4.x as
  tested, and warns from the next minor on.
- **Additions may come in any release**: a new optional parameter after the
  present ones, whose default keeps today's behaviour, or a new `TypeLinks`
  field after the present ones. A new field is safe only because R reads
  `.columns` and `.ignored` by name. The bridge must never unpack the tuple,
  index it, or compare it with a tuple of two.
- **The wording of messages may change in any release.**
- **The folding is the installed sqlglot's, and so is not fixed.** Which name
  types which column can change with sqlglot under the same querytest:
  Teradata's quoted names keep their case up to sqlglot 30.30.0 and are
  folded from 30.31.0, and DAX's change the same way between 30.40.0 and
  30.41.0. Both packages use the one installed sqlglot, so they still agree.
  R must not store a pairing or a folded name for use under another
  installation.

### What pins it

`tests/test_link_types.py` pins the signatures, the field names, the error
classes, the examples above, that neither function is exported, and that
`match_types` goes through `link_types`. A change that would break R fails
there first. The signatures and fields are pinned exactly, so an addition has
to edit the test too: check it against the list above.

### What this leaves out

The rest of what the bridge uses is public or recorded elsewhere, with two
exceptions:

- It imports `normalize_key` from `querytest.matching`, not from `querytest`.
  The function is public, and only that path to it is not. The tests pin the
  path until the bridge uses the public one.
- It calls the private `RewritePlan._render_collapsed` for the SQL in a
  failure message. It looks the method up by name and shows the full SQL if
  that fails, so a change degrades a message and breaks nothing. It stays
  private, with no promise.

## Consequences

- The bridge can drop its stand-in types and row, its second run and its cap
  on the number of names, and call `link_types`. That is a separate change to
  querytest-r, which needs a querytest release with this function.
- `columns` is separate from the rows so that the caller decides what a mock
  with no rows has. The bridge today gives a data frame with columns but no
  rows those columns, and only one with no columns every `types` name;
  `match_types` passes None for any mock with no rows. The function supports
  both.
- The functions are public in name only. An incompatible change means changing
  the bridge in step.
