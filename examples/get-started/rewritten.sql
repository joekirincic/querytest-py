WITH __qt_mock__shop__customers AS (
  SELECT
    1 AS id,
    'Ann' AS name
  UNION ALL
  SELECT
    2 AS id,
    'Bo' AS name
), __qt_mock__shop__orders AS (
  SELECT
    10 AS id,
    1 AS customer_id
  UNION ALL
  SELECT
    11 AS id,
    1 AS customer_id
)
SELECT
  c.name,
  COUNT(o.id) AS orders
FROM __qt_mock__shop__customers AS c
LEFT JOIN __qt_mock__shop__orders AS o
  ON o.customer_id = c.id
GROUP BY
  c.name
ORDER BY
  c.name
