from querytest import run_mocked

# Revenue per order, with a bug: joining refunds repeats each order once per
# refund, so the order's amount is summed once per refund.
SQL = """
SELECT o.id, SUM(o.amount) AS revenue
FROM orders AS o
LEFT JOIN refunds AS r ON r.order_id = o.id
GROUP BY o.id
"""
orders = [{"id": 1, "amount": 20}]

one_refund = [{"order_id": 1, "amount": 2}]
rows = run_mocked(SQL, {"orders": orders, "refunds": one_refund}, "postgres")
assert rows == [{"id": 1, "revenue": 20}]  # passes: one refund hides the bug

two_refunds = [{"order_id": 1, "amount": 2}, {"order_id": 1, "amount": 3}]
rows = run_mocked(SQL, {"orders": orders, "refunds": two_refunds}, "postgres")
assert rows == [{"id": 1, "revenue": 40}]  # the fan-out shows
