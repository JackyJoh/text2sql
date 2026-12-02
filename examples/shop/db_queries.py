"""Sample app code for trying the extension: highlight any SQL string below, right-click, and
choose text2sql: Explain. The schema these queries use is in schema.sql next to this file."""


def top_customers_last_month(conn, n=5):
    return conn.execute("""
        SELECT c.name, SUM(oi.quantity * oi.unit_price) AS total_spend
        FROM customers c
        JOIN orders o ON o.customer_id = c.id
        JOIN order_items oi ON oi.order_id = o.id
        WHERE o.status <> 'cancelled'
          AND o.created_at >= date_trunc('month', now()) - INTERVAL '1 month'
          AND o.created_at < date_trunc('month', now())
        GROUP BY c.name
        ORDER BY total_spend DESC
        LIMIT %s
    """, (n,)).fetchall()


def customers_per_country(conn):
    return conn.execute("""
        SELECT country, COUNT(*) AS customers
        FROM customers
        GROUP BY country
        ORDER BY customers DESC
    """).fetchall()


def low_stock(conn, threshold=15):
    return conn.execute(
        "SELECT name, stock FROM products WHERE stock < %s ORDER BY stock", (threshold,)
    ).fetchall()


def orders_last_7_days(conn):
    return conn.execute("""
        SELECT o.id, c.name, o.status, o.created_at
        FROM orders o
        JOIN customers c ON c.id = o.customer_id
        WHERE o.created_at >= now() - INTERVAL '7 days'
        ORDER BY o.created_at DESC
    """).fetchall()


def orders_for_customer(conn, customer_id):
    return conn.execute("""
        SELECT o.id, o.status, SUM(oi.quantity * oi.unit_price) AS total
        FROM orders o
        JOIN order_items oi ON oi.order_id = o.id
        WHERE o.customer_id = %s
        GROUP BY o.id, o.status
    """, (customer_id,)).fetchall()


def repeat_customers(conn, min_orders=3):
    return conn.execute("""
        SELECT c.name, COUNT(o.id) AS orders
        FROM customers c
        JOIN orders o ON o.customer_id = c.id
        GROUP BY c.name
        HAVING COUNT(o.id) >= %s
    """, (min_orders,)).fetchall()


def never_ordered(conn):
    return conn.execute("""
        SELECT c.name, c.email
        FROM customers c
        LEFT JOIN orders o ON o.customer_id = c.id
        WHERE o.id IS NULL
    """).fetchall()
