"""The translation stress-test corpus.

Each `Case` exercises one Postgres- or Redshift-flavored construct and asserts
that querytest's `source -> duckdb` translation preserves its meaning. Cases are
authored here (typed Python, so mock inputs like dates and Decimals stay
native); their expected output rows — the *goldens* — live outside this file
(`goldens.json` for engine-authored Postgres truth, `provisional_goldens.py`
for hand-authored Redshift truth pending a real cluster).

Authoring contract:
  * every projected column carries an explicit alias (comparison is by name);
  * inputs are *discriminating* — chosen so a silent mistranslation changes the
    result (a Sunday for `dow`, a NULL for `NVL`, 7/2 for integer division);
  * `note` records why the input exposes the divergence.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from typing import Any

from querytest import QueryTestType as T
from querytest import mock_table


@dataclass(frozen=True)
class Case:
    id: str
    dialect: str  # "postgres" | "redshift"
    family: str  # datetime | null_conditional | numeric | string | semi_structured
    sql: str
    mocks: dict[str, list[dict[str, Any]]]
    note: str
    types: dict[str, dict[str, Any]] = field(default_factory=dict)  # by table
    ordered: bool = False  # True -> compare row order too (case carries ORDER BY)

    @property
    def typed_mocks(self) -> dict[str, Any]:
        """`mocks`, each table with `types` wrapped in `mock_table`."""
        return {
            table: mock_table(rows, types=self.types[table])
            if table in self.types
            else rows
            for table, rows in self.mocks.items()
        }


# A Sunday, so Postgres/Redshift DOW=0 vs any Monday-based numbering diverges.
_SUNDAY = datetime.datetime(2024, 1, 7, 13, 30, 0)

CASES: list[Case] = [
    # ---- Family 1: date/time -------------------------------------------------
    Case(
        "pg_extract_dow",
        "postgres",
        "datetime",
        "SELECT EXTRACT(DOW FROM ts) AS dow FROM t",
        {"t": [{"ts": _SUNDAY}]},
        "Sunday: Postgres DOW numbers Sunday=0; a Monday-based mapping would differ.",
        types={"t": {"ts": T.TIMESTAMP}},
    ),
    Case(
        "pg_date_trunc_month",
        "postgres",
        "datetime",
        "SELECT date_trunc('month', ts) AS m FROM t",
        {"t": [{"ts": _SUNDAY}]},
        "Truncation to month start; format/type must survive translation.",
        types={"t": {"ts": T.TIMESTAMP}},
    ),
    Case(
        "pg_to_char_date",
        "postgres",
        "datetime",
        "SELECT to_char(ts, 'YYYY-MM-DD') AS s FROM t",
        {"t": [{"ts": _SUNDAY}]},
        "Postgres format string must map to DuckDB strftime, not pass through.",
        types={"t": {"ts": T.TIMESTAMP}},
    ),
    Case(
        "rs_dateadd_month_end",
        "redshift",
        "datetime",
        "SELECT DATEADD(month, 1, ts) AS d FROM t",
        {"t": [{"ts": datetime.datetime(2024, 1, 31, 0, 0, 0)}]},
        "Jan 31 + 1 month: month-end clamping (Feb 29, leap 2024) is dialect-specific.",
        types={"t": {"ts": T.TIMESTAMP}},
    ),
    Case(
        "rs_datediff_day",
        "redshift",
        "datetime",
        "SELECT DATEDIFF(day, a, b) AS d FROM t",
        {
            "t": [
                {
                    "a": datetime.datetime(2024, 1, 1, 23, 0, 0),
                    "b": datetime.datetime(2024, 1, 2, 1, 0, 0),
                }
            ]
        },
        "2h apart across midnight: DATEDIFF(day) counts boundary crossings = 1.",
        types={"t": {"a": T.TIMESTAMP, "b": T.TIMESTAMP}},
    ),
    Case(
        "rs_date_part_dow",
        "redshift",
        "datetime",
        "SELECT DATE_PART(dow, ts) AS dow FROM t",
        {"t": [{"ts": _SUNDAY}]},
        "Redshift DATE_PART(dow) Sunday=0; DuckDB dayofweek numbering must match.",
        types={"t": {"ts": T.TIMESTAMP}},
    ),
    # ---- Family 2: null / conditional ---------------------------------------
    Case(
        "rs_nvl_null",
        "redshift",
        "null_conditional",
        "SELECT NVL(a, 0) AS c FROM t",
        {"t": [{"a": None}, {"a": 5}]},
        "First row NULL: NVL must coalesce to 0, not leave NULL.",
        types={"t": {"a": T.INT}},
    ),
    Case(
        "rs_decode",
        "redshift",
        "null_conditional",
        "SELECT DECODE(a, 1, 'one', 2, 'two', 'other') AS c FROM t",
        {"t": [{"a": 1}, {"a": 2}, {"a": 9}]},
        "DECODE is Redshift's CASE sugar incl. a default; 9 -> 'other'.",
        types={"t": {"a": T.INT}},
    ),
    Case(
        "rs_nvl2",
        "redshift",
        "null_conditional",
        "SELECT NVL2(a, 'has', 'empty') AS c FROM t",
        {"t": [{"a": None}, {"a": 1}]},
        "NVL2 picks by NULL-ness of the first arg, not its truthiness.",
        types={"t": {"a": T.INT}},
    ),
    Case(
        "pg_nullif",
        "postgres",
        "null_conditional",
        "SELECT NULLIF(a, 0) AS c FROM t",
        {"t": [{"a": 0}, {"a": 3}]},
        "NULLIF(0,0) -> NULL; guards against it being dropped in translation.",
        types={"t": {"a": T.INT}},
    ),
    Case(
        "pg_is_distinct_from",
        "postgres",
        "null_conditional",
        "SELECT (a IS DISTINCT FROM b) AS c FROM t",
        {"t": [{"a": None, "b": None}, {"a": 1, "b": None}]},
        "NULL IS DISTINCT FROM NULL is FALSE — three-valued logic must survive.",
        types={"t": {"a": T.INT, "b": T.INT}},
    ),
    # ---- Family 3: numeric ---------------------------------------------------
    Case(
        "pg_integer_division",
        "postgres",
        "numeric",
        "SELECT a / b AS c FROM t",
        {"t": [{"a": 7, "b": 2}]},
        "7/2: Postgres integer division truncates to 3; DuckDB '/' gives 3.5.",
        types={"t": {"a": T.INT, "b": T.INT}},
    ),
    Case(
        "pg_round_half",
        "postgres",
        "numeric",
        "SELECT ROUND(a, 0) AS c FROM t",
        # Floats (not Decimal) so the mock renders as numeric literals — a
        # multi-row Decimal/date/timestamp column hits a separate querytest
        # mock-encoding bug (silently becomes VARCHAR on DuckDB), which would
        # masquerade as a translation gap. See findings report.
        {"t": [{"a": 2.5}, {"a": 3.5}]},
        "2.5 / 3.5: half-away-from-zero (3, 4) vs banker's rounding (2, 4).",
    ),
    Case(
        "pg_mod",
        "postgres",
        "numeric",
        "SELECT MOD(a, b) AS c FROM t",
        {"t": [{"a": -7, "b": 3}]},
        "Sign of MOD with a negative dividend is dialect-sensitive.",
        types={"t": {"a": T.INT, "b": T.INT}},
    ),
    # ---- Family 4: string ----------------------------------------------------
    Case(
        "rs_len",
        "redshift",
        "string",
        "SELECT LEN(col) AS n FROM t",
        {"t": [{"col": "abc"}]},
        "Redshift LEN maps to LENGTH; a passthrough would error on DuckDB.",
        types={"t": {"col": T.TEXT}},
    ),
    Case(
        "rs_split_part",
        "redshift",
        "string",
        "SELECT SPLIT_PART(col, ',', 2) AS c FROM t",
        {"t": [{"col": "a,b,c"}]},
        "1-indexed 2nd field -> 'b'; off-by-one indexing would diverge.",
        types={"t": {"col": T.TEXT}},
    ),
    Case(
        "pg_position",
        "postgres",
        "string",
        "SELECT POSITION('b' IN col) AS p FROM t",
        {"t": [{"col": "abc"}]},
        "POSITION is 1-indexed -> 2; a 0-indexed target would diverge.",
        types={"t": {"col": T.TEXT}},
    ),
    Case(
        "pg_concat_null",
        "postgres",
        "string",
        "SELECT (col || 'x') AS c FROM t",
        {"t": [{"col": None}, {"col": "a"}]},
        "NULL || 'x' is NULL in Postgres; concat null-handling must survive.",
        types={"t": {"col": T.TEXT}},
    ),
    Case(
        "rs_listagg",
        "redshift",
        "string",
        "SELECT LISTAGG(col, ',') WITHIN GROUP (ORDER BY col) AS s FROM t",
        {"t": [{"col": "b"}, {"col": "a"}, {"col": "c"}]},
        "Ordered LISTAGG -> 'a,b,c'; maps to DuckDB string_agg with ORDER BY.",
        types={"t": {"col": T.TEXT}},
    ),
    # ---- Family 5: semi-structured ------------------------------------------
    Case(
        "pg_json_arrow_text",
        "postgres",
        "semi_structured",
        "SELECT (j ->> 'k') AS v FROM t",
        {"t": [{"j": '{"k": "v1"}'}]},
        "Postgres ->> extracts a JSON field as text; operator must map to DuckDB.",
        types={"t": {"j": T.JSON}},
    ),
    Case(
        "pg_json_nested",
        "postgres",
        "semi_structured",
        "SELECT (j -> 'a' ->> 'b') AS v FROM t",
        {"t": [{"j": '{"a": {"b": "deep"}}'}]},
        "Chained -> then ->> for nested access -> 'deep'.",
        types={"t": {"j": T.JSON}},
    ),
    Case(
        "rs_json_extract_path_text",
        "redshift",
        "semi_structured",
        "SELECT JSON_EXTRACT_PATH_TEXT(col, 'k') AS v FROM t",
        {"t": [{"col": '{"k": "v2"}'}]},
        "Redshift JSON_EXTRACT_PATH_TEXT over a varchar JSON doc -> 'v2'.",
        types={"t": {"col": T.TEXT}},
    ),
]


def cases_by_dialect(dialect: str) -> list[Case]:
    return [c for c in CASES if c.dialect == dialect]
