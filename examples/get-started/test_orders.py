from querytest import assert_query_result

ORDERS_PER_CUSTOMER = """
SELECT c.name, COUNT(*) AS orders
FROM shop.customers AS c
LEFT JOIN shop.orders AS o ON o.customer_id = c.id
GROUP BY c.name
ORDER BY c.name
"""


def test_a_customer_with_no_orders_counts_zero():
    assert_query_result(
        ORDERS_PER_CUSTOMER,
        mocks={
            "shop.customers": [
                {"id": 1, "name": "Ann"},
                {"id": 2, "name": "Bo"},
            ],
            "shop.orders": [
                {"id": 10, "customer_id": 1},
                {"id": 11, "customer_id": 1},
            ],
        },
        expected=[
            {"name": "Ann", "orders": 2},
            {"name": "Bo", "orders": 0},
        ],
        source_dialect="postgres",
    )
