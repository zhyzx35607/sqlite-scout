SELECT order_id, customer_name, total_amount
FROM orders
WHERE customer_id = :customer_id;
