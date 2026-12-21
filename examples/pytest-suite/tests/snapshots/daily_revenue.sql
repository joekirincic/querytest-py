/* Revenue per calendar day: paid orders, net of refunds. */
WITH __qt_mock__shop__refunds AS (
  SELECT
    CAST(1 AS INT) AS order_id,
    CAST('1.50' AS DECIMAL(10, 2)) AS amount
), __qt_mock__shop__orders AS (
  SELECT
    CAST(1 AS INT) AS id,
    CAST('paid' AS TEXT) AS status,
    CAST('2024-03-01 09:00:00+00' AS TIMESTAMPTZ) AS created_at,
    CAST('20.00' AS DECIMAL(10, 2)) AS amount
), refunds_by_order AS (
  SELECT
    order_id,
    SUM(amount) AS refunded
  FROM __qt_mock__shop__refunds AS refunds
  GROUP BY
    order_id
)
SELECT
  CAST(o.created_at AS DATE) AS day,
  SUM(o.amount - COALESCE(r.refunded, 0)) AS revenue
FROM __qt_mock__shop__orders AS o
LEFT JOIN refunds_by_order AS r
  ON r.order_id = o.id
WHERE
  o.status = 'paid'
GROUP BY
  CAST(o.created_at AS DATE)
ORDER BY
  day
