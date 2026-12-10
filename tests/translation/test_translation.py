"""DuckDB-only translation replay suite.

Replays each corpus Case through querytest's ``source -> duckdb`` path and
compares against its committed golden. Runs with **no source engine** — the
goldens were authored offline (Postgres via container, Redshift by hand). This
is what a user's own CI would rely on.

Known, not-yet-remediated gaps are marked ``xfail(strict=True)``: CI stays green
while the gap is tracked, and if a fix lands the xpass flags that the marker
should be removed. Regenerate the findings report to rediscover gaps:
``uv run --no-sync python tests/translation/report.py``.
"""

from __future__ import annotations

import corpus
import normalize
import pytest
from report import load_goldens

from querytest import run_mocked

GOLDENS = load_goldens()

# case id -> reason. Confirmed translation gaps awaiting a fix (see findings).
# pg_integer_division was fixed by the integer-division transform (_translate.py).
KNOWN_GAPS: dict[str, str] = {}


def _params() -> list:
    params = []
    for c in corpus.CASES:
        marks = []
        if c.id in KNOWN_GAPS:
            marks.append(pytest.mark.xfail(reason=KNOWN_GAPS[c.id], strict=True))
        params.append(pytest.param(c, id=c.id, marks=marks))
    return params


# The golden comparison below is the check; a case with a known gap would only
# repeat it as a warning.
@pytest.mark.filterwarnings("ignore::querytest.TranslationGapWarning")
@pytest.mark.parametrize("case", _params())
def test_translation_faithful(case: corpus.Case) -> None:
    # Reaching past this call proves T1/T2 pass (parsed, transpiled, executed).
    # With no connection, run_mocked runs on DuckDB and so translates to it.
    rows = run_mocked(
        case.sql,
        case.mocks,
        source_dialect=case.dialect,
        schemas=case.schemas,
    )
    golden = GOLDENS.get(case.id)
    if golden is None:
        pytest.skip(f"{case.id}: no golden yet (T3 verification pending)")
    equal, why = normalize.rows_equal(
        golden["rows"], normalize.canon_rows(rows), ordered=case.ordered
    )
    assert equal, f"{case.id} diverged from {golden['source']} golden: {why}"
