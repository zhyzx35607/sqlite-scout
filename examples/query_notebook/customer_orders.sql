SELECT order_id, customer_id, customer_name, order_date, status, total_amount
FROM orders
JOIN customers USING (customer_id)
WHERE orders.customer_id = :customer_id
  AND order_date >= :start_date
  AND order_date <= :end_date
ORDER BY order_date, order_id;
