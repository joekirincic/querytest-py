"""Tests on a real Postgres. Skipped unless DATABASE_URL is set."""

ORDERS = [
    {"id": 1, "customer_id": 7, "status": "paid", "created_at": "2024-03-01"},
    {"id": 2, "customer_id": 8, "status": "paid", "created_at": "2024-03-02"},
]


def test_customer_orders_on_postgres(check_sql_on_postgres):
    check_sql_on_postgres(
        "customer_orders",
        mocks={"shop.orders": ORDERS},
        expected=[{"id": 1, "status": "paid"}],
        schemas={"shop.orders": {"created_at": "TIMESTAMP"}},
        params={"customer_id": 7},
    )
