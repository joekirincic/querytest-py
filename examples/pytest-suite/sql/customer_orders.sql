-- One customer's orders, newest first, without cancelled ones.
SELECT id, status
FROM shop.orders
WHERE customer_id = %(customer_id)s
  AND status <> 'cancelled'
ORDER BY created_at DESC
