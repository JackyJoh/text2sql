"""SQL detection (detect.py): finding strings, splitting statements, the prose guard, and
LSP positions."""
import time

import pytest

from text2sql.detect import Positions, find_sql, split_statements


def found(text, language):
    """(sql, start, end) for each query, for compact asserts."""
    return [(q.sql, q.start, q.end) for q in find_sql(text, language)]


# --- positions -------------------------------------------------------------------------------

def test_positions_ascii():
    p = Positions("ab\ncd")
    assert p.position(0) == (0, 0)
    assert p.position(4) == (1, 1)
    assert p.position(5) == (1, 2)   # end of text
    assert p.index_from_byte(4) == 4


def test_positions_count_utf16_units():
    # é is 1 code point, 2 UTF-8 bytes, 1 UTF-16 unit. 😀 is 1 code point, 4 bytes, 2 units.
    text = "é😀x\n😀y"
    p = Positions(text)
    assert p.index_from_byte(2) == 1     # after é
    assert p.index_from_byte(6) == 2     # after 😀
    assert p.index_from_byte(7) == 3     # after x
    assert p.index_from_byte(8) == 4     # start of line 2
    assert p.index_from_byte(12) == 5    # after the second 😀
    assert p.position(3) == (0, 4)       # é + 😀(2) + x
    assert p.position(5) == (1, 2)
    assert p.position(6) == (1, 3)


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_positions_line_breaks(newline):
    p = Positions(f"a{newline}b")
    assert p.position(len(newline) + 1) == (1, 0)


# --- splitting -------------------------------------------------------------------------------

def spans(text):
    return [text[a:b] for a, b in split_statements(text)]


def test_split_on_semicolons():
    assert spans("SELECT 1; SELECT 2;\n") == ["SELECT 1", "SELECT 2"]


def test_split_ignores_semicolons_in_quotes_and_comments():
    text = "SELECT 'a;b', \"c;d\", `e;f` -- g;h\n FROM t /* i; /* j; */ k; */ WHERE x; SELECT 2"
    assert spans(text) == ["SELECT 'a;b', \"c;d\", `e;f` -- g;h\n FROM t /* i; /* j; */ k; */ WHERE x",
                           "SELECT 2"]


def test_split_doubled_quote_stays_inside():
    assert spans("SELECT 'it''s; fine'; SELECT 2") == ["SELECT 'it''s; fine'", "SELECT 2"]


def test_split_dollar_quoted_bodies():
    text = "CREATE FUNCTION f() RETURNS int AS $body$ SELECT 1; $body$ LANGUAGE sql; SELECT $$a;b$$"
    assert spans(text) == ["CREATE FUNCTION f() RETURNS int AS $body$ SELECT 1; $body$ LANGUAGE sql",
                           "SELECT $$a;b$$"]


def test_split_trims_leading_and_trailing_comments():
    text = "-- top\n/* block */  SELECT 1 /* mid */ + 1  -- tail\n; -- after\n"
    assert spans(text) == ["SELECT 1 /* mid */ + 1"]


def test_split_comment_only_is_nothing():
    assert spans("-- nothing here\n/* or here */ ;;  ") == []


def test_split_sqlite_trigger_is_one_statement():
    text = ("CREATE TEMP TRIGGER tr AFTER INSERT ON t BEGIN\n"
            "  UPDATE t SET a = CASE WHEN 1 THEN 2 END;\n"
            "  DELETE FROM u;\n"
            "END;\nSELECT 1")
    assert spans(text) == [text[:text.index("\nEND;") + 4], "SELECT 1"]


def test_split_begin_outside_a_trigger_splits():
    assert spans("BEGIN; SELECT 1; END;") == ["BEGIN", "SELECT 1", "END"]


def test_split_unclosed_quote_runs_to_end():
    assert spans("SELECT 1; SELECT 'a; b") == ["SELECT 1", "SELECT 'a; b"]


# --- the prose guard -------------------------------------------------------------------------

@pytest.mark.parametrize("text", ["Select an option", "Select one", "SELECT x", "select a, b c",
                                  "begin", "end", "commit", "show results", "use cases"])
def test_prose_is_not_sql(text):
    assert found(text, "sql") == []


@pytest.mark.parametrize("text", ["SELECT 1", "SELECT now()", "SELECT 'a' || 'b'", "SELECT *",
                                  "SELECT x FROM t", "VALUES (1, 2)"])
def test_short_sql_is_sql(text):
    assert [q.sql for q in find_sql(text, "sql")] == [text]


# --- .sql files ------------------------------------------------------------------------------

def test_sql_file_ranges():
    text = "-- header\n\nSELECT a\nFROM t;\n\nUPDATE t SET a = 1  ;\n"
    assert found(text, "sql") == [
        ("SELECT a\nFROM t", (2, 0), (3, 6)),
        ("UPDATE t SET a = 1", (5, 0), (5, 18)),
    ]


def test_sql_file_parameters():
    text = "SELECT * FROM t WHERE a = :a AND b = $1 AND c = ? AND d = %s AND e = %(e)s AND f::int = 1"
    assert [q.sql for q in find_sql(text, "sql")] == [text]


def test_sql_file_trigger():
    text = "CREATE TRIGGER tr AFTER INSERT ON t BEGIN UPDATE t SET a = 1; DELETE FROM u; END;"
    assert [q.sql for q in find_sql(text, "sql")] == [text[:-1]]


def test_sql_file_skips_non_sql_and_keeps_going():
    text = "SELECT 1;\nthis is not sql;\nSELECT 2"
    assert [q.sql for q in find_sql(text, "sql")] == ["SELECT 1", "SELECT 2"]


# --- Python ----------------------------------------------------------------------------------

def test_python_strings():
    text = ('a = "SELECT x FROM t"\n'
            "b = '''\n    SELECT y\n    FROM u\n'''\n"
            'c = "hello"\n')
    assert found(text, "python") == [
        ("SELECT x FROM t", (0, 5), (0, 20)),
        ("SELECT y\n    FROM u", (2, 4), (3, 10)),
    ]


def test_python_bytes_get_nothing():
    assert found('a = b"SELECT 1"\nb = rb"SELECT 1"\nc = Br"SELECT 1"', "python") == []


def test_python_prefixes_are_not_in_the_range():
    assert found('a = rf"SELECT {x} FROM t"', "python") == [("SELECT {x} FROM t", (0, 7), (0, 24))]


def test_python_fstring_interpolations_stay_in_the_text():
    text = 'q = f"SELECT * FROM {table} WHERE id = {ids[0]!r} AND n = \'{name}\'"'
    assert [q.sql for q in find_sql(text, "python")] == \
        ["SELECT * FROM {table} WHERE id = {ids[0]!r} AND n = '{name}'"]


def test_python_semicolon_inside_interpolation_does_not_split():
    text = 'q = f"SELECT * FROM t WHERE a = {\';\'.join(x)}"'
    assert len(find_sql(text, "python")) == 1


def test_python_escapes():
    text = r'q = "SELECT a\nFROM t WHERE b = \"x\""'
    assert [q.sql for q in find_sql(text, "python")] == [r'SELECT a\nFROM t WHERE b = \"x\"']


def test_python_two_statements_in_one_string():
    assert found('q = "SELECT 1; SELECT 2;"', "python") == [
        ("SELECT 1", (0, 5), (0, 13)), ("SELECT 2", (0, 15), (0, 23))]


def test_python_unicode_positions():
    text = 'e = "😀"; q = "SELECT \'😀\' FROM t"'
    assert found(text, "python") == [("SELECT '😀' FROM t", (0, 15), (0, 33))]


def test_python_half_typed_code():
    text = "def f(:\n    q = 'SELECT * FROM t'\n    if"
    assert [q.sql for q in find_sql(text, "python")] == ["SELECT * FROM t"]


def test_python_docstring_is_not_sql():
    assert find_sql('"""Select the rows you want, then delete them."""', "python") == []


# --- TypeScript ------------------------------------------------------------------------------

def test_typescript_strings_and_templates():
    text = ("const a = 'SELECT 1';\n"
            'const b = "DELETE FROM t WHERE id = $1";\n'
            "const c = sql`\n  SELECT * FROM ${table}\n  WHERE x = ${x}\n`;\n"
            'const d = "end";\n')
    assert found(text, "typescript") == [
        ("SELECT 1", (0, 11), (0, 19)),
        ("DELETE FROM t WHERE id = $1", (1, 11), (1, 38)),
        ("SELECT * FROM ${table}\n  WHERE x = ${x}", (3, 2), (4, 16)),
    ]


def test_typescript_template_with_quotes_in_substitution():
    text = "const q = `SELECT * FROM t WHERE a = ${f(';', \"'\")}`;"
    assert len(find_sql(text, "typescript")) == 1


# --- never raises ----------------------------------------------------------------------------

@pytest.mark.parametrize("language", ["python", "typescript", "sql", "cobol"])
@pytest.mark.parametrize("text", ["", "\x00\ud800", "f'{", "`${", "/* /* ", "'", "$$", "\r\r\n😀"])
def test_garbage_never_raises(text, language):
    assert isinstance(find_sql(text, language), list)


def test_unknown_language_finds_nothing():
    assert find_sql("SELECT 1", "cobol") == []


# --- speed -----------------------------------------------------------------------------------

def test_large_python_file_is_fast():
    """5,000 lines with 500 queries, like a big data-access module. Detection runs on every
    edit, so it has to be quick."""
    block = ('def f{i}(conn):\n'
             '    label = "row {i}"\n'
             '    return conn.execute("""\n'
             '        SELECT a, b FROM t{i}\n'
             '        WHERE id = %s\n'
             '    """, (1,))\n'
             '    # done\n'
             '\n'
             '\n'
             '\n')
    text = "".join(block.replace("{i}", str(i)) for i in range(500))
    assert text.count("\n") == 5000
    t0 = time.perf_counter()
    queries = find_sql(text, "python")
    seconds = time.perf_counter() - t0
    assert len(queries) == 500
    assert seconds < 1.0


def test_english_in_a_comment_does_not_hide_the_query():
    sql = "SELECT name -- the name\nFROM t"
    assert [q.sql for q in find_sql(sql, "sql")] == [sql]
