# `link_types` and `normalize_column` are a contract with the R bridge

Status: accepted, 2026-12-22. Follows ADR 0010. `mock_table` in the R
package, which this is for, is querytest-r#107.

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

The next two sections say all that R may rely on, and the one after them what
may change.

### What R may rely on: `link_types`

```python
querytest.mocks.link_types(label, columns, names, dialect) -> TypeLinks
```

All four arguments are required, by position or by name. For example:

```python
>>> link_types(
...     "orders",
...     ["amount", '"createdAt"'],
...     ["AMOUNT", "createdAt", "status"],
...     "postgres",
... )
TypeLinks(columns={'amount': 'AMOUNT', '"createdAt"': 'createdAt'}, ignored=('status',))
```

**Arguments**

- `label`: the mock's key as written, used only in messages.
- `columns`: the mock's column names, in order, or None when the mock takes
  its columns from `types`. For a data frame:

  | The data frame has | `columns` | Result |
  | --- | --- | --- |
  | columns, with or without rows | its column names | by the rule below |
  | rows but no columns | `[]` | every name is ignored |
  | neither | None | every name is a column |

  An empty R `list()` reaches Python as `[]`, so the bridge must send None
  itself in the last case.
- `names`: the `types` names, in order.
- `dialect`: the source dialect, as a name, with settings after a comma or
  not, or as a sqlglot `Dialect`. `querytest.options` is not read, so it must
  be given.

**Result**: the named tuple `querytest.mocks.TypeLinks`, with two fields:

- `columns`, a `dict` from each column that a name types to that name, in the
  order of the argument `columns`. With `columns` None, each name to itself,
  in the order of `names`.
- `ignored`, a `tuple` of the names that type no column, in the order of
  `names`. With `columns` None, empty.

**The rule**, when `columns` is given. A name can type a column by one of
three links:

1. the two are written the same way;
2. the name read bare, that is, what `normalize_column` returns for it, is
   what `normalize_column` returns for the column;
3. the name read as a quoted identifier, as if it were the exact name that
   `information_schema` lists, is what `normalize_column` returns for the
   column. A dialect that folds quoted names, such as DuckDB, folds it here
   too, and a name already in double quotes is read as it is.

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

- With None, when two names read the same bare, even if they differ read
  quoted: both would be emitted as that column. `Bb` and `bb` on Postgres
  raise.
- With columns given, when a name is left with no column, one it links to was
  taken by another name, and the two names read the same both bare and
  quoted. `x` and `X` on DuckDB raise for the column `x`. `Bb` and `bb` on
  Postgres don't, as they differ quoted: for the column `"Bb"` (written with
  its double quotes), `Bb` types it and `bb` is ignored. Two names that link to
  no column are both ignored, however alike: `x` and `X` for the column `y`.

It is the class and message `analyze` raises for the same mock, and the
bridge maps the class by name to `querytest_invalid_schemas_error` (ADR 0002).
It is only ever about `names`: two `columns` that are one column in the
dialect are not refused here, which is what the bridge needs
`normalize_column` for.

**A bug in the caller** raises a plain `TypeError` or `ValueError`, before
the rule is applied:

- `TypeError` when `label` isn't a string, or `columns` (unless None) or
  `names` isn't a sequence of strings. A lone string is refused rather than
  read as its characters, since reticulate sends a length-1 R vector as one.
- `ValueError` for an empty name, or one that appears twice in `columns` or in
  `names`. A mock's columns and its `types` names are each distinct (a
  row's keys, a mapping's keys; R checks both before calling), so a repeat
  means that something was lost on the way.
- `ValueError` for a `dialect` that is None or blank, or whose name or
  settings sqlglot doesn't know, even when there are no names. sqlglot reads
  None and a blank name as its own generic dialect, whose folding is no
  database's.

`InvalidSchemasError` is itself a `ValueError`, so a caller that separates the
user's errors from its own must catch `QuerytestError` first, as the bridge
does. The others reach R as `querytest_python_error`.

### What R may rely on: `normalize_column`

```python
querytest.matching.normalize_column(name, dialect) -> str
```

Both arguments are required, by position or by name. The bridge calls it once
per column, by position.

It returns the name that a mock column name, a non-empty string, resolves to
in `dialect`, in two steps:

1. The name is read as quoted when it is written in double quotes, or when
   sqlglot can't write it bare: it has a character other than a letter, a
   digit or an underscore, or doesn't start with an ASCII letter or an
   underscore. Otherwise it is read as bare, a reserved word included.
2. It is folded as the dialect folds a bare or a quoted column name.

| Dialect | `Amount` | `"Amount"`, with its quotes | `order id` |
| --- | --- | --- | --- |
| Postgres | `amount` | `Amount` | `order id` |
| Snowflake | `AMOUNT` | `Amount` | `order id` |
| DuckDB, MySQL | `amount` | `amount` | `order id` |
| ClickHouse | `Amount` | `Amount` | `order id` |

Two names are the same column of a mock with no rows exactly when it returns
the same string for both, which is when `link_types` raises for them with
`columns` None.

`dialect` is as for `link_types`, but neither argument is checked: sqlglot
reads a `dialect` of None or a blank name as its generic dialect, and an
unknown one raises its `ValueError`.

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
- **The folding is the installed sqlglot's, and so is not fixed**, except for
  the MySQL family (MySQL, Doris, StarRocks, SingleStore), whose column names
  querytest folds to lower case itself. Which name types which column can
  change with sqlglot under the same querytest: Teradata's quoted names keep
  their case up to sqlglot 30.30.0 and are folded from 30.31.0, and DAX's
  change the same way between 30.40.0 and 30.41.0. The bridge and querytest
  run on the one installed sqlglot, so they still agree. R must not store a
  pairing or a folded name for use under another installation.

### What pins it

`tests/test_link_types.py` pins the signatures, the field names, the error
classes, the examples of the rule, of the errors and of `normalize_column`
above, that neither function is exported, and that `match_types` goes through
`link_types`. A change that would break R fails there first. Two kinds of change that are allowed fail there too, and have to
edit the tests: an addition, since the signatures and fields are pinned
exactly (check it against the list above), and new wording for a message.

### What this leaves out

The rest of what the bridge uses from querytest is public or recorded
elsewhere, with three exceptions:

- **Until it calls `link_types`, it calls the private `mocks.match_types`**,
  by position, and reads `schema` and `ignored` from the result. That is no
  part of this contract, but changing it breaks the bridge as it is now.
- **It imports `normalize_key` from `querytest.matching`**, not from
  `querytest`. The function is public, and only that path to it is not. The
  tests pin the path until the bridge uses the public one.
- **It calls the private `RewritePlan._render_collapsed`** for the SQL in a
  failure message. It looks the method up by name and shows the full SQL if
  that fails, so a change degrades a message and breaks nothing. It stays
  private, with no promise.

`normalize_key` is in the top-level namespace "for wrappers" (#18), although R
doesn't export it either, and these two are not. The difference is that
public results are in its form: a `RewritePlan`'s name sets hold normalized
names, so anyone comparing a mock key with them needs it. No public result is
in the form of these two. What a user would ask `link_types` is answered by
`RewritePlan.ignored_types`, and only a caller that checks `types` before
`analyze` does, as R does, needs the pairing.

## Consequences

- The bridge can drop its stand-in types and row, its second run and its cap
  on the number of names, and call `link_types`. That is a separate change to
  querytest-r, which needs a querytest release with this function.
- `columns` is separate from the rows so that the caller decides what a mock
  with no rows has. R knows the columns of a data frame with no rows and
  passes them; Python's empty list of rows has none, so `match_types` passes
  None for any mock with no rows.
- The functions are public in name only: an incompatible change to either
  means changing the bridge in step.
