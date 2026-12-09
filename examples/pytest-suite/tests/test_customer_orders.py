ORDERS = [
    {"id": 1, "customer_id": 7, "status": "paid", "created_at": "2024-03-01"},
    {"id": 2, "customer_id": 7, "status": "cancelled", "created_at": "2024-03-02"},
    {"id": 3, "customer_id": 7, "status": "pending", "created_at": "2024-03-03"},
    {"id": 4, "customer_id": 8, "status": "paid", "created_at": "2024-03-04"},
]


def test_one_customers_orders_newest_first(run_sql):
    rows = run_sql(
        "customer_orders",
        mocks={"shop.orders": ORDERS},
        schemas={"shop.orders": {"created_at": "TIMESTAMP"}},
        params={"customer_id": 7},
    )
    assert rows == [{"id": 3, "status": "pending"}, {"id": 1, "status": "paid"}]
