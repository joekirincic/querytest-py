from querytest import assert_query_result

REPEAT_CUSTOMERS = """
WITH orders_per_customer AS (
  SELECT customer_id, COUNT(*) AS orders
  FROM shop.orders
  GROUP BY customer_id
)
SELECT COUNT(*) AS repeat_customers
FROM orders_per_customer
WHERE orders > 1
"""

assert_query_result(
    REPEAT_CUSTOMERS,
    mocks={
        "shop.orders": [
            {"customer_id": 1},
            {"customer_id": 1},
            {"customer_id": 2},
        ],
    },
    expected=[
        {"customer_id": 1, "orders": 2},
        {"customer_id": 2, "orders": 1},
    ],
    source_dialect="postgres",
    select_cte="orders_per_customer",
    ignore_row_order=True,
)
