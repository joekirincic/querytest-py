"""Row normalization and cross-engine comparison for the translation oracle.

Values from a real source engine (Postgres/Redshift) and from DuckDB are
reduced to a canonical, JSON-serializable form so goldens can be stored in
`goldens.json` and compared apples-to-apples. The comparison is:

  * order-insensitive by default (greedy multiset match); ordered opt-in;
  * exact for None / int / bool / str / temporal (ISO, tz preserved) / Decimal;
  * floats compared at a tight relative tolerance (see ``FLOAT_TOL``) so IEEE-754
    representation jitter never fails a case while a real semantic error still
    does. Cross-numeric (int vs Decimal vs float) compares by value.
"""

from __future__ import annotations

import base64
import datetime
from decimal import Decimal
from typing import Any

# Relative tolerance for float comparison. Documented for users in the package
# docs (translation reference): two floats are equal if they agree to ~1e-9
# relative, absorbing representation noise but not genuine divergence.
FLOAT_TOL = 1e-9

Canon = Any  # a JSON-serializable canonical value


def canon_value(v: Any) -> Canon:
    """Reduce a raw cell value to its canonical, JSON-serializable form."""
    if v is None:
        return None
    if isinstance(v, bool):
        return {"$bool": v}  # tagged so it never compares equal to int 0/1
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return {"$float": v}
    if isinstance(v, Decimal):
        return {"$num": str(v)}
    if isinstance(v, (datetime.datetime, datetime.date, datetime.time)):
        return {"$ts": v.isoformat()}
    if isinstance(v, (bytes, bytearray)):
        return {"$b64": base64.b64encode(bytes(v)).decode()}
    if isinstance(v, str):
        return v
    if isinstance(v, (list, tuple)):
        return [canon_value(x) for x in v]
    if isinstance(v, dict):
        return {str(k): canon_value(x) for k, x in v.items()}
    return {"$repr": repr(v)}


def canon_rows(rows: list[dict[str, Any]]) -> list[dict[str, Canon]]:
    return [{k: canon_value(v) for k, v in row.items()} for row in rows]


def _as_number(c: Canon) -> tuple[bool, Any]:
    """Return (is_number, value) for canonical numerics, else (False, None)."""
    if isinstance(c, int) and not isinstance(c, bool):
        return True, c
    if isinstance(c, dict):
        if "$float" in c:
            return True, float(c["$float"])
        if "$num" in c:
            return True, Decimal(c["$num"])
    return False, None


def values_equal(e: Canon, a: Canon) -> bool:
    """Canonical-value equality with numeric tolerance."""
    e_num, ev = _as_number(e)
    a_num, av = _as_number(a)
    if e_num and a_num:
        if isinstance(ev, Decimal) and isinstance(av, Decimal):
            return ev == av  # Decimals compare exactly
        ef, af = float(ev), float(av)
        if ef == af:
            return True
        scale = max(abs(ef), abs(af), 1.0)
        return abs(ef - af) <= FLOAT_TOL * scale
    if isinstance(e, list) and isinstance(a, list):
        return len(e) == len(a) and all(values_equal(x, y) for x, y in zip(e, a))
    if isinstance(e, dict) and isinstance(a, dict):
        return e.keys() == a.keys() and all(values_equal(e[k], a[k]) for k in e)
    return e == a


def _row_equal(e: dict[str, Canon], a: dict[str, Canon]) -> bool:
    return e.keys() == a.keys() and all(values_equal(e[k], a[k]) for k in e)


def rows_equal(
    expected: list[dict[str, Canon]],
    actual: list[dict[str, Canon]],
    *,
    ordered: bool = False,
) -> tuple[bool, str | None]:
    """Compare two lists of *canonical* rows. Returns (equal, reason_if_not)."""
    if len(expected) != len(actual):
        return False, f"row count differs: expected {len(expected)}, got {len(actual)}"
    if ordered:
        for i, (e, a) in enumerate(zip(expected, actual)):
            if not _row_equal(e, a):
                return False, f"row {i} differs: expected {e}, got {a}"
        return True, None
    remaining = list(actual)
    for e in expected:
        for i, a in enumerate(remaining):
            if _row_equal(e, a):
                remaining.pop(i)
                break
        else:
            return False, f"no actual row matches expected {e}"
    return True, None
