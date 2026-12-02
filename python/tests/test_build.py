"""build() must reproduce the three example prompts in text2sql-model/docs/wrapper_design.md,
section 2, character for character."""
from text2sql.build import build
from text2sql.config import load_model_config
from text2sql.inputs import File, PromptInput

QWEN = load_model_config("qwen2.5-coder-3b-sql").tokens

SCHEMA = """\
CREATE TABLE customers (
  id bigint PRIMARY KEY,
  email text NOT NULL,
  name text,
  country text, -- e.g. 'US', 'DE'
  created_at timestamptz NOT NULL
);
CREATE TABLE products (
  id bigint PRIMARY KEY,
  name text NOT NULL,
  category text, -- e.g. 'shoes', 'bags'
  price_cents integer NOT NULL
);
CREATE TABLE orders (
  id bigint PRIMARY KEY,
  customer_id bigint NOT NULL REFERENCES customers(id),
  status text NOT NULL, -- 'pending', 'paid', 'refunded'
  created_at timestamptz NOT NULL
);
CREATE TABLE order_items (
  order_id bigint NOT NULL REFERENCES orders(id),
  product_id bigint NOT NULL REFERENCES products(id),
  quantity integer NOT NULL,
  unit_price_cents integer NOT NULL, -- price when sold
  PRIMARY KEY (order_id, product_id)
);"""

# Block 0: identical at the start of every prompt for this database.
BLOCK0 = "<|repo_name|>shop\n<|file_sep|>schema.sql\n-- dialect: postgres\n" + SCHEMA + "\n"


def shop(**kw) -> PromptInput:
    return PromptInput(repo_name="shop", dialect="postgres", schema_ddl=SCHEMA, **kw)


def test_nl2sql():
    lock = File(
        path="sql.lock/revenue_by_country.sql",
        text="""\
-- revenue by country, paid orders only
SELECT c.country, SUM(oi.quantity * oi.unit_price_cents) / 100.0 AS revenue
FROM customers AS c
JOIN orders AS o ON o.customer_id = c.id
JOIN order_items AS oi ON oi.order_id = o.id
WHERE o.status = 'paid'
GROUP BY c.country;""",
    )
    p = shop(current_path="query.sql", prefix="-- top 5 customers by revenue\n", suffix="",
             repo_queries=[lock])
    expected = BLOCK0 + """\
<|file_sep|>sql.lock/revenue_by_country.sql
-- revenue by country, paid orders only
SELECT c.country, SUM(oi.quantity * oi.unit_price_cents) / 100.0 AS revenue
FROM customers AS c
JOIN orders AS o ON o.customer_id = c.id
JOIN order_items AS oi ON oi.order_id = o.id
WHERE o.status = 'paid'
GROUP BY c.country;
<|file_sep|>query.sql
<|fim_prefix|>-- top 5 customers by revenue
<|fim_suffix|><|fim_middle|>"""
    assert build(p, QWEN) == expected


def test_autofill_in_python():
    prefix = '''\
def refunds_by_category(conn, since):
    return conn.execute(
        """
        SELECT p.category, COUNT(*) AS refunds
        FROM orders AS o
        JOIN order_items AS oi ON '''
    suffix = '''
        WHERE o.status = 'refunded' AND o.created_at >= %s
        GROUP BY p.category
        """,
        (since,),
    ).fetchall()
'''
    p = shop(current_path="app/reports.py", prefix=prefix, suffix=suffix)
    expected = BLOCK0 + "<|file_sep|>app/reports.py\n<|fim_prefix|>" + prefix \
        + "<|fim_suffix|>" + suffix + "<|fim_middle|>"
    assert build(p, QWEN) == expected


def test_explain():
    sql = """\
SELECT c.country, COUNT(DISTINCT o.customer_id) AS buyers
FROM orders AS o
JOIN customers AS c ON c.id = o.customer_id
WHERE o.status = 'paid' AND o.created_at >= now() - interval '30 days'
GROUP BY c.country
ORDER BY buyers DESC;
"""
    p = shop(current_path="query.sql", prefix="-- ", suffix="\n" + sql)
    expected = BLOCK0 + "<|file_sep|>query.sql\n<|fim_prefix|>-- <|fim_suffix|>\n" + sql \
        + "<|fim_middle|>"
    assert build(p, QWEN) == expected


def test_hints_file():
    p = shop(current_path="query.sql", prefix="-- paid orders\n", suffix="",
             hints=["-- note: paid means status = 'paid'", "-- value: orders.status = 'paid'"])
    expected = BLOCK0 + """\
<|file_sep|>hints.sql
-- note: paid means status = 'paid'
-- value: orders.status = 'paid'
<|file_sep|>query.sql
<|fim_prefix|>-- paid orders
<|fim_suffix|><|fim_middle|>"""
    assert build(p, QWEN) == expected


def test_order_repo_queries_then_hints():
    q1 = File("sql.lock/a.sql", "SELECT 1;")
    q2 = File("sql.lock/b.sql", "SELECT 2;")
    p = shop(current_path="query.sql", prefix="", suffix="", repo_queries=[q1, q2],
             hints=["-- note: x"])
    expected = BLOCK0 + (
        "<|file_sep|>sql.lock/a.sql\nSELECT 1;\n"
        "<|file_sep|>sql.lock/b.sql\nSELECT 2;\n"
        "<|file_sep|>hints.sql\n-- note: x\n"
        "<|file_sep|>query.sql\n<|fim_prefix|><|fim_suffix|><|fim_middle|>"
    )
    assert build(p, QWEN) == expected
