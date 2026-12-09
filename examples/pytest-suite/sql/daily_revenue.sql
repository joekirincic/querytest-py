-- Revenue per calendar day: paid orders, net of refunds.
WITH refunds_by_order AS (
    SELECT order_id, SUM(amount) AS refunded
    FROM shop.refunds
    GROUP BY order_id
)
SELECT
    CAST(o.created_at AS DATE) AS day,
    SUM(o.amount - COALESCE(r.refunded, 0)) AS revenue
FROM shop.orders AS o
LEFT JOIN refunds_by_order AS r ON r.order_id = o.id
WHERE o.status = 'paid'
GROUP BY CAST(o.created_at AS DATE)
ORDER BY day
