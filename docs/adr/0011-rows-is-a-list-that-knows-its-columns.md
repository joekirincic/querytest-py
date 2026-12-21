# The result is a list that knows its columns

Status: accepted, 2026-12-21. Issue #110.

## Context

`run_mocked` and `assert_query_result` returned a plain `list` of row dicts.
That loses two things a test of a query wants. An empty result has no rows to
take column names from, so a test can't check that a query which returns
nothing returns the right columns. And teams that keep their test data in
pandas or polars had to build a DataFrame from the dicts themselves, guessing
each column's type from values that may all be `NULL`.

The same issue made pandas and polars DataFrames usable as mocks and as
`expected`. querytest depends on neither library, and a test suite that
never uses them should not pay for importing them.

## Decision

- **The result is `Rows`, a subclass of `list[dict[str, Any]]`.** It holds
  the column names as `columns`, from the cursor's description, so an empty
  result has them too, on any DB-API connection. `to_pandas(dtypes=None)` and
  `to_polars(dtypes=None)` build a DataFrame on demand, importing their
  library only then; `dtypes` names the types of columns with nothing to
  infer one from.
- **DataFrames are recognised without importing their library.** An object
  is a pandas or polars DataFrame when a class in its MRO is named
  `DataFrame` and comes from the `pandas` or `polars` package
  (`_frames.frame_library`), so a subclass such as geopandas'
  `GeoDataFrame` is one too. numpy and pandas values are known the same way,
  by the module of their class. A test asserts that importing querytest
  imports none of pandas, polars or numpy.
- **A `Rows` or DataFrame as `expected` carries its columns.**
  `assert_query_result` compares them with the result's, also when neither
  has rows; a plain `[]` has no columns and checks only that there are no
  rows.

## Alternatives rejected

- **A result object that is not a list**, with `.rows`, `.columns` and the
  conversions. Cleaner, but every test written against 0.3.0 compares the
  result with a list, indexes it or iterates it; all of them would break, for
  nothing the list subclass can't give.
- **Returning a DataFrame when the mocks or `expected` are DataFrames.** The
  return type would depend on the arguments' types, so a helper written for
  one test would break in another, and a type checker could say nothing
  useful about it. Which library, for mixed pandas and polars mocks, would
  be one more rule to learn. Converting on request says what you get.
- **A plain list plus functions, `to_pandas(rows)`.** Without the column
  names, which a plain list can't carry, an empty result converts to a frame
  with no columns; with a separate `columns=` argument, the caller has to
  keep the two together, which is what the result is for.
- **Arrow output (the PyCapsule interface, `__arrow_c_stream__`)**, which
  pandas, polars and others can read. Producing an Arrow stream needs pyarrow
  or nanoarrow, a dependency querytest otherwise has no use for, and DuckDB's
  own Arrow export would cover only DuckDB connections.
- **The dataframe interchange protocol, `__dataframe__`.** pandas 3
  deprecates it in favour of the Arrow PyCapsule interface, so it would be
  built on a protocol on its way out, and it too would need an implementation
  of its own column buffers.

## What it commits to

- **`columns` is not part of `==`.** A `Rows` equals a plain list of the same
  dicts, and two `Rows` with the same rows are equal whatever their
  `columns`. Equality to a list is what keeps old tests working; a column
  check belongs to `assert_query_result`, which makes it.
- **Operations that build a new list return a plain `list`**, as for any
  `list` subclass: `rows + other`, `rows * 2`, `sorted(rows)` and list
  comprehensions. Slicing, `copy()`, `copy.copy`, `copy.deepcopy` and
  pickling keep `Rows` and its `columns`, as a slice of a result is still a
  result. Indexing gives a row.
- **Rows are dicts.** A row is a plain `dict` mapping column names to values,
  so a name the query returns twice can't be held twice: `run_mocked` raises
  `InvalidArgumentError` naming it, rather than keep one value and let a test
  pass on it. `columns` is fixed when the result is made; the list can be
  changed, and `to_pandas` and `to_polars` raise `InvalidArgumentError` for a
  row whose keys are no longer `columns`, rather than drop or blank values.
- **Conversions don't change a value.** `to_pandas` builds each column from
  the row values with its `dtypes` entry; with none, an integer column with a
  `NULL` is pandas' nullable `Int64` (or `UInt64`, or Python ints in an
  `object` column) rather than `float64`. `DECIMAL` values stay exact
  `Decimal` objects in pandas. A `dtypes` entry is the caller's choice and
  pandas' rules apply to it: `"int64"` raises for a `NULL`, which querytest
  turns into a message naming the column, but `"bool"` makes a `NULL`
  `False` without a word.
- **Supported library versions are a documented floor, not a dependency.**
  pandas 2.1, numpy 1.26 and polars 1.22 or later; CI runs the tests on
  pandas 2.1, numpy 1.26 and polars 1.22 as well as the latest. querytest
  checks no version at run time.

## Consequences

- Code that checks or serialises the exact type breaks: `type(rows) is list`,
  `yaml.safe_dump` (and pytest-regressions), syrupy snapshots, DeepDiff, a
  type checker seeing a variable reassigned a list, and unittest's list
  diff. `list(rows)` restores a plain list; the changelog lists the cases.
- The R package's `run_mocked()` returns a data frame, which has column
  names with no rows; `Rows` gives Python's list of dicts the same
  information, without changing what a Python result is.
- A DataFrame is read through its records, so its dtypes are not: a pandas
  integer column with a missing value is `float64`, and so a `DOUBLE` in a
  mock, and a float32 value is its exact float64 widening
  (`1.100000023841858` for `1.1`), where `np.float32(1.1)` in a list of rows
  is `1.1`. An empty DataFrame as a mock has no records to take columns
  from, and needs `mock_table` types as an empty list does; as `expected`,
  its column names are compared.
- A library that names its frame class `DataFrame` inside a `pandas` or
  `polars` package is taken for that library's frame. Other frame libraries
  (modin, dask, a polars `LazyFrame`) are not DataFrames to querytest; convert
  them first.
