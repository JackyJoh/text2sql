-- Analytics queries on the shop schema (schema.sql), written the way the model's benchmark
-- writes SQL: plain queries with literal values. Highlight one, right-click, and choose
-- text2sql: Explain.

SELECT p.category, SUM(oi.quantity * oi.unit_price) AS revenue
FROM order_items oi
JOIN products p ON p.id = oi.product_id
JOIN orders o ON o.id = oi.order_id
WHERE o.status <> 'cancelled'
GROUP BY p.category
ORDER BY revenue DESC;

SELECT c.country, AVG(t.total) AS avg_order_value
FROM customers c
JOIN (
  SELECT o.id, o.customer_id, SUM(oi.quantity * oi.unit_price) AS total
  FROM orders o
  JOIN order_items oi ON oi.order_id = o.id
  GROUP BY o.id, o.customer_id
) t ON t.customer_id = c.id
GROUP BY c.country;

SELECT p.name
FROM products p
WHERE NOT EXISTS (SELECT 1 FROM order_items oi WHERE oi.product_id = p.id);

SELECT status, COUNT(*) AS orders
FROM orders
WHERE created_at >= '2026-01-01' AND created_at < '2027-01-01'
GROUP BY status;

SELECT name, price
FROM products
WHERE category = 'Electronics'
ORDER BY price DESC
LIMIT 3;

SELECT COUNT(DISTINCT o.customer_id) AS customers
FROM orders o
WHERE o.status = 'delivered';
