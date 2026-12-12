"""`assert_query_result`: run a query against mocks and compare its rows.

The Python counterpart of querytest-r's `expect_query_result()` (#47). It
needs no test framework: a failure is an `AssertionError`, which pytest and
unittest both report.
"""

from __future__ import annotations

import datetime
import functools
import math
import sys
from collections.abc import Mapping, Sequence
from decimal import Decimal
from fractions import Fraction
from numbers import Number
from typing import Any, cast

from ._engines import reads_percent
from ._options import resolve_source_dialect
from .api import _run_target, run_mocked
from .plan import analyze
from .types import SchemaType

# Floats compare within this relative tolerance, as testthat's do in R.
_TOLERANCE = math.sqrt(sys.float_info.epsilon)
# The rewritten SQL in a failure message is cut to this many lines.
_MAX_SQL_LINES = 30
# A failure message lists at most this many differing rows.
_MAX_ROW_DIFFS = 10


def assert_query_result(
    sql: str,
    mocks: Mapping[str, Sequence[Mapping[str, object]]],
    expected: Sequence[Mapping[str, object]],
    source_dialect: str | None = None,
    *,
    schemas: Mapping[str, Mapping[str, SchemaType]] | None = None,
    strict: bool | None = None,
    strict_translation: bool | None = None,
    select_cte: str | None = None,
    connection: Any | None = None,
    params: Sequence[Any] | Mapping[str, Any] | None = None,
    pretty: bool = False,
    ignore_row_order: bool = False,
    ignore_col_order: bool = False,
) -> list[dict[str, Any]]:
    """Assert that a query, run against mocks, returns the expected rows.

    Runs `sql` with `run_mocked` and compares its rows with `expected`. On a
    difference it raises `AssertionError` with the rows that differ and the
    rewritten SQL that ran, pretty-printed and cut to its first 30 lines.

    The comparison is about values:

    - Integers, floats and decimals compare by value, so a ``COUNT(*)`` equals
      ``2``, and floats compare within a relative tolerance of about 1.5e-8.
      ``NaN`` equals ``NaN``. An expected matcher such as ``pytest.approx``
      uses its own equality check against a number.
    - Datetimes compare as Python compares them: two aware datetimes as
      instants, whatever their time zones; a naive one never equals an aware
      one.
    - Any other difference of type counts, including ``True`` against ``1``
      and a ``date`` against the string of it.
    - Column names and their order must match, unless `ignore_col_order`.
    - Row order counts, because SQL only promises an order the query asks for
      with ``ORDER BY``, unless `ignore_row_order`, which compares the rows
      sorted by every column, ``None`` last. With numeric matchers, each
      expected row must match a different result row.
    - When the rows or the columns match apart from their order, the failure
      says so.

    Parameters
    ----------
    sql
        One SQL statement, in `source_dialect`.
    mocks
        Rows for each table to replace, as for `run_mocked`.
    expected
        The rows you expect, each a mapping of column names to values.
    source_dialect
        The dialect `sql` is written in: a dialect name such as
        ``"postgres"``, ``"bigquery"`` or ``"snowflake"``, optionally followed
        by settings. The user guide's Dialects page lists the names and
        settings. Left out, the `source_dialect` option (see `options`), as
        for `run_mocked`.
    schemas
        Column types for mocked tables, as for `run_mocked`.
    strict
        As for `run_mocked`: left out, the `strict` option, which is on unless
        set, so that a mock or schema key that matches nothing fails the test
        instead of testing the wrong table.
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
    list[dict[str, Any]]
        The query's rows, as `run_mocked` returns them.

    Raises
    ------
    AssertionError
        If the rows differ from `expected`.
    TypeError
        If `expected` is not a sequence of mappings.
    """
    __tracebackhide__ = True  # pytest: show the caller's line, not this one
    expected_rows = _check_expected(expected)
    actual = run_mocked(
        sql,
        mocks,
        source_dialect,
        schemas=schemas,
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
        sql, mocks, source_dialect, schemas, select_cte, connection, params
    )
    if rendered is not None:
        parts.append(rendered)
    raise AssertionError("\n\n".join(parts))


def _check_expected(expected: object) -> list[Mapping[str, object]]:
    hint = ""
    if isinstance(expected, str):
        hint = (
            f" `expected` comes third, after `mocks`: if {expected!r} is the "
            f"dialect, pass it as `source_dialect={expected!r}`."
        )
    elif isinstance(expected, Mapping):
        hint = " For a single row, wrap it in a list: `[row]`."
    elif isinstance(expected, Sequence) and all(
        isinstance(row, Mapping) for row in expected
    ):
        return list(cast(Sequence[Mapping[str, object]], expected))
    raise TypeError(
        "`expected` must be a sequence of rows, each a mapping of column names "
        f"to values, not {type(expected).__name__}.{hint}"
    )


def _is_matcher(value: object) -> bool:
    """A custom equality check in place of an ordinary expected value."""
    ordinary = (
        Number,
        datetime.date,
        datetime.time,
        datetime.timedelta,
        Mapping,
        Sequence,
    )
    return not isinstance(value, ordinary) and type(value).__eq__ is not object.__eq__


def _same(a: object, b: object) -> bool:
    """Whether two cell values are equal, by the rules in the docstring of
    `assert_query_result`."""
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    numbers = (int, float, Decimal)
    if isinstance(a, numbers) and isinstance(b, numbers):
        if isinstance(a, float) or isinstance(b, float):
            x, y = float(a), float(b)
            if math.isnan(x) or math.isnan(y):
                return math.isnan(x) and math.isnan(y)
            return math.isclose(x, y, rel_tol=_TOLERANCE)
        return a == b
    if isinstance(a, numbers) and _is_matcher(b):
        # Let the expected object choose the tolerance. No pytest dependency.
        try:
            return (b == a) is True
        except TypeError:
            # approx cannot subtract a float and a Decimal. Compare their
            # exact difference so rounding cannot turn a miss into a match.
            target = getattr(b, "expected", None)
            if (isinstance(a, Decimal) and isinstance(target, float)) or (
                isinstance(a, float) and isinstance(target, Decimal)
            ):
                tolerance = getattr(b, "tolerance", None)
                if isinstance(tolerance, (int, float, Decimal)):
                    if not math.isfinite(a) or not math.isfinite(target):
                        return False
                    return abs(Fraction(a) - Fraction(target)) <= tolerance
            raise
    if isinstance(a, datetime.date) != isinstance(b, datetime.date):
        return False
    if isinstance(a, datetime.datetime) != isinstance(b, datetime.datetime):
        return False  # a date never equals a datetime
    return type(a) is type(b) and a == b or _same_containers(a, b)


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


def _can_pair_rows(actual: list[list[object]], expected: list[list[object]]) -> bool:
    """Find a one-to-one match when the sorted rows disagree.

    A wide tolerance can take a row a narrower one needs. Follow the
    existing pairs until we find a free row, then reassign along that path.
    """
    owner: dict[int, int] = {}
    paired: dict[int, int] = {}
    # Free rows only disappear as we add pairs. A previous search that
    # found no free match for i tells us it can only help via a longer path.
    no_free_match: set[int] = set()

    def match(start: int) -> bool:
        pending = [start]
        deferred: list[int] = []
        via: dict[int, int] = {}
        while pending or deferred:
            i = (pending or deferred).pop()
            for j, row in enumerate(actual):
                if j in via or not all(_same(x, y) for x, y in zip(row, expected[i])):
                    continue
                via[j] = i
                if j in owner:
                    k = owner[j]
                    if k in no_free_match:
                        deferred.append(k)
                    else:
                        pending.append(k)
                    continue
                free: int | None = j
                while free is not None:
                    k = via[free]
                    owner[free] = k
                    paired[k], free = free, paired.get(k)
                return True
            no_free_match.add(i)
        return False

    return all(match(i) for i in range(len(expected)))


def _diff(
    actual: Sequence[Mapping[str, object]],
    expected: Sequence[Mapping[str, object]],
    ignore_row_order: bool,
    ignore_col_order: bool,
) -> list[str]:
    """The differences between two sets of rows, as lines of a message;
    empty when there are none."""
    actual_cols = list(actual[0].keys()) if actual else None
    expected_cols = list(expected[0].keys()) if expected else None
    columns = actual_cols or expected_cols or []
    if actual_cols is not None and expected_cols is not None:
        same_columns = (
            sorted(actual_cols) == sorted(expected_cols)
            if ignore_col_order
            else actual_cols == expected_cols
        )
        if not same_columns:
            return [f"Columns: actual has {actual_cols}, expected has {expected_cols}."]
        if ignore_col_order:
            columns = expected_cols  # the query's columns, in expected's order
    for label, rows in (("actual", actual), ("expected", expected)):
        for i, row in enumerate(rows):
            if sorted(row.keys()) != sorted(columns):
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
        # A matcher's repr need not sort like the numbers it accepts.
        if (
            len(a) == len(e)
            and any(_is_matcher(value) for row in e for value in row)
            and _can_pair_rows(a, e)
        ):
            return []
        lines.insert(0, "Rows are compared sorted, and numbered in that order.")
    return lines


def _rendered_for_failure(
    sql: str,
    mocks: Mapping[str, Sequence[Mapping[str, object]]],
    source_dialect: str,
    schemas: Mapping[str, Mapping[str, SchemaType]] | None,
    select_cte: str | None,
    connection: Any | None,
    params: Sequence[Any] | Mapping[str, Any] | None,
) -> str | None:
    """The SQL that ran, as run_mocked rendered it but pretty-printed and cut
    to its first lines; None if it can't be rendered again."""
    target, where = _run_target(source_dialect, connection)
    escape_percent = params is not None and reads_percent(connection)
    try:
        plan = analyze(sql, mocks, source_dialect=source_dialect, schemas=schemas)
        rendered = plan._render(target, select_cte, True, escape_percent)[0]
    except Exception:
        return None
    lines = rendered.splitlines()
    out = ["The rewritten SQL that ran:", *lines[:_MAX_SQL_LINES]]
    more = len(lines) - _MAX_SQL_LINES
    if more > 0:
        see = (
            f'`analyze(...).to_sql("{target}", pretty=True)`'
            if where is not None
            else "`render_mocked(..., pretty=True)`"
        )
        out.append(f"... {more} more lines: see {see}.")
    return "\n".join(out)
