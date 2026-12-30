"""`assert_query_result`: run a query against mocks and compare its rows.

The Python counterpart of querytest-r's `expect_query_result()` (#47). It
needs no test framework: a failure is an `AssertionError`, which pytest and
unittest both report.
"""

from __future__ import annotations

import datetime
import functools
import json
import math
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import TYPE_CHECKING, Any, cast

from ._engines import reads_percent, sql_for_params
from ._frames import frame_rows, python_rows
from ._options import resolve_source_dialect
from ._removed import no_schemas
from ._validate import columns_hint
from .api import _run_target, run_mocked
from .errors import InvalidArgumentError
from .mocks import MockTable
from .plan import analyze
from .rows import Rows

if TYPE_CHECKING:  # type hints only; querytest never imports either library
    import pandas as pd
    import polars as pl

# Floats compare within this relative tolerance, as testthat's do in R.
_TOLERANCE = math.sqrt(sys.float_info.epsilon)
# The rewritten SQL in a failure message is cut to this many lines.
_MAX_SQL_LINES = 30
# A failure message lists at most this many differing rows.
_MAX_ROW_DIFFS = 10


@no_schemas
def assert_query_result(
    sql: str,
    mocks: Mapping[
        str, Sequence[Mapping[str, object]] | pd.DataFrame | pl.DataFrame | MockTable
    ],
    expected: Sequence[Mapping[str, object]] | pd.DataFrame | pl.DataFrame,
    source_dialect: str | None = None,
    *,
    strict: bool | None = None,
    strict_translation: bool | None = None,
    select_cte: str | None = None,
    connection: Any | None = None,
    params: Sequence[Any] | Mapping[str, Any] | None = None,
    pretty: bool = False,
    ignore_row_order: bool = False,
    ignore_col_order: bool = False,
) -> Rows:
    """Assert that a query, run against mocks, returns the expected rows.

    Runs `sql` with `run_mocked` and compares its rows with `expected`. On a
    difference it raises `AssertionError` with the rows that differ and the
    rewritten SQL that ran, pretty-printed, with each mock CTE as one line,
    ``<name> AS (<N mock rows>)``, and cut to its first 30 lines. When
    anything is left out, the message names the call that gives the full
    SQL.

    The comparison is about values:

    - Integers, floats and decimals compare by value, so a ``COUNT(*)`` equals
      ``2`` and ``2.0``. Integers and decimals compare exactly with each
      other, and floats within a relative tolerance of about 1.5e-8, so
      ``0.1 + 0.2`` equals ``0.3``. A float against an integer or decimal is
      compared exactly when both are whole numbers (or the float is ``NaN``
      or infinite), and else within the tolerance: two different whole
      numbers never match, so ``3000000040`` does not equal
      ``3000000000.0``, the float a pandas integer column holds once it has
      a missing value; float rounding still does, so ``7.000000000000001``
      equals ``7``. ``NaN`` equals ``NaN``.
    - Two floats are compared within the tolerance even when both are whole
      numbers, so a query column of IDs that is a ``DOUBLE`` passes on a
      nearby ID: ``3000000040.0`` equals ``3000000000.0``. A pandas mock
      column of integers with a missing value is ``float64``, and so a
      ``DOUBLE``; give it the nullable ``Int64`` dtype, or an integer type
      with `mock_table`.
    - Datetimes compare as Python compares them: two aware datetimes as
      instants, whatever their time zones; a naive one never equals an aware
      one.
    - Any other difference of type counts, including ``True`` against ``1``
      and a ``date`` against the string of it.
    - Column names and their order must match, unless `ignore_col_order`;
      with no rows too, when `expected` is a DataFrame or a `Rows` (see
      `expected`).
    - Row order counts, because SQL only promises an order the query asks for
      with ``ORDER BY``, unless `ignore_row_order`, which compares the rows
      sorted by every column, ``None`` last.
    - When the rows or the columns match apart from their order, the failure
      says so.

    Parameters
    ----------
    sql
        One SQL statement, in `source_dialect`.
    mocks
        Rows for each table to replace, as for `run_mocked`: a list of row
        dicts, a pandas or polars DataFrame, or a `mock_table` of either with
        column types.
    expected
        The rows you expect: a list of rows, each a mapping of column names
        to values, or a pandas or polars DataFrame. Its values are read as a
        mock's are (see `run_mocked`): ``NaT`` and ``pd.NA`` match ``None`` in
        the query's rows, and so does ``NaN`` in a pandas DataFrame. In a
        list of rows, such as one from ``df.to_dict("records")``, a float
        ``NaN`` stays ``NaN`` and does not match ``None``: pass the DataFrame
        itself, or write ``None``. A timestamp with nanoseconds in a list of
        rows keeps them, so it does not match a ``datetime``. A DataFrame or
        a `Rows` has column names even with no rows, and they must match the
        query's; an empty list expects no rows, whatever the columns. A
        float32 value differs by form: in a DataFrame's float32 column
        ``1.1`` is ``1.100000023841858``, as a ``REAL`` result is, while
        ``np.float32(1.1)`` in a list of rows is ``1.1``, as a ``DOUBLE``
        is. The tolerance does not cover the difference.
    source_dialect
        The dialect `sql` is written in: a dialect name such as
        ``"postgres"``, ``"bigquery"`` or ``"snowflake"``, optionally followed
        by settings. The user guide's Dialects page lists the names and
        settings. Left out, the `source_dialect` option (see `options`), as
        for `run_mocked`.
    strict
        As for `run_mocked`: left out, the `strict` option, which is on unless
        set, so that a mock key that matches no table fails the test instead
        of testing the wrong table.
    strict_translation
        As for `run_mocked`: left out, the `strict_translation` option.
    select_cte
        As for `run_mocked`: compare the rows of this top-level CTE.
    connection
        As for `run_mocked`. The dialect the query runs in follows from it.
    params
        As for `run_mocked`.
    pretty
        As for `run_mocked`.
    ignore_row_order
        Compare the rows in any order.
    ignore_col_order
        Compare the columns in any order: when the names are the same, the
        query's columns are put in the order of `expected` first.

    Returns
    -------
    Rows
        The query's rows, as `run_mocked` returns them.

    Raises
    ------
    AssertionError
        If the rows differ from `expected`.
    InvalidArgumentError
        If `expected` is neither a sequence of mappings nor a DataFrame
        (it is also a `TypeError`, which this raised before), or holds a
        numpy array. Also if given `schemas`, which was removed: the message
        says how to write it with `mock_table`. Also if the query returns two
        columns of the same name, as for `run_mocked`.
    """
    __tracebackhide__ = True  # pytest: show the caller's line, not this one
    expected_rows = _check_expected(expected)
    actual = run_mocked(
        sql,
        mocks,
        source_dialect,
        strict=strict,
        strict_translation=strict_translation,
        select_cte=select_cte,
        connection=connection,
        params=params,
        pretty=pretty,
    )

    # run_mocked took the option if source_dialect was left out; so does the
    # rendering of the SQL that ran, for a failure.
    source_dialect = resolve_source_dialect(source_dialect)
    diff = _diff(actual, expected_rows, ignore_row_order, ignore_col_order)
    if not diff:
        return actual

    parts = ["The query's rows differ from `expected`."]
    # A hint for each order that has to be fixed and, with the other fixed
    # too, is enough: then ignoring it is all that stands between.
    if not _diff(actual, expected_rows, True, True):
        if not ignore_col_order and _diff(actual, expected_rows, True, False):
            parts.append(
                "They are the same columns in a different order. If the order "
                "does not matter, pass `ignore_col_order=True`; otherwise match "
                "the query's `SELECT` list."
            )
        if not ignore_row_order and _diff(actual, expected_rows, False, True):
            parts.append(
                "They are the same rows in a different order. If the query "
                "should fix the order, add an `ORDER BY` to it; if the order "
                "does not matter, pass `ignore_row_order=True`."
            )
    parts.append("\n".join(diff))
    rendered = _rendered_for_failure(
        sql, mocks, source_dialect, select_cte, connection, params
    )
    if rendered is not None:
        parts.append(rendered)
    raise AssertionError("\n\n".join(parts))


def _check_expected(expected: object) -> Sequence[Mapping[str, object]]:
    """`expected` as a list of rows: a pandas or polars DataFrame converted
    as a mock is, so that a pandas missing value is None, and numpy and
    pandas values in a list of rows made Python values as in a mock.

    A DataFrame or a `Rows` becomes a `Rows` with its column names, which
    `_diff` compares with the query's even when there are no rows; a plain
    list has none to compare."""
    # Rows are numbered from 1 in a message, as in the failure's diff.
    frame = frame_rows(
        expected,
        "`expected`",
        lambda m: InvalidArgumentError(m, argument="expected"),
        first_row=1,
    )
    if frame is not None:
        return Rows(
            cast(Sequence[dict[str, Any]], frame), list(cast(Any, expected).columns)
        )
    hint = ""
    if isinstance(expected, str):
        hint = (
            f" `expected` comes third, after `mocks`: if {expected!r} is the "
            f"dialect, pass it as `source_dialect={expected!r}`."
        )
    elif isinstance(expected, Mapping):
        hint = (
            columns_hint(expected) or " For a single row, wrap it in a list: `[row]`."
        )
    elif isinstance(expected, Sequence) and all(
        isinstance(row, Mapping) for row in expected
    ):
        rows = python_rows(
            cast(Sequence[Mapping[str, object]], expected),
            "`expected`",
            lambda message, column, value: InvalidArgumentError(
                message, argument="expected"
            ),
            first_row=1,
        )
        if isinstance(expected, Rows):
            return Rows(cast(Sequence[dict[str, Any]], rows), expected.columns)
        return list(cast(Sequence[Mapping[str, object]], rows))
    raise InvalidArgumentError(
        "`expected` must be a sequence of rows, each a mapping of column names "
        f"to values, or a pandas or polars DataFrame, not "
        f"{type(expected).__name__}.{hint}",
        argument="expected",
    )


def _same(a: object, b: object) -> bool:
    """Whether two cell values are equal, by the rules in the docstring of
    `assert_query_result`."""
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    numbers = (int, float, Decimal)
    if isinstance(a, numbers) and isinstance(b, numbers):
        return _same_number(a, b)
    if isinstance(a, datetime.date) != isinstance(b, datetime.date):
        return False
    if isinstance(a, datetime.datetime) != isinstance(b, datetime.datetime):
        return False  # a date never equals a datetime
    return type(a) is type(b) and a == b or _same_containers(a, b)


def _same_number(a: int | float | Decimal, b: int | float | Decimal) -> bool:
    """Whether two numbers (not bools) are equal. Exact values, an int or a
    Decimal, compare exactly with each other, and floats within the
    tolerance. A float against an exact value is compared exactly when both
    are whole numbers, or the float is NaN or infinite, so that two different
    integers never match (a pandas integer column with a missing value holds
    floats, and 3000000040 must not equal 3000000000.0); otherwise within
    the tolerance, so float rounding (7.000000000000001 for 7) still does."""
    if not isinstance(a, float) and not isinstance(b, float):
        return a == b  # int and Decimal: Python compares them exactly
    if isinstance(a, float) and isinstance(b, float):
        return _close(a, b)
    f, exact = (a, b) if isinstance(a, float) else (b, a)
    f, exact = cast(float, f), cast(int | Decimal, exact)  # one float, one not
    if _integral(exact) and (not math.isfinite(f) or f.is_integer()):
        return exact == f  # Python compares an int or a Decimal with a float exactly
    return _close(exact, f)


def _integral(x: int | Decimal) -> bool:
    """Whether `x` is a whole number: any int, or a finite Decimal with no
    fraction, whatever its scale (``Decimal("5.00")``)."""
    if isinstance(x, int):
        return True
    return x.is_finite() and x == x.to_integral_value()


def _close(a: int | float | Decimal, b: int | float | Decimal) -> bool:
    """Whether two numbers are equal as floats, within the tolerance; NaN
    equals NaN."""
    try:
        x, y = float(a), float(b)
    except OverflowError:  # an int beyond any float: no float is near it
        return False
    if math.isnan(x) or math.isnan(y):
        return math.isnan(x) and math.isnan(y)
    return math.isclose(x, y, rel_tol=_TOLERANCE)


def _same_containers(a: Any, b: Any) -> bool:
    if isinstance(a, Mapping) and isinstance(b, Mapping):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return False


def _cmp(a: Any, b: Any) -> int:
    """An order for sorting rows: any total order works, so values that
    don't compare fall back to their type name and repr. `None` sorts last."""
    if a is None or b is None:
        return (a is None) - (b is None)
    try:
        if a < b:
            return -1
        if b < a:
            return 1
        return 0
    except TypeError:
        ka, kb = (type(a).__name__, repr(a)), (type(b).__name__, repr(b))
        return (ka > kb) - (ka < kb)


def _sorted(rows: list[list[object]]) -> list[list[object]]:
    def cmp_rows(x: list[object], y: list[object]) -> int:
        for a, b in zip(x, y):
            c = _cmp(a, b)
            if c:
                return c
        return len(x) - len(y)

    return sorted(rows, key=functools.cmp_to_key(cmp_rows))


def _diff(
    actual: Sequence[Mapping[str, object]],
    expected: Sequence[Mapping[str, object]],
    ignore_row_order: bool,
    ignore_col_order: bool,
) -> list[str]:
    """The differences between two sets of rows, as lines of a message;
    empty when there are none."""
    actual_cols = _columns(actual)
    expected_cols = _columns(expected)
    columns = actual_cols or expected_cols or []
    if actual_cols is not None and expected_cols is not None:
        same_columns = (
            Counter(actual_cols) == Counter(expected_cols)
            if ignore_col_order
            else actual_cols == expected_cols
        )
        if not same_columns:
            line = f"Columns: actual has {actual_cols}, expected has {expected_cols}."
            if not expected_cols and isinstance(expected, Rows) and not expected:
                # A DataFrame or Rows with no columns, such as pd.DataFrame().
                line += (
                    " An `expected` DataFrame or `Rows` has its columns "
                    "compared, even with no rows; to check only that there "
                    "are no rows, whatever the columns, pass `expected=[]`."
                )
            return [line]
        if ignore_col_order:
            columns = expected_cols  # the query's columns, in expected's order
    for label, rows in (("actual", actual), ("expected", expected)):
        for i, row in enumerate(rows):
            if Counter(row.keys()) != Counter(columns):
                return [
                    f"Columns: {label} row {i + 1} has {list(row.keys())}, "
                    f"row 1 has {columns}."
                ]

    a = [[row[c] for c in columns] for row in actual]
    e = [[row[c] for c in columns] for row in expected]
    if ignore_row_order:
        a, e = _sorted(a), _sorted(e)

    lines = []
    if len(a) != len(e):
        lines.append(f"actual has {len(a)} rows, expected has {len(e)}.")
    differing = 0
    for i in range(max(len(a), len(e))):
        if i >= len(a) or i >= len(e):
            which, row = ("expected", e[i]) if i >= len(a) else ("actual", a[i])
            line = f"Row {i + 1} is only in {which}: {dict(zip(columns, row))}"
        else:
            cells = [
                f"{c!r}: actual {x!r}, expected {y!r}"
                for c, x, y in zip(columns, a[i], e[i])
                if not _same(x, y)
            ]
            if not cells:
                continue
            line = f"Row {i + 1}, " + "; ".join(cells)
        differing += 1
        if differing <= _MAX_ROW_DIFFS:
            lines.append(line)
    if differing > _MAX_ROW_DIFFS:
        lines.append(f"... and {differing - _MAX_ROW_DIFFS} more rows that differ.")
    if lines and ignore_row_order:
        lines.insert(0, "Rows are compared sorted, and numbered in that order.")
    return lines


def _columns(rows: Sequence[Mapping[str, object]]) -> list[str] | None:
    """The column names of `rows`: its first row's keys, or with no rows the
    `columns` of a `Rows` (a query's result, or a DataFrame or `Rows` given
    as `expected`); None for a plain empty list, which has no columns to
    compare."""
    if rows:
        return list(rows[0].keys())
    if isinstance(rows, Rows):
        return list(rows.columns)
    return None


def _rendered_for_failure(
    sql: str,
    mocks: Mapping[
        str, Sequence[Mapping[str, object]] | pd.DataFrame | pl.DataFrame | MockTable
    ],
    source_dialect: str,
    select_cte: str | None,
    connection: Any | None,
    params: Sequence[Any] | Mapping[str, Any] | None,
) -> str | None:
    """The SQL that ran, as run_mocked rendered it but pretty-printed, each
    mock CTE collapsed to one line (#75), and cut to its first lines; None
    if it can't be rendered again.

    The collapsing leans on sqlglot's internals. Should it fail, the SQL is
    shown in full, as it was before #75, rather than not at all."""
    target, where = _run_target(source_dialect, connection)
    escape_percent = params is not None and reads_percent(connection)
    try:
        sql = sql_for_params(sql, source_dialect, connection, params)
        plan = analyze(sql, mocks, source_dialect=source_dialect)
    except Exception:
        return None
    try:
        rendered = plan._render_collapsed(target, select_cte, escape_percent)
        collapsed = bool(plan.mocked)
    except Exception:
        # run_mocked has warned about large mocks already.
        plan._warned_large.update(plan.mocked)
        try:
            rendered = plan._render(target, select_cte, True, escape_percent)[0]
        except Exception:
            return None
        collapsed = False
    # A select_cte changes the statement, so the call that shows it names it.
    cte = "" if select_cte is None else f"select_cte={json.dumps(select_cte)}, "
    see = (
        f'`analyze(...).to_sql("{target}", {cte}pretty=True)`'
        if where is not None
        else "`render_mocked(..., pretty=True)`"
    )
    lines = rendered.splitlines()
    # Without its mock rows the excerpt no longer runs, so say where the
    # whole statement is even when nothing is cut.
    heading = "The rewritten SQL that ran"
    if collapsed:
        heading += ", with the mock rows left out"
    out = [heading + ":", *lines[:_MAX_SQL_LINES]]
    more = len(lines) - _MAX_SQL_LINES
    if more > 0:
        out.append(f"... {more} more lines: see {see}.")
    elif collapsed:
        out.append(f"For the full SQL, see {see}.")
    return "\n".join(out)
