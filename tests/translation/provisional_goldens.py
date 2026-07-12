"""PROVISIONAL Redshift goldens — hand-authored, NOT engine-verified.

Redshift can't be containerized, so these expected rows are authored by hand
from documented Redshift semantics, pending verification against a real
cluster (run the authoring tool with a Redshift connection to replace them).
Treat a T3 failure against these as "investigate", not "proven bug".

Only a high-confidence subset is filled in; the remaining Redshift cases stay
UNVERIFIED until a real cluster is available.

Rows are raw Python (native types); the loader canonicalizes them.
"""

from __future__ import annotations

from typing import Any

PROVISIONAL: dict[str, list[dict[str, Any]]] = {
    # NVL coalesces the leading NULL to 0.
    "rs_nvl_null": [{"c": 0}, {"c": 5}],
    # DECODE is CASE sugar with a trailing default; 9 falls through to 'other'.
    "rs_decode": [{"c": "one"}, {"c": "two"}, {"c": "other"}],
    # LEN is LENGTH.
    "rs_len": [{"n": 3}],
    # 1-indexed second field of 'a,b,c'.
    "rs_split_part": [{"c": "b"}],
    # Ordered LISTAGG over b,a,c.
    "rs_listagg": [{"s": "a,b,c"}],
    # Redshift DATE_PART(dow) numbers Sunday as 0.
    "rs_date_part_dow": [{"dow": 0}],
}
