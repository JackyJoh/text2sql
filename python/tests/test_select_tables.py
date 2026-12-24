"""Picking tables for the prompt. No GPU and no download: a fake embedder and a fake llama-server
stand in, and a "token" here is a word or a symbol."""
import re

import pytest

from fake_server import FakeServer
from text2sql.build import build
from text2sql.config import load_model_config
from text2sql.explain import MAX_ANSWER_TOKENS, PromptTooLong, count_table_tokens, explain
from text2sql.inputs import PromptInput
from text2sql.lsp import Settings, handle_explain
from text2sql.select_tables import (MAX_MISSES, embedding_text, fill, fit_tables, named_tables,
                                    neighbors, rank_tables, read_tables, schema_text, split_words)

QWEN = load_model_config("qwen2.5-coder-3b-sql")
LIMIT = QWEN.context - MAX_ANSWER_TOKENS

SHOP = """CREATE TABLE customers (
  id integer PRIMARY KEY,
  country text  -- e.g. 'US', 'DE'
);
CREATE TABLE logins (
  id integer PRIMARY KEY,
  ip text
);
CREATE TABLE orders (
  id integer PRIMARY KEY,
  customer_id integer REFERENCES customers(id),
  total numeric(10, 2)
);
CREATE TABLE refunds (
  order_id integer REFERENCES orders(id),
  reason text
);
CREATE TABLE date (
  day text
);"""


def count(text):
    return len(re.findall(r"\w+|[^\w\s]", text))


def names(tables):
    return [t.name for t in tables]


# --- read_tables -----------------------------------------------------------------------------

def test_tables_keep_their_text_and_order():
    tables = read_tables(SHOP)
    assert names(tables) == ["customers", "logins", "orders", "refunds", "date"]
    assert schema_text(tables) == SHOP
    assert tables[2].columns == ("id", "customer_id", "total")


@pytest.mark.parametrize("header, schema, name", [
    ("CREATE TABLE orders", "", "orders"),
    ("create table if not exists Orders", "", "orders"),
    ("CREATE TEMP TABLE orders", "", "orders"),
    ("CREATE UNLOGGED TABLE orders", "", "orders"),
    ('CREATE TABLE "Order Items"', "", "order items"),
    ("CREATE TABLE `orders`", "", "orders"),
    ("CREATE TABLE [order items]", "", "order items"),
    ('CREATE TABLE "sales"."orders"', "sales", "orders"),
    ("CREATE /* CREATE TABLE x */ TABLE sales.orders", "sales", "orders"),
])
def test_table_names(header, schema, name):
    [t] = read_tables(f"{header} (id integer);")
    assert (t.schema, t.name, t.columns) == (schema, name, ("id",))


def test_other_statements_are_left_out():
    tables = read_tables("""
        SET search_path = public;
        -- CREATE TABLE in_a_comment (id int);
        CREATE TYPE mood AS ENUM ('sad', 'ok');
        CREATE TABLE a (id int, note text DEFAULT 'x; CREATE TABLE in_a_string (id int);');
        CREATE INDEX i ON a (id);
        COMMENT ON TABLE a IS 'CREATE TABLE b';
        INSERT INTO a VALUES (1, 'it''s');
        CREATE OR REPLACE FUNCTION f() RETURNS int AS $$ SELECT 1; $$ LANGUAGE sql;
        DROP VIEW v;""")
    assert names(tables) == ["a"]


@pytest.mark.parametrize("header, schema, name, columns", [
    ("CREATE VIEW paid", "", "paid", ()),
    ("create or replace view Paid", "", "paid", ()),
    ("CREATE TEMP VIEW paid", "", "paid", ()),
    ("CREATE OR REPLACE TEMPORARY VIEW paid", "", "paid", ()),
    ("CREATE RECURSIVE VIEW paid (a, b)", "", "paid", ("a", "b")),
    ("CREATE MATERIALIZED VIEW IF NOT EXISTS paid", "", "paid", ()),
    ('CREATE VIEW "sales"."Paid Orders" ("A", b)', "sales", "paid orders", ("a", "b")),
    ("CREATE VIEW sales.paid WITH (security_barrier)", "sales", "paid", ()),
])
def test_views(header, schema, name, columns):
    ddl = f"{header} AS\n  SELECT id, total FROM orders  -- no refunds\n  WHERE total > 0;"
    [v] = read_tables(ddl)
    assert (v.schema, v.name, v.columns, v.text) == (schema, name, columns, ddl)


def test_view_words():
    """Names, comments and strings; no keywords, functions or one-letter aliases."""
    [v] = read_tables("CREATE VIEW big_spenders (who) AS SELECT c.email, sum(o.total) AS revenue "
                      "FROM customers c LEFT JOIN orders o USING (customer_id) /* lifetime */ "
                      "WHERE o.status IN ('paid') GROUP BY c.email;")
    assert set(v.words) == {"big", "spender", "who", "lifetime", "email", "total", "revenue",
                            "customer", "order", "id", "statu", "paid"}


def test_embedding_text():
    v, w = read_tables("CREATE VIEW v AS SELECT 1; CREATE VIEW w (a, b) AS SELECT 1, 2;")
    assert embedding_text(v) == "v\nCREATE VIEW v AS SELECT 1;"
    assert embedding_text(w) == "w: a, b\nCREATE VIEW w (a, b) AS SELECT 1, 2;"


def test_constraints_are_not_columns():
    [t] = read_tables("CREATE TABLE a (x int, key text, PRIMARY KEY (x, key), CHECK (x > 0), "
                      'CONSTRAINT c UNIQUE (x), "check" int);')
    assert t.columns == ("x", "key", "check")


@pytest.mark.parametrize("body", [
    "b_id int REFERENCES b(id)",
    "b_id int REFERENCES b",
    "b_id int, FOREIGN KEY (b_id) REFERENCES b (id)",
    'b_id int, CONSTRAINT fk FOREIGN KEY (b_id) REFERENCES "B"(id) ON DELETE CASCADE',
])
def test_foreign_keys_in_create_table(body):
    [t] = read_tables(f"CREATE TABLE a ({body});")
    assert t.references == (("", "b"),)


def test_postgres_dump():
    """Links are in ALTER TABLE, and rows with apostrophes sit between them and the tables."""
    a, b = read_tables("""\\restrict abc
SET client_encoding = 'UTF8';
CREATE TABLE public.a (
    id integer NOT NULL,
    b_id integer
);
ALTER TABLE public.a OWNER TO me;
CREATE TABLE public.b (
    id integer NOT NULL
);
COPY public.a (id, b_id) FROM stdin;
1\tit's
\\.
ALTER TABLE ONLY public.b
    ADD CONSTRAINT b_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.a
    ADD CONSTRAINT a_fkey FOREIGN KEY (b_id) REFERENCES public.b(id);
ALTER TABLE ONLY public.a
    ADD CONSTRAINT a_self FOREIGN KEY (id) REFERENCES public.a(id);
""")
    assert a.references == (("public", "b"), ("public", "a"))
    assert a.text.startswith("CREATE TABLE public.a (")
    assert a.text.count("ALTER TABLE ONLY public.a") == 2   # both links are visible to the model
    assert b.text == "CREATE TABLE public.b (\n    id integer NOT NULL\n);"


@pytest.mark.parametrize("ddl", ["", "not sql at all", "CREATE TABLE", "ALTER TABLE", "CREATE",
                                 "CREATE TABLE a (", "CREATE TABLE a (x int REFERENCES",
                                 "CREATE VIEW", "CREATE OR REPLACE", "CREATE VIEW v", "CREATE VIEW v (a,",
                                 "CREATE VIEW v AS", "CREATE VIEW v AS SELECT * FROM",
                                 "CREATE VIEW v AS SELECT 'oops FROM v;", "ALTER VIEW v"])
def test_broken_schema_does_not_raise(ddl):
    read_tables(ddl)


# --- named_tables ----------------------------------------------------------------------------

@pytest.mark.parametrize("sql, expected", [
    ("SELECT * FROM orders", ["orders"]),
    ("select * from ORDERS o join Customers c on c.id = o.customer_id", ["customers", "orders"]),
    ("SELECT * FROM customers, orders", ["customers", "orders"]),
    ("SELECT orders.total", ["orders"]),
    ("SELECT * FROM orders WHERE ", ["orders"]),          # half-typed
    ("SELECT * FROM orders.", ["orders"]),
    ("INSERT INTO orders (id) VALUES (1)", ["orders"]),
    ("UPDATE orders SET total = 0", ["orders"]),
    ("CREATE INDEX i ON orders (total)", ["orders"]),
    ('SELECT * FROM "orders"', ["orders"]),
    ("SELECT * FROM [orders]", ["orders"]),
    ("SELECT * FROM public.orders", ["orders"]),
    ("SELECT * FROM shop.orders", ["orders"]),            # a schema the DDL never mentions
    ("SELECT * FROM db.public.orders", ["orders"]),
    ("SELECT * FROM order_items", []),                    # whole names only
    ("SELECT 'orders' -- customers\n /* logins */", []),
    ("SELECT r.date FROM refunds r", ["refunds"]),        # a column called date
    ("SELECT date(x), x::date, CAST(x AS date) FROM refunds", ["refunds"]),
    ("SELECT count(*) AS orders FROM refunds", ["refunds"]),
    ("SELECT * FROM refunds WHERE reason = :date", ["refunds"]),
    ("SELECT date FROM refunds", ["refunds", "date"]),    # can't tell; better one too many
])
def test_named_tables(sql, expected):
    assert names(named_tables(read_tables(SHOP), sql)) == expected


def test_order_by_is_not_a_table():
    tables = read_tables('CREATE TABLE "order" (id int); CREATE TABLE a (id int);')
    assert names(named_tables(tables, "SELECT * FROM a ORDER BY id")) == ["a"]
    assert names(named_tables(tables, 'SELECT * FROM "order"')) == ["order"]


def test_same_table_name_in_two_schemas():
    tables = read_tables("CREATE TABLE sales.orders (id int); CREATE TABLE old.orders (id int);")
    assert [t.schema for t in named_tables(tables, "SELECT * FROM sales.orders")] == ["sales"]
    assert [t.schema for t in named_tables(tables, "SELECT * FROM orders")] == ["sales", "old"]


# --- rank_tables -----------------------------------------------------------------------------

class FakeEmbedder:
    """Scores a text 1 if it has the given word, else 0. word=None: the embedder isn't available."""

    def __init__(self, word):
        self.word = word

    def similarities(self, question, texts):
        return None if self.word is None else [float(self.word in text) for text in texts]


def test_split_words():
    assert split_words("customerId") == split_words("customer_id") == split_words("Customer IDs")
    assert split_words("categories") == split_words("category")
    assert split_words("movies") == split_words("movie")
    assert split_words("tv_series") == ["tv", "series"]


def test_explain_order():
    """Named, then one foreign key away in either direction, then the rest."""
    ranked = names(rank_tables(read_tables(SHOP), sql="SELECT total FROM orders"))
    assert ranked[0] == "orders"
    assert set(ranked[1:3]) == {"customers", "refunds"}
    assert set(ranked[3:]) == {"logins", "date"}


def test_autocomplete_order():
    """The code around the SQL sorts the tables that the SQL doesn't name."""
    ranked = names(rank_tables(read_tables(SHOP), sql="SELECT * FROM customers WHERE ",
                               text="def recent_logins(ip):"))
    assert ranked[:3] == ["customers", "orders", "logins"]


def test_autocomplete_order_by_meaning():
    """Nothing is named yet, and no table has the words of the code around the SQL."""
    ranked = names(rank_tables(read_tables(SHOP), sql="SELECT ", text="def monthly_revenue():",
                               embedder=FakeEmbedder("total")))
    assert ranked[0] == "orders"


def test_explore_order_by_words():
    """Nothing is named, so the best match comes first and then its neighbors."""
    ranked = names(rank_tables(read_tables(SHOP), text="why were refunds given?"))
    assert ranked[:2] == ["refunds", "orders"]


def test_explore_order_by_meaning():
    """No table has the word "revenue", but the embedder knows which one it's about."""
    tables = read_tables(SHOP)
    assert names(rank_tables(tables, text="revenue", embedder=FakeEmbedder("total")))[0] == "orders"


def test_explore_without_the_embedder_uses_words():
    tables = read_tables(SHOP)
    question = "why were refunds given?"
    assert rank_tables(tables, text=question, embedder=FakeEmbedder(None)) == rank_tables(tables, text=question)


def test_circular_foreign_keys():
    tables = read_tables("""CREATE TABLE a (id int REFERENCES a(id), b_id int REFERENCES b(id));
                            CREATE TABLE b (id int, a_id int REFERENCES a(id));
                            CREATE TABLE c (id int);""")
    assert names(rank_tables(tables, sql="SELECT * FROM a")) == ["a", "b", "c"]


PAID = "CREATE VIEW paid AS SELECT o.id, c.country FROM orders o JOIN customers c ON c.id = o.customer_id;"


@pytest.mark.parametrize("schema", [SHOP + PAID, PAID + SHOP])   # a view may come before its tables
def test_view_then_its_tables(schema):
    tables = read_tables(schema)
    assert names(named_tables(tables, "SELECT * FROM paid")) == ["paid"]
    ranked = names(rank_tables(tables, sql="SELECT * FROM paid"))
    assert ranked[0] == "paid"
    assert set(ranked[1:3]) == {"orders", "customers"}


def test_table_does_not_bring_in_its_views():
    tables = read_tables(SHOP + PAID)
    [orders] = named_tables(tables, "SELECT * FROM orders")
    assert neighbors(tables, [orders]) == {tables[0], tables[3]}   # customers and refunds, not paid


def test_view_on_a_view():
    """One step only: the view it reads from, not that view's tables."""
    tables = read_tables(SHOP + PAID + "CREATE VIEW german AS SELECT * FROM paid;")
    [german] = named_tables(tables, "SELECT * FROM german")
    assert names(neighbors(tables, [german])) == ["paid"]


def test_view_does_not_link_to_itself():
    v, orders = read_tables("CREATE RECURSIVE VIEW v (n) AS SELECT id FROM orders UNION SELECT n FROM v;"
                            "CREATE TABLE orders (id int);")
    assert v.reads_from == (orders.position,)


def test_explore_finds_a_view_by_its_output_names():
    tables = read_tables(SHOP + "CREATE VIEW monthly AS SELECT sum(total) AS revenue FROM orders;")
    assert names(rank_tables(tables, text="what was our revenue?"))[:2] == ["monthly", "orders"]


def test_no_tables():
    assert rank_tables((), sql="SELECT 1", text="anything") == []


# --- fill and fit_tables ---------------------------------------------------------------------

def test_fill_skips_a_big_table_and_tries_the_next():
    big = "CREATE TABLE big (" + ", ".join(f"c{i} int" for i in range(100)) + ");"
    a, big, c = read_tables(f"CREATE TABLE a (id int);{big}CREATE TABLE c (id int);")
    assert names(fill([a, big, c], [a], 60, count)) == ["a", "c"]


def test_fill_stops_counting_when_nothing_fits():
    """Each count is a request to the server, so a huge schema mustn't mean a huge number of them."""
    columns = ", ".join(f"c{i} int" for i in range(100))
    tables = read_tables("".join(f"CREATE TABLE t{i} ({columns});" for i in range(500)))
    counted = []
    fill(tables, [], 50, lambda text: counted.append(text) or count(text))
    assert len(counted) == MAX_MISSES


def test_fit_tables_drops_the_lowest_ranked_if_the_recount_is_over():
    """The whole can be longer than the sum of its parts."""
    a, b, c = read_tables("CREATE TABLE a (id int);CREATE TABLE b (id int);CREATE TABLE c (id int);")

    def count_prompt(prompt):
        return count(prompt) + (5 if len(prompt) > 60 else 0)

    each = count(a.text)
    prompt, n = fit_tables([c, a, b], [c], each * 3, lambda schema: schema, count_prompt, count)
    assert prompt == f"{a.text}\n{c.text}"   # b ranked last; the rest are in schema order
    assert n == each * 2


# --- through explain() and the server ----------------------------------------------------------

def big_schema(n=200):
    """t0 ... t199, each with a foreign key to the one before."""
    tables = []
    for i in range(n):
        link = f" REFERENCES t{i - 1}(id)" if i else ""
        tables.append(f"CREATE TABLE t{i} (\n  id integer PRIMARY KEY,\n  parent_id integer{link},\n"
                      f"  name text,\n  created_at text\n);")
    return "\n".join(tables)


@pytest.fixture
def server():
    count_table_tokens.cache_clear()   # tests share ports and table texts
    s = FakeServer(reply="ok", n_tokens=count)
    yield s
    s.close()


def run(server, sql, schema):
    return explain(sql, schema, "q.py", "sqlite", QWEN, url=server.url, tables=read_tables(schema))


def sent_prompt(server):
    return [body["prompt"] for path, body in server.requests if path == "/completion"][-1]


def test_small_schema_prompt_is_unchanged(server):
    """Even the parts of the file that selection would leave out."""
    schema = "-- my shop\nSET x = 1;\n\n" + SHOP
    run(server, "SELECT total FROM orders;", schema)
    assert sent_prompt(server) == build(PromptInput(
        repo_name="q.py", dialect="sqlite", schema_ddl=schema, current_path="q.py",
        prefix="-- ", suffix="\nSELECT total FROM orders;\n"), QWEN.tokens)
    assert [path for path, _ in server.requests] == ["/tokenize", "/completion"]


def test_big_schema_keeps_the_needed_tables(server):
    schema = big_schema()
    assert count(schema) > LIMIT
    run(server, "SELECT * FROM t150 JOIN t20 ON t20.id = t150.parent_id", schema)
    prompt = sent_prompt(server)
    assert count(prompt) <= LIMIT
    assert LIMIT - count(prompt) < 50   # and it's nearly full
    picked = [int(i) for i in re.findall(r"CREATE TABLE t(\d+) ", prompt)]
    assert {19, 20, 21, 149, 150, 151} <= set(picked)
    assert picked == sorted(set(picked))   # schema order, no repeats


def test_big_schema_keeps_the_view_and_its_tables(server):
    view = "CREATE VIEW v AS SELECT a.name FROM t150 a JOIN t20 b ON b.id = a.parent_id;"
    schema = big_schema() + "\n" + view
    run(server, "SELECT * FROM v", schema)
    prompt = sent_prompt(server)
    assert count(prompt) <= LIMIT
    assert view in prompt
    assert "CREATE TABLE t150 (" in prompt and "CREATE TABLE t20 (" in prompt


def test_tables_are_counted_once(server):
    schema = big_schema()
    run(server, "SELECT * FROM t150", schema)
    server.requests.clear()
    run(server, "SELECT * FROM t150", schema)
    # The full prompt, the prompt without tables, and the final one. No table again.
    assert [path for path, _ in server.requests] == ["/tokenize"] * 3 + ["/completion"]


def test_needed_tables_too_big_is_an_error(server):
    schema = big_schema()
    sql = "SELECT 1 FROM " + ", ".join(f"t{i}" for i in range(150))
    with pytest.raises(PromptTooLong, match="room for"):
        run(server, sql, schema)
    assert all(path == "/tokenize" for path, _ in server.requests)


def test_unreadable_big_schema_is_todays_error(server):
    with pytest.raises(PromptTooLong, match=f"allows {LIMIT}"):
        run(server, "SELECT 1", "word " * 5000)


def test_server_passes_its_tables_on(server):
    schema = big_schema()
    s = Settings(schema_ddl=schema, dialect="sqlite", config=QWEN, url=server.url,
                 tables=read_tables(schema))
    assert handle_explain(s, "SELECT * FROM t150", "q.py")["text"] == "ok"
