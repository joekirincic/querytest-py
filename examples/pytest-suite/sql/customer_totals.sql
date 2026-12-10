-- Each customer's total spend on paid orders, for the invoicing system.
SELECT customer_id, SUM(amount)::NUMERIC AS total
FROM shop.orders
WHERE status = 'paid'
GROUP BY customer_id
ORDER BY customer_id
