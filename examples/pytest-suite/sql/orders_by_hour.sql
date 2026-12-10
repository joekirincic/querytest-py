-- Paid orders per hour of the day.
SELECT EXTRACT(HOUR FROM created_at) AS hour, COUNT(*) AS orders
FROM shop.orders
WHERE status = 'paid'
GROUP BY EXTRACT(HOUR FROM created_at)
ORDER BY hour
