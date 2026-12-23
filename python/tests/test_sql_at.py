"""Finding the query at the cursor (sql_at in detect.py). In every case "|" marks the cursor."""
import time

import pytest

from text2sql.detect import Positions, sql_at


def at(marked, language="python"):
    """(before, after) for the cursor at "|", or None."""
    index = marked.index("|")
    text = marked[:index] + marked[index + 1:]
    found = sql_at(text, language, Positions(text).position(index))
    return found and (found.before, found.after)


# --- where the cursor is ---------------------------------------------------------------------

@pytest.mark.parametrize("marked, language", [
    ('db.execute("SELECT name FROM customers WHERE |")', "python"),
    ('db.execute("""\n    SELECT name FROM customers WHERE |\n""")', "python"),
    ("db.query(`SELECT name FROM customers WHERE |`)", "typescript"),
    ("SELECT name FROM customers WHERE |", "sql"),
])
def test_trailing_space_is_kept(marked, language):
    assert at(marked, language)[0] == "SELECT name FROM customers WHERE "


def test_cursor_in_the_middle():
    assert at('q = "SELECT | FROM customers"') == ("SELECT ", " FROM customers")


def test_cursor_mid_word():
    assert at('q = "SELECT na|"') == ("SELECT na", "")


def test_cursor_on_a_new_line():
    assert at('q = """\n  SELECT name\n  |\n"""') == ("SELECT name\n  ", "")


def test_emoji_before_the_cursor():
    assert at('q = "😀"; r = "SELECT \'😀\', |"') == ("SELECT '😀', ", "")


def test_side_by_side_strings():
    assert at('q = ("SELECT name "\n     "FROM |")') == ("SELECT name FROM ", "")
    assert at('q = ("SELECT name "\n  |   "FROM t")') is None


# --- not in SQL ------------------------------------------------------------------------------

@pytest.mark.parametrize("marked", [
    'x = 1|\nq = "SELECT 1"',
    'q = "SELECT name"|',
    'q = "hello |"',
    'q = "SEL|"',
    'q = "|SELECT name"',
    'q = "Select an |"',
    'q = "delete from your |"',
    'q = b"SELECT |"',
    'q = "|"',
])
def test_not_in_sql(marked):
    assert at(marked) is None


def test_comments():
    assert at("SELECT name -- the na|\nFROM t", "sql") is None
    assert at("SELECT name -- the name|", "sql") is None
    assert at("SELECT /* a | b */ name", "sql") is None
    assert at("SELECT name -- the name\n|", "sql") == ("SELECT name -- the name\n", "")


def test_interpolations():
    assert at('q = f"SELECT {a|b} FROM t"') is None
    assert at('q = f"SELECT {ab} FROM |"') == ("SELECT {ab} FROM ", "")
    assert at("q = `SELECT ${a|b} FROM t`", "typescript") is None


# --- more than one query ---------------------------------------------------------------------

def test_semicolons():
    assert at("SELECT 1; SELECT | FROM t; SELECT 3;", "sql") == ("SELECT ", " FROM t")
    assert at("SELECT 1; |", "sql") is None
    assert at("SELECT 1|;", "sql") == ("SELECT 1", "")


def test_new_query_above_another():
    assert at("SELECT name FROM |\n\nSELECT 2;", "sql") == ("SELECT name FROM ", "")
    assert at("SELECT name FROM |\n\n-- two\nSELECT 2;", "sql") == ("SELECT name FROM ", "")


def test_new_query_below_one_without_a_semicolon():
    assert at("SELECT 1\n\nSELECT name FROM |", "sql") == ("SELECT name FROM ", "")


@pytest.mark.parametrize("marked", [
    "WITH a AS (SELECT 1)\n\nSELECT |",
    "SELECT 1\nUNION ALL\n\nSELECT |",
    "SELECT * FROM (\n\nSELECT |)",
])
def test_blank_line_inside_one_query(marked):
    before, _ = at(marked, "sql")
    assert before == marked[:marked.index("|")]


# --- robustness ------------------------------------------------------------------------------

def test_every_cursor_position_is_safe():
    text = 'q = f"SELECT {x} \'a;b\' /* c */ FROM t -- d"; r = ("SELECT é " "FROM 😀")\r\ns = """WITH $$ x"""\n'
    for language in ("python", "typescript", "sql"):
        for line in range(4):
            for character in range(100):
                sql_at(text, language, (line, character))


def test_fast_enough_to_run_while_typing():
    text = 'def f(db):\n    return db.execute("SELECT a, b FROM t WHERE x = 1")\n\n' * 700   # 2,100 lines
    t0 = time.perf_counter()
    assert sql_at(text, "python", (1, 40)) is not None
    assert time.perf_counter() - t0 < 0.5   # generous, for slow machines
