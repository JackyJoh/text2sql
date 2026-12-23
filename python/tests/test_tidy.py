"""Shortening and checking suggestions (tidy.py). "|" marks the cursor."""
import pytest

from text2sql.detect import Positions, sql_at
from text2sql.select_tables import read_tables
from text2sql.tidy import tidy

TABLES = read_tables("""
CREATE TABLE customers (id bigint PRIMARY KEY, name text, country text, created_at date);
CREATE TABLE orders (id bigint PRIMARY KEY, customer_id bigint REFERENCES customers(id), status text, total numeric);
CREATE VIEW big_orders AS SELECT * FROM orders WHERE total > 100;
""")


def shown(marked, suggestion, language="sql", tables=TABLES, **options):
    index = marked.index("|")
    text = marked[:index] + marked[index + 1:]
    query = sql_at(text, language, Positions(text).position(index))
    return tidy(query, suggestion, tables, **options)


# --- trim ------------------------------------------------------------------------------------

@pytest.mark.parametrize("marked, suggestion, expected", [
    ("SELECT name |", "FROM customers WHERE id IN (SELECT customer_id FROM orders", "FROM customers"),
    ("SELECT |", "name, country FROM customers", "name, country"),
    ("SELECT na|", "me FROM customers", "me"),
    ("SELECT name FR|", "OM customers WHERE id = 1", "OM customers"),
    ("SELECT name FROM customers|", " WHERE id = 1 ORDER BY name", " WHERE id = 1"),
    ("SELECT name FROM customers WHERE |", "country = 'US' GROUP BY name", "country = 'US'"),
    ("SELECT name FROM customers c |", "LEFT JOIN orders o ON o.customer_id = c.id WHERE o.id IS NULL",
     "LEFT JOIN orders o ON o.customer_id = c.id"),
    ("SELECT name FROM customers c LEFT |", "JOIN orders o ON o.customer_id = c.id", "JOIN orders o ON o.customer_id = c.id"),
    ("SELECT name FROM customers |", "UNION ALL SELECT status FROM orders", "UNION ALL SELECT status"),
    # a subquery inside the suggestion stays whole
    ("SELECT name FROM customers WHERE |", "id IN (SELECT customer_id FROM orders WHERE total > 5) ORDER BY name",
     "id IN (SELECT customer_id FROM orders WHERE total > 5)"),
    # the cursor is inside a subquery
    ("SELECT name FROM customers WHERE id IN (SELECT customer_id |", "FROM orders WHERE total > 5)", "FROM orders"),
    # words that look like clauses but aren't
    ("SELECT EXTRACT(|", "YEAR FROM created_at) FROM customers", "YEAR FROM created_at)"),
    ("DELETE |", "FROM orders WHERE id = 1", "FROM orders"),
])
def test_one_clause(marked, suggestion, expected):
    assert shown(marked, suggestion) == expected


def test_whole_query():
    text = "FROM customers WHERE country = 'US' ORDER BY name"
    assert shown("SELECT name |", text, whole=True) == text


def test_text_after_the_cursor_gets_the_whole_gap():
    text = "FROM customers c JOIN orders o ON o.customer_id = c.id "
    assert shown("SELECT c.name | WHERE o.total > 5", text) == text


def test_cut_off():
    assert shown("SELECT name |", "FROM customers WHERE id IN (1, 2,", cut_off=True) == "FROM customers"
    assert shown("SELECT name FROM customers WHERE |", "id IN (1, 2, 3)", cut_off=True) == ""


# --- check -----------------------------------------------------------------------------------

@pytest.mark.parametrize("marked, suggestion", [
    ("SELECT name FROM |", "custmers"),
    ("SELECT name FROM customers WHERE |", "age > 30"),
    ("SELECT c.name FROM customers c WHERE |", "c.age > 30"),
    ("SELECT c.name FROM customers c WHERE |", "o.total > 30"),          # o isn't joined
    ("SELECT name FROM customers WHERE |", "total > 30"),                # that's in orders
    ("SELECT name FROM customers WHERE |", "id IN (SELECT customer_id FROM orders"),
    ("SELECT name FROM customers WHERE |", "id = 1)"),
    ("SELECT name FROM customers WHERE |", "country = 'US"),
    ("SELECT name FROM customers WHERE |", "country = = 'US'"),
    ("SELECT name FROM customers|", "WHERE id = 1"),                     # no space between
])
def test_hidden(marked, suggestion):
    assert shown(marked, suggestion) == ""


@pytest.mark.parametrize("marked, suggestion", [
    ("SELECT name FROM |", "public.customers"),
    ("SELECT name FROM customers WHERE |", "Country = 'US' AND created_at > now() - INTERVAL '7 days'"),
    ("SELECT name FROM customers WHERE |", "created_at > CURRENT_DATE"),
    ("SELECT c.|", "name"),
    ("SELECT name FROM customers WHERE id IN (SELECT |", "customer_id"),   # no inner FROM yet
    ("SELECT name FROM customers WHERE id IN (SELECT |", "o.customer_id"),
    ("SELECT COUNT(|)", "DISTINCT name"),
    ("SELECT COUNT(|", "name)"),
    ("SELECT country, COUNT(*) AS n FROM customers GROUP BY country ORDER BY |", "n DESC"),
    ("WITH big AS (SELECT customer_id AS who FROM orders) SELECT |", "who"),
    ("WITH big AS (SELECT customer_id AS who FROM orders) SELECT who |", "FROM big"),
    ("SELECT * FROM big_orders WHERE |", "whatever = 1"),                # a view: columns unknown
    ("SELECT g FROM |", "generate_series(1, 9) g"),
    ("SELECT table_name FROM |", "information_schema.tables"),
    ("INSERT INTO orders (id, |", "status)"),
    ("UPDATE orders SET |", "status = 'paid'"),
    ("SELECT age |", "FROM customers"),                                  # the user's mistake, not ours
    ("SELECT name FROM customers WHERE country = 'U|'", "S"),
])
def test_shown(marked, suggestion):
    assert shown(marked, suggestion) == suggestion


def test_no_from_yet():
    """Any table's column will do, but it has to be in one of them."""
    tables = TABLES[:2]   # without the view, whose columns we can't tell
    assert shown("SELECT |", "status", tables=tables) == "status"
    assert shown("SELECT |", "age", tables=tables) == ""


def test_without_a_table_list_names_are_not_checked():
    assert shown("SELECT name FROM |", "anything", tables=()) == "anything"


# --- the string it's in ----------------------------------------------------------------------

def test_interpolations_and_parameters():
    assert shown('q = f"SELECT name FROM {table} WHERE |"', "id = %s", "python") == "id = %s"
    assert shown('q = "SELECT name FROM customers WHERE id = %s AND |"', "country = %s", "python") == "country = %s"


def test_no_line_breaks_in_a_one_line_string():
    assert shown('q = "SELECT name FROM customers WHERE |"', "id = 1\n    AND name = 'a'", "python") == "id = 1 AND name = 'a'"
    assert shown('q = """SELECT name FROM customers WHERE |"""', "id = 1\n  AND name = 'a'", "python") == "id = 1\n  AND name = 'a'"


def test_quotes_that_would_end_the_string():
    assert shown("q = 'SELECT name FROM customers WHERE |'", "country = 'US'", "python") == "country = \\'US\\'"
    assert shown("q = `SELECT |`", "`name`", "typescript") == ""
