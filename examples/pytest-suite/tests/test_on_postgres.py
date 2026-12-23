"""Tests on a real Postgres. Skipped unless DATABASE_URL is set."""

from tables import typed

ORDERS = [
    {"id": 1, "customer_id": 7, "status": "paid", "created_at": "2024-03-01"},
    {"id": 2, "customer_id": 8, "status": "paid", "created_at": "2024-03-02"},
]


def test_customer_orders_on_postgres(check_sql_on_postgres):
    check_sql_on_postgres(
        "customer_orders",
        mocks=typed("shop.orders", ORDERS),
        expected=[{"id": 1, "status": "paid"}],
        params={"customer_id": 7},
    )
