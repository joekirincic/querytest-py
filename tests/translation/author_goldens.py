"""Offline golden authoring — the ONLY step that touches a real source engine.

Runs each Postgres corpus case against an ephemeral Postgres (testcontainers)
to capture *truth rows*, and writes them to ``goldens.json``. The DuckDB-only
test suite then replays those goldens, so users never need a source engine.

Truth is produced by reusing querytest's own mock injection: render the case
`source -> source` (mocks become CTEs, no real DDL) and execute that on the
engine. Both sides thus receive byte-identical mock inputs; only the dialect
rendering differs — isolating the translation.

Redshift can't be containerized; its goldens are hand-authored in
``provisional_goldens.py`` and are not touched here.

Run:  uv run --no-sync python tests/translation/author_goldens.py
Requires Docker. Dev-only (testcontainers, psycopg).
"""

from __future__ import annotations

import json
from pathlib import Path

import corpus
import normalize
import psycopg
from testcontainers.postgres import PostgresContainer

from querytest import render_mocked

HERE = Path(__file__).parent
GOLDENS = HERE / "goldens.json"


def author(dialect: str = "postgres") -> dict[str, dict]:
    cases = corpus.cases_by_dialect(dialect)
    out: dict[str, dict] = {}
    with PostgresContainer("postgres:16-alpine") as pg:
        conn = psycopg.connect(pg.get_connection_url().replace("+psycopg2", ""))
        for case in cases:
            # Self-contained source SQL: mocks injected as CTEs, rendered in the
            # source dialect. This is the ground-truth query for the engine.
            truth_sql = render_mocked(
                case.sql,
                case.mocks,
                source_dialect=case.dialect,
                target_dialect=case.dialect,
                schemas=case.schemas,
            )
            with conn.cursor() as cur:
                cur.execute(truth_sql)  # ty: ignore[no-matching-overload]
                cols = [d.name for d in cur.description or []]
                rows = [dict(zip(cols, r)) for r in cur.fetchall()]
                conn.commit()
            out[case.id] = {
                "rows": normalize.canon_rows(rows),
                "source": f"{dialect}-container",
                "provisional": False,
            }
            print(f"  authored {case.id}: {len(rows)} row(s)")
        conn.close()
    return out


def main() -> None:
    goldens = author("postgres")
    GOLDENS.write_text(json.dumps(goldens, indent=2, sort_keys=True) + "\n")
    print(f"wrote {GOLDENS} ({len(goldens)} goldens)")


if __name__ == "__main__":
    main()
