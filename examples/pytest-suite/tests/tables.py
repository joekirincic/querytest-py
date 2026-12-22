"""The column types of the tables the queries read, keyed by table name.

Copy them from your warehouse's information_schema, in the dialect your SQL
is written in. A mock takes the types of the columns its rows have and
ignores the rest, so each test fills in only the columns its query reads.
"""

from querytest import mock_table

TABLES = {
    "shop.orders": {
        "id": "INTEGER",
        "customer_id": "INTEGER",
        "status": "TEXT",
        "created_at": "TIMESTAMPTZ",
        "amount": "NUMERIC(10, 2)",
    },
    "shop.refunds": {
        "id": "INTEGER",
        "order_id": "INTEGER",
        "amount": "NUMERIC(10, 2)",
        "refunded_at": "TIMESTAMPTZ",
    },
}


def typed(table, rows):
    """A mock of `table`, `rows` with the table's column types."""
    return {table: mock_table(rows, types=TABLES[table])}
