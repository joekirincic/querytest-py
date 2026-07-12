from __future__ import annotations

from typing import Any


def execute(rewritten_sql: str, connection: Any | None = None) -> list[dict]:
    if connection is None:
        import duckdb

        connection = duckdb.connect(":memory:")

    cursor = connection.cursor()
    cursor.execute(rewritten_sql)
    columns = [d[0] for d in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]
