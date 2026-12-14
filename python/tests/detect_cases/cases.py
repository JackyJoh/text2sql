"""Data-driven cases.

case(id, tier, category, language, text, expect, **opts)

expect: list of E(...) in file order. Empty list == "no lens at all".
E(src, sql=None, nth=0, abs=None, pos=True)
  src  exact source text of the statement as it sits in `text` (first..last non-ws/non-comment char).
       The expected range is computed FROM THIS by test_detect.to_pos (independent UTF-16 helper).
  sql  expected .sql pattern (whitespace-normalized). Default: same as src.
       "<<>>" matches any non-empty placeholder (use it where src has {x} / ${x}).
  nth  which occurrence of src in text (0-based) when src occurs more than once.
  abs  optional hand-computed ((line,col),(line,col)); test_helper_matches_hand_values checks it against the helper.
  pos  False => do not check the range (only .sql).
opts:
  extras_ok=True : every E must be present, additional results are tolerated.
  garbage=True   : only require "does not crash, returns well-formed list".
  max_seconds=N  : time bound on the implementation call.
"""

W = "<<>>"
CASES = []


def ls(*lines, eol="\n"):
    return eol.join(lines) + eol


def E(src, sql=None, nth=0, abs=None, pos=True):
    return dict(src=src, sql=sql, nth=nth, abs=abs, pos=pos)


def case(id, tier, cat, lang, text, expect=(), **opts):
    CASES.append(dict(id=id, tier=tier, cat=cat, language=lang, text=text, expect=list(expect), **opts))


EMOJI = "\U0001F600"      # 2 UTF-16 units
CJK = "\u540d\u524d"      # 2 BMP chars, 1 unit each
# ===========================================================================================
# MUST: sanity
# ===========================================================================================
case("py_execute", "must", "sanity", "python",
     ls('cur.execute("SELECT id, name FROM users WHERE id = 1")'),
     [E("SELECT id, name FROM users WHERE id = 1", abs=((0, 13), (0, 52)))])
case("ts_template", "must", "sanity", "typescript",
     ls("const q = `SELECT id FROM users WHERE active = 1`;"),
     [E("SELECT id FROM users WHERE active = 1", abs=((0, 11), (0, 48)))])
case("ts_double_quote", "must", "sanity", "typescript",
     ls('db.query("SELECT * FROM orders WHERE total > 10");'),
     [E("SELECT * FROM orders WHERE total > 10", abs=((0, 10), (0, 47)))])
case("ts_single_quote", "must", "sanity", "typescript",
     ls("db.query('SELECT * FROM orders WHERE total > 10');"),
     [E("SELECT * FROM orders WHERE total > 10", abs=((0, 10), (0, 47)))])
case("sql_two_statements", "must", "sanity", "sql",
     ls("SELECT 1 FROM a;", "UPDATE a SET x = 1 WHERE y = 2;"),
     [E("SELECT 1 FROM a", abs=((0, 0), (0, 15))),
      E("UPDATE a SET x = 1 WHERE y = 2", abs=((1, 0), (1, 30)))])
case("py_single_quote", "must", "sanity", "python",
     ls("cur.execute('SELECT id FROM users')"),
     [E("SELECT id FROM users", abs=((0, 13), (0, 33)))])
case("py_triple_double_one_line", "must", "sanity", "python",
     ls('cur.execute("""SELECT id FROM users""")'),
     [E("SELECT id FROM users", abs=((0, 15), (0, 35)))])
case("py_triple_single_one_line", "must", "sanity", "python",
     ls("cur.execute('''SELECT id FROM users''')"),
     [E("SELECT id FROM users", abs=((0, 15), (0, 35)))])

# ===========================================================================================
# MUST: splitter
# ===========================================================================================
case("sql_semicolon_in_single_quotes", "must", "splitter", "sql",
     ls("SELECT * FROM t WHERE a = 'x;y';"),
     [E("SELECT * FROM t WHERE a = 'x;y'", abs=((0, 0), (0, 31)))])
case("sql_escaped_quote", "must", "splitter", "sql",
     ls("SELECT * FROM t WHERE a = 'it''s; ok';", "DELETE FROM t WHERE b = 2;"),
     [E("SELECT * FROM t WHERE a = 'it''s; ok'"), E("DELETE FROM t WHERE b = 2")])
case("sql_double_quoted_identifiers", "must", "splitter", "sql",
     ls('SELECT "we;ird" FROM "t;b";', "SELECT 1 FROM x;"),
     [E('SELECT "we;ird" FROM "t;b"'), E("SELECT 1 FROM x")])
case("sql_doubled_double_quote_identifier", "must", "splitter", "sql",
     ls('SELECT "a"";b" FROM t;', "SELECT 1 FROM x;"),
     [E('SELECT "a"";b" FROM t'), E("SELECT 1 FROM x")])
case("sql_line_comment_inside_stmt", "must", "splitter", "sql",
     ls("SELECT a -- x; y", "FROM t;", "SELECT b FROM u;"),
     [E("SELECT a -- x; y\nFROM t", abs=((0, 0), (1, 6))), E("SELECT b FROM u", abs=((2, 0), (2, 15)))])
case("sql_block_comment_inside_stmt", "must", "splitter", "sql",
     ls("SELECT a /* x; y */ FROM t;", "SELECT b FROM u;"),
     [E("SELECT a /* x; y */ FROM t"), E("SELECT b FROM u")])
case("sql_nested_block_comment", "must", "splitter", "sql",
     ls("SELECT a FROM t /* outer /* inner; */ still; comment */ WHERE x = 1;", "SELECT b FROM u;"),
     [E("SELECT a FROM t /* outer /* inner; */ still; comment */ WHERE x = 1"), E("SELECT b FROM u")])
case("sql_leading_and_trailing_comments_excluded", "must", "splitter", "sql",
     ls("-- a; b", "/* c; d */", "SELECT a FROM t; -- trailing; x", "DELETE FROM t WHERE a = 1; -- end"),
     [E("SELECT a FROM t", abs=((2, 0), (2, 15))), E("DELETE FROM t WHERE a = 1", abs=((3, 0), (3, 25)))])
case("sql_leading_block_comment_same_line", "must", "splitter", "sql",
     ls("/* c; d */ SELECT a FROM t;"),
     [E("SELECT a FROM t", abs=((0, 11), (0, 26)))])
case("sql_trailing_comment_before_semicolon", "must", "splitter", "sql",
     ls("SELECT a FROM t /* end */;"),
     [E("SELECT a FROM t", abs=((0, 0), (0, 15)))])
case("sql_comment_only_pieces", "must", "splitter", "sql",
     ls("-- just; a comment;", "/* and; another */;", "SELECT a FROM t;"),
     [E("SELECT a FROM t", abs=((2, 0), (2, 15)))])
case("sql_dollar_dollar_body", "must", "splitter", "sql",
     ls("DELETE FROM t WHERE note = $$a;b; $$;", "SELECT 2 FROM u;"),
     [E("DELETE FROM t WHERE note = $$a;b; $$"), E("SELECT 2 FROM u")])
case("sql_dollar_tag_body", "must", "splitter", "sql",
     ls("UPDATE t SET note = $fn$x; 'y; \"z; $$ $fn$ WHERE id = 1;", "SELECT 2 FROM u;"),
     [E("UPDATE t SET note = $fn$x; 'y; \"z; $$ $fn$ WHERE id = 1"), E("SELECT 2 FROM u")])
case("sql_dollar_body_multiline", "must", "splitter", "sql",
     ls("UPDATE t SET body = $b$", "  line one;", "  line two;", "$b$ WHERE id = 1;", "SELECT 2 FROM u;"),
     [E("UPDATE t SET body = $b$\n  line one;\n  line two;\n$b$ WHERE id = 1", abs=((0, 0), (3, 16))),
      E("SELECT 2 FROM u", abs=((4, 0), (4, 15)))])
case("sql_trailing_semicolon", "must", "splitter", "sql",
     ls("SELECT a FROM t;"), [E("SELECT a FROM t", abs=((0, 0), (0, 15)))])
case("sql_no_trailing_semicolon", "must", "splitter", "sql",
     "SELECT a FROM t", [E("SELECT a FROM t", abs=((0, 0), (0, 15)))])
case("sql_empty_statements", "must", "splitter", "sql",
     ls(";;SELECT a FROM t;;", ";"), [E("SELECT a FROM t", abs=((0, 2), (0, 17)))])
case("sql_whitespace_only_pieces", "must", "splitter", "sql",
     ls("  ;", "\t;SELECT a FROM t;   ;", "   "), [E("SELECT a FROM t", abs=((1, 2), (1, 17)))])
case("sql_only_semicolons", "must", "splitter", "sql", ls(";;;", " ; ;"), [])
case("sql_comment_markers_inside_quotes", "must", "splitter", "sql",
     ls("SELECT '--;' FROM t;", "SELECT '/*' FROM u;", "SELECT '*/' FROM v;"),
     [E("SELECT '--;' FROM t"), E("SELECT '/*' FROM u"), E("SELECT '*/' FROM v")])
case("sql_dashes_inside_double_quotes", "must", "splitter", "sql",
     ls('SELECT "a--b;c" FROM t;', "SELECT 1 FROM u;"),
     [E('SELECT "a--b;c" FROM t'), E("SELECT 1 FROM u")])
case("sql_quote_inside_line_comment", "must", "splitter", "sql",
     ls("SELECT a FROM t -- it's a trap", "WHERE b = 1;", "SELECT c FROM u;"),
     [E("SELECT a FROM t -- it's a trap\nWHERE b = 1"), E("SELECT c FROM u")])
case("py_three_statements_one_line", "must", "splitter", "python",
     ls('cur.executescript("SELECT a FROM t; DELETE FROM t WHERE a = 1; UPDATE t SET a = 2 WHERE b = 3")'),
     [E("SELECT a FROM t", abs=((0, 19), (0, 34))),
      E("DELETE FROM t WHERE a = 1", abs=((0, 36), (0, 61))),
      E("UPDATE t SET a = 2 WHERE b = 3", abs=((0, 63), (0, 93)))])
case("py_semicolon_in_sql_quotes_embedded", "must", "splitter", "python",
     ls("""cur.execute("SELECT * FROM t WHERE a = 'x;y'")"""),
     [E("SELECT * FROM t WHERE a = 'x;y'")])
case("py_padding_around_semicolons", "must", "splitter", "python",
     ls('cur.executescript("  SELECT a FROM t  ;  DELETE FROM t WHERE b = 1  ;  ")'),
     [E("SELECT a FROM t", abs=((0, 21), (0, 36))), E("DELETE FROM t WHERE b = 1", abs=((0, 41), (0, 66)))])
case("py_triple_with_comments_between", "must", "splitter", "python",
     ls('q = """', "-- get", "SELECT a FROM t;", "-- del", "DELETE FROM t WHERE a = 1;", '"""'),
     [E("SELECT a FROM t", abs=((2, 0), (2, 15))), E("DELETE FROM t WHERE a = 1", abs=((4, 0), (4, 25)))])
case("ts_template_two_statements", "must", "splitter", "typescript",
     ls("const q = `", "  SELECT a FROM t;", "  DELETE FROM t WHERE a = 1;", "`;"),
     [E("SELECT a FROM t", abs=((1, 2), (1, 17))), E("DELETE FROM t WHERE a = 1", abs=((2, 2), (2, 27)))])

# ===========================================================================================
# MUST: strings that are not SQL
# ===========================================================================================
for _id, _lang, _text in [
    ("py_select_an_option", "python", ls('label = "Select an option"')),
    ("py_select_all", "python", ls("button = 'select all'")),
    ("py_update_profile", "python", ls('title = "Update your profile"')),
    ("py_delete_word", "python", ls('btn = "Delete"')),
    ("py_from_word", "python", ls('word = "from"')),
    ("py_insert_coin", "python", ls('msg = "Insert coin to continue"')),
    ("py_empty_string", "python", ls('x = ""', "y = ''", 'z = """"""')),
    ("py_whitespace_string", "python", ls('x = "   "', 'y = """', '"""')),
    ("py_log_rows_from", "python", ls('logger.info("Fetched 3 rows from users")')),
    ("py_log_connection", "python", ls("logger.info('Connection to database established')")),
    ("py_url", "python", ls('url = "https://example.com/select?from=a&update=b"')),
    ("py_url_fstring", "python", ls('url = f"https://example.com/{path}/delete?from=1"')),
    ("py_docstring_prose", "python", ls("def f():", '    """Run a SELECT against the table and return the rows. Not itself a query."""', "    return 1")),
    ("py_comment_has_sql", "python", ls("# SELECT * FROM users WHERE id = 1", "x = 1  # DELETE FROM t WHERE a = 1")),
    ("py_prose_sentence", "python", ls('help = "Use the update command to refresh your data"')),
    ("py_bytes_plain", "python", ls('cur.execute(b"SELECT a FROM t")')),
    ("py_bytes_rb", "python", ls('cur.execute(rb"SELECT a FROM t WHERE p LIKE \'\\d\'")')),
    ("py_bytes_Rb_upper", "python", ls('cur.execute(Rb"SELECT a FROM t")')),
    ("py_bytes_triple", "python", ls('q = b"""SELECT a FROM t"""')),
    ("ts_select_an_option", "typescript", ls('const label = "Select an option";')),
    ("ts_update_profile_template", "typescript", ls("const title = `Update your profile`;")),
    ("ts_delete_word", "typescript", ls("const b = 'Delete';")),
    ("ts_from_word", "typescript", ls("const w = 'from';")),
    ("ts_empty_strings", "typescript", ls('const a = "", b = \'\', c = ``;')),
    ("ts_url", "typescript", ls('const u = "https://example.com/select?from=a&update=b";')),
    ("ts_line_comment_sql", "typescript", ls("// SELECT * FROM users WHERE id = 1", "const x = 1; // DELETE FROM t WHERE a = 1")),
    ("ts_block_comment_sql", "typescript", ls("/* SELECT * FROM users WHERE id = 1 */", "/**", " * Runs UPDATE t SET a = 1 WHERE b = 2", " */")),
    ("sql_prose_file", "sql", ls("hello world", "this is not sql")),
    ("sql_comment_only_file", "sql", ls("-- SELECT * FROM users", "/* DELETE FROM t WHERE a = 1 */")),
    ("sql_empty_file", "sql", ""),
    ("sql_whitespace_file", "sql", "  \n\t\n   "),
]:
    case(_id, "must", "non_sql", _lang, _text, [])

# ===========================================================================================
# MUST: positions
# ===========================================================================================
case("py_multiline_triple", "must", "positions", "python",
     ls('q = """', "    SELECT id,", "           name", "    FROM users", "    WHERE id = 1", '"""'),
     [E("SELECT id,\n           name\n    FROM users\n    WHERE id = 1", abs=((1, 4), (4, 16)))])
case("py_indented_in_def", "must", "positions", "python",
     ls("class A:", "    def run(self, cur):", '        cur.execute("SELECT a FROM t")', "        return 1"),
     [E("SELECT a FROM t", abs=((2, 21), (2, 36)))])
case("py_triple_comment_and_blank_lines_first", "must", "positions", "python",
     ls('q = """', "", "   -- find users", "   SELECT id", "   FROM users", '"""'),
     [E("SELECT id\n   FROM users", abs=((3, 3), (4, 13)))])
case("py_triple_leading_trailing_whitespace", "must", "positions", "python",
     ls('q = """', "", "     SELECT a FROM t   ", "", '"""'),
     [E("SELECT a FROM t", abs=((2, 5), (2, 20)))])
case("py_single_quote_padding", "must", "positions", "python",
     ls('q = "   SELECT a FROM t   "'),
     [E("SELECT a FROM t", abs=((0, 8), (0, 23)))])
case("py_crlf", "must", "positions", "python",
     ls('q = """', "  SELECT a", "  FROM t", '"""', 'r = "DELETE FROM t WHERE a = 1"', eol="\r\n"),
     [E("SELECT a\r\n  FROM t", abs=((1, 2), (2, 8))), E("DELETE FROM t WHERE a = 1", abs=((4, 5), (4, 30)))])
case("py_lone_cr_line_breaks", "must", "positions", "python",
     'q = """\r  SELECT a\r  FROM t\r"""\rr = "DELETE FROM t WHERE a = 1"\r',
     [E("SELECT a\r  FROM t", abs=((1, 2), (2, 8))), E("DELETE FROM t WHERE a = 1", abs=((4, 5), (4, 30)))])
case("py_emoji_before_on_same_line", "must", "positions", "python",
     ls('s = "' + EMOJI * 2 + '"; q = "SELECT a FROM t"'),
     [E("SELECT a FROM t", abs=((0, 17), (0, 32)))])
case("py_emoji_inside_query", "must", "positions", "python",
     ls('q = "SELECT \'' + EMOJI + '\' AS e FROM t; DELETE FROM u"'),
     [E("SELECT '" + EMOJI + "' AS e FROM t", abs=((0, 5), (0, 28))),
      E("DELETE FROM u", abs=((0, 30), (0, 43)))])
case("py_emoji_in_previous_line_only", "must", "positions", "python",
     ls('s = "' + EMOJI + EMOJI + '"', 'q = "SELECT a FROM t"'),
     [E("SELECT a FROM t", abs=((1, 5), (1, 20)))])
case("py_non_ascii_inside_query", "must", "positions", "python",
     ls('q = "SELECT ' + CJK + ", caf\u00e9 FROM \u00fcser WHERE \u00fc = 1\""),
     [E("SELECT " + CJK + ", caf\u00e9 FROM \u00fcser WHERE \u00fc = 1", abs=((0, 5), (0, 42)))])
case("py_non_ascii_before_query", "must", "positions", "python",
     ls('x = "' + CJK + '\u00e9\u00fc"; q = "SELECT a FROM t"'),
     [E("SELECT a FROM t", abs=((0, 17), (0, 32)))])
case("py_mixed_bmp_and_astral_then_second_stmt", "must", "positions", "python",
     ls('q = "SELECT \u00e9 FROM t WHERE e = \'' + EMOJI + '\'; SELECT ' + CJK + ' FROM u"'),
     [E("SELECT \u00e9 FROM t WHERE e = '" + EMOJI + "'"),
      E("SELECT " + CJK + " FROM u")])
case("py_tabs", "must", "positions", "python",
     ls('\tq = "\tSELECT a FROM t"'),
     [E("SELECT a FROM t", abs=((0, 7), (0, 22)))])
case("py_two_literals_same_line", "must", "positions", "python",
     ls('a, b = "SELECT a FROM t", "DELETE FROM t WHERE x = 1"'),
     [E("SELECT a FROM t", abs=((0, 8), (0, 23))), E("DELETE FROM t WHERE x = 1", abs=((0, 27), (0, 52)))])
case("py_fstring_triple_multiline", "must", "positions", "python",
     ls('q = f"""', "SELECT {cols}", "FROM {table}", "WHERE id = {i}", '"""'),
     [E("SELECT {cols}\nFROM {table}\nWHERE id = {i}", sql="SELECT " + W + " FROM " + W + " WHERE id = " + W,
        abs=((1, 0), (3, 14)))])
case("ts_template_multiline", "must", "positions", "typescript",
     ls("const q = `", "    SELECT id", "    FROM users", "    WHERE id = ${id}", "`;"),
     [E("SELECT id\n    FROM users\n    WHERE id = ${id}", sql="SELECT id FROM users WHERE id = " + W,
        abs=((1, 4), (3, 20)))])
case("ts_emoji_before", "must", "positions", "typescript",
     ls('const s = "' + EMOJI + '", q = `SELECT a FROM t`;'),
     [E("SELECT a FROM t", abs=((0, 21), (0, 36)))])
case("ts_crlf", "must", "positions", "typescript",
     ls("const q = `", "  SELECT a", "  FROM t;", "`;", 'const r = "DELETE FROM t WHERE a = 1";', eol="\r\n"),
     [E("SELECT a\r\n  FROM t", abs=((1, 2), (2, 8))), E("DELETE FROM t WHERE a = 1", abs=((4, 11), (4, 36)))])
case("ts_indented_and_tabbed", "must", "positions", "typescript",
     ls("function f() {", "\tif (x) {", "\t\treturn db.all('\tSELECT a FROM t');", "\t}", "}"),
     [E("SELECT a FROM t", abs=((2, 18), (2, 33)))])
case("sql_crlf", "must", "positions", "sql",
     ls("SELECT a", "FROM t;", "DELETE FROM t WHERE a = 1;", eol="\r\n"),
     [E("SELECT a\r\nFROM t", abs=((0, 0), (1, 6))), E("DELETE FROM t WHERE a = 1", abs=((2, 0), (2, 25)))])
case("sql_leading_blank_lines_indent", "must", "positions", "sql",
     ls("", "", "    SELECT a FROM t;", "", "\tDELETE FROM t WHERE a = 1;"),
     [E("SELECT a FROM t", abs=((2, 4), (2, 19))), E("DELETE FROM t WHERE a = 1", abs=((4, 1), (4, 26)))])
case("sql_comment_first_line_no_trailing_newline", "must", "positions", "sql",
     "-- hello\nSELECT a FROM t",
     [E("SELECT a FROM t", abs=((1, 0), (1, 15)))])
case("sql_emoji_in_literal", "must", "positions", "sql",
     ls("SELECT '" + EMOJI + "' AS e FROM t; DELETE FROM t WHERE a = 1;"),
     [E("SELECT '" + EMOJI + "' AS e FROM t", abs=((0, 0), (0, 23))),
      E("DELETE FROM t WHERE a = 1", abs=((0, 25), (0, 50)))])
case("sql_non_ascii_second_line", "must", "positions", "sql",
     ls("SELECT 1 FROM a;", "SELECT '" + CJK + "\u00e9' FROM \u00fc; SELECT 2 FROM b;"),
     [E("SELECT 1 FROM a"), E("SELECT '" + CJK + "\u00e9' FROM \u00fc"), E("SELECT 2 FROM b")])

# ===========================================================================================
# MUST: interpolation, prefixes
# ===========================================================================================
case("py_fstring_simple", "must", "interpolation", "python",
     ls('cur.execute(f"SELECT * FROM users WHERE id = {user_id}")'),
     [E("SELECT * FROM users WHERE id = {user_id}", sql="SELECT * FROM users WHERE id = " + W,
        abs=((0, 14), (0, 54)))])
case("py_fstring_table_name", "must", "interpolation", "python",
     ls('cur.execute(f"SELECT * FROM {table} WHERE x = 1")'),
     [E("SELECT * FROM {table} WHERE x = 1", sql="SELECT * FROM " + W + " WHERE x = 1")])
case("py_fstring_spec_and_nested_quotes", "must", "interpolation", "python",
     ls("""q = f"SELECT * FROM t WHERE a = {d['k']} AND b = {x:>5} AND c = {y!r}\""""),
     [E("SELECT * FROM t WHERE a = {d['k']} AND b = {x:>5} AND c = {y!r}",
        sql="SELECT * FROM t WHERE a = " + W + " AND b = " + W + " AND c = " + W)])
case("py_fstring_two_in_row", "must", "interpolation", "python",
     ls('q = f"SELECT {a}, {b} FROM t WHERE {c} = {d}"'),
     [E("SELECT {a}, {b} FROM t WHERE {c} = {d}", sql="SELECT " + W + ", " + W + " FROM t WHERE " + W + " = " + W)])
case("py_fstring_interp_first_in_values", "must", "interpolation", "python",
     ls('q = f"INSERT INTO {t} (a, b) VALUES ({x}, {y})"'),
     [E("INSERT INTO {t} (a, b) VALUES ({x}, {y})", sql="INSERT INTO " + W + " (a, b) VALUES (" + W + ", " + W + ")")])
case("py_fstring_prefix_F_upper", "must", "interpolation", "python",
     ls('q = F"SELECT a FROM t WHERE id = {i}"'),
     [E("SELECT a FROM t WHERE id = {i}", sql="SELECT a FROM t WHERE id = " + W)])
case("py_fstring_rf", "must", "interpolation", "python",
     ls(r"""q = rf"SELECT * FROM {t} WHERE p LIKE '\d%'" """.rstrip()),
     [E(r"SELECT * FROM {t} WHERE p LIKE '\d%'", sql=r"SELECT * FROM " + W + r" WHERE p LIKE '\d%'")])
case("py_fstring_fr_upper", "must", "interpolation", "python",
     ls('q = FR"SELECT * FROM {t} WHERE a = 1"'),
     [E("SELECT * FROM {t} WHERE a = 1", sql="SELECT * FROM " + W + " WHERE a = 1")])
case("py_fstring_triple_two_stmts", "must", "interpolation", "python",
     ls('q = f"""', "DELETE FROM {t} WHERE a = {x};", "UPDATE {t} SET b = 1 WHERE a = {x};", '"""'),
     [E("DELETE FROM {t} WHERE a = {x}", sql="DELETE FROM " + W + " WHERE a = " + W),
      E("UPDATE {t} SET b = 1 WHERE a = {x}", sql="UPDATE " + W + " SET b = 1 WHERE a = " + W)])
case("py_plain_string_with_braces_is_literal", "must", "interpolation", "python",
     ls('q = "SELECT {x} FROM t"'),
     [E("SELECT {x} FROM t", sql="SELECT " + W + " FROM t")])
case("ts_template_two_interps", "must", "interpolation", "typescript",
     ls("const q = `SELECT * FROM users WHERE id = ${id} AND name = ${name}`;"),
     [E("SELECT * FROM users WHERE id = ${id} AND name = ${name}",
        sql="SELECT * FROM users WHERE id = " + W + " AND name = " + W, abs=((0, 11), (0, 66)))])
case("ts_template_interp_member_and_call", "must", "interpolation", "typescript",
     ls("const q = `SELECT ${cols.join(', ')} FROM ${schema.table} WHERE a = ${fn(1, 2)}`;"),
     [E("SELECT ${cols.join(', ')} FROM ${schema.table} WHERE a = ${fn(1, 2)}",
        sql="SELECT " + W + " FROM " + W + " WHERE a = " + W)])
case("ts_template_interp_with_ternary_string", "must", "interpolation", "typescript",
     ls("const q = `SELECT * FROM t WHERE ${c ? \"a = 1\" : \"b = 2\"} ORDER BY x`;"),
     [E("SELECT * FROM t WHERE ${c ? \"a = 1\" : \"b = 2\"} ORDER BY x",
        sql="SELECT * FROM t WHERE " + W + " ORDER BY x")])
case("ts_template_interp_with_braces", "must", "interpolation", "typescript",
     ls("const q = `SELECT * FROM t WHERE a = ${ {k: 1}.k } AND b = ${f({a: {b: 2}})}`;"),
     [E("SELECT * FROM t WHERE a = ${ {k: 1}.k } AND b = ${f({a: {b: 2}})}",
        sql="SELECT * FROM t WHERE a = " + W + " AND b = " + W)])
case("py_raw_string", "must", "prefixes", "python",
     ls(r"""q = r"SELECT * FROM t WHERE name LIKE '%\_%' ESCAPE '\'" """.rstrip()),
     [E(r"SELECT * FROM t WHERE name LIKE '%\_%' ESCAPE '\'")])
case("py_raw_upper_and_u_prefix", "must", "prefixes", "python",
     ls('a = R"SELECT a FROM t"', 'b = u"DELETE FROM t WHERE a = 1"'),
     [E("SELECT a FROM t", abs=((0, 6), (0, 21))), E("DELETE FROM t WHERE a = 1", abs=((1, 6), (1, 31)))])
case("py_bytes_next_to_real_string", "must", "prefixes", "python",
     ls('a = b"SELECT x FROM y"; b = "SELECT 1 FROM z"'),
     [E("SELECT 1 FROM z", abs=((0, 29), (0, 44)))])

# ===========================================================================================
# MUST: broken code
# ===========================================================================================
case("py_unterminated_string_after_valid", "must", "broken", "python",
     ls('cur.execute("SELECT a FROM t")', 'x = "oops', "y = 1"),
     [E("SELECT a FROM t")])
case("py_unterminated_string_between", "must", "broken", "python",
     ls('cur.execute("SELECT a FROM t")', 'x = "oops', 'cur.execute("DELETE FROM t WHERE a = 1")'),
     [E("SELECT a FROM t", abs=((0, 13), (0, 28))), E("DELETE FROM t WHERE a = 1", abs=((2, 13), (2, 38)))])
case("py_missing_closing_paren", "must", "broken", "python",
     ls('cur.execute("SELECT a FROM t"', "x = 1", 'cur.execute("DELETE FROM t WHERE a = 1")', "y = ("),
     [E("SELECT a FROM t"), E("DELETE FROM t WHERE a = 1")])
case("py_half_typed_def_and_keywords", "must", "broken", "python",
     ls("def foo(:", '    q = "SELECT a FROM t"', "    return", "", "def", "class", 'cur.execute("DELETE FROM t WHERE a = 1")'),
     [E("SELECT a FROM t", abs=((1, 9), (1, 24))), E("DELETE FROM t WHERE a = 1", abs=((6, 13), (6, 38)))])
case("py_invalid_indentation", "must", "broken", "python",
     ls("def f():", "    a = 1", '  q = "SELECT a FROM t"', "        z = 2", 'w = "DELETE FROM t WHERE a = 1"'),
     [E("SELECT a FROM t", abs=((2, 7), (2, 22))), E("DELETE FROM t WHERE a = 1", abs=((4, 5), (4, 30)))])
case("py_unclosed_triple_quote_at_end", "must", "broken", "python",
     ls('cur.execute("SELECT a FROM t")', 'x = """oops'),
     [E("SELECT a FROM t")], extras_ok=True)
case("py_half_typed_call", "must", "broken", "python",
     ls('cur.execute("SELECT a FROM t").fetch', "cur.execute(", "foo.", 'cur.execute("DELETE FROM t WHERE a = 1")'),
     [E("SELECT a FROM t"), E("DELETE FROM t WHERE a = 1")])
case("ts_unterminated_template_at_end", "must", "broken", "typescript",
     ls("const a = `SELECT a FROM t`;", "const b = `oops ${", 'const c = "DELETE FROM t WHERE a = 1";'),
     [E("SELECT a FROM t", abs=((0, 11), (0, 26)))], extras_ok=True)
case("ts_broken_syntax_between", "must", "broken", "typescript",
     ls("const q = `SELECT a FROM t`;", "function (( { => ;;", 'const r = "DELETE FROM t WHERE a = 1";', "if (",
        "const s = 'SELECT b FROM u';"),
     [E("SELECT a FROM t"), E("DELETE FROM t WHERE a = 1"), E("SELECT b FROM u")])
case("ts_unterminated_double_quote_line", "must", "broken", "typescript",
     ls('const a = "SELECT a FROM t";', 'const b = "oops', "const c = 'DELETE FROM t WHERE a = 1';"),
     [E("SELECT a FROM t"), E("DELETE FROM t WHERE a = 1")])
case("sql_unclosed_comment_after_valid", "must", "broken", "sql",
     ls("SELECT a FROM t;", "/* never closed", "SELECT b FROM u;"),
     [E("SELECT a FROM t", abs=((0, 0), (0, 15)))], extras_ok=True)

_GARBAGE = ("}{)(][ \"'''\"\"\" \x00 ` ${ `` f\" {{{ \\ /* -- $$ '' \\\n"
            "\r\n\r \u0000 ${`${`${ ;;; $tag$ \"\"\"\"\"\" `\n" * 20)
for _lang in ("python", "typescript", "sql"):
    case("garbage_" + _lang, "must", "broken", _lang, _GARBAGE, [], garbage=True)

# ===========================================================================================
# MUST: robustness
# ===========================================================================================
for _lang in ("python", "typescript", "sql"):
    case("empty_" + _lang, "must", "robustness", _lang, "", [])
    case("newlines_only_" + _lang, "must", "robustness", _lang, "\n\n\r\n\n", [])
case("only_comments_python", "must", "robustness", "python", ls("# hi", "# SELECT * FROM t", "#"), [])
case("only_comments_typescript", "must", "robustness", "typescript", ls("// x", "/* y */", "/* SELECT * FROM t */"), [])
case("only_comments_sql", "must", "robustness", "sql", ls("-- only", "/* c */", "-- SELECT * FROM t"), [])

# very long single line: 20000 numbers in an IN list
_nums = ", ".join(str(i) for i in range(20000))
_long_src = "SELECT a FROM t WHERE b IN (" + _nums + ")"
case("very_long_line_python", "must", "robustness", "python", ls('q = "' + _long_src + '"'),
     [E(_long_src)], max_seconds=1.0)
case("very_long_line_junk_no_quotes", "must", "robustness", "python", "x = 1 + " * 100000 + "\n", [], max_seconds=1.0)
case("very_long_line_many_strings", "must", "robustness", "typescript",
     ls(", ".join('"s%d"' % i for i in range(20000))), [], max_seconds=1.0)

# deeply nested template literals
_inner = "x"
for _ in range(25):
    _inner = "`${" + _inner + "}`"
_deep_src = "SELECT * FROM t WHERE a = ${" + _inner + "} AND b = 1"
case("deeply_nested_template_literals", "must", "robustness", "typescript",
     ls("const q = `" + _deep_src + "`;"),
     [E(_deep_src, sql="SELECT * FROM t WHERE a = " + W + " AND b = 1", abs=((0, 11), (0, 11 + len(_deep_src))))],
     max_seconds=1.0)
_inner = "x"
for _ in range(25):
    _inner = "`a ${" + _inner + "} b`"
case("deeply_nested_template_garbage_no_crash", "must", "robustness", "typescript",
     ls("const q = " + _inner + ";"), [], garbage=True)


def _perf_python():
    out, exp = [], []
    for i in range(500):
        out += ["def f%d(cur):" % i, "    a = %d" % i, "    b = a + 1", "    c = [a, b]", '    d = {"k": c}',
                '    cur.execute("SELECT c%d FROM t%d WHERE id = %d")' % (i, i, i),
                "    e = 1", "    f = 2", "    g = 3", "    return g"]
        src = "SELECT c%d FROM t%d WHERE id = %d" % (i, i, i)
        exp.append(E(src, abs=((10 * i + 5, 17), (10 * i + 5, 17 + len(src)))))
    return ls(*out), exp


def _perf_typescript():
    out, exp = [], []
    for i in range(500):
        out += ["function f%d(db) {" % i, "  const a = %d;" % i, "  const b = a + 1;", "  const c = [a, b];",
                "  const d = { k: c };", "  const q = `SELECT c%d FROM t%d WHERE id = ${a}`;" % (i, i),
                "  return q;", "  const e = 1;", "  const g = 2;", "}"]
        src = "SELECT c%d FROM t%d WHERE id = ${a}" % (i, i)
        exp.append(E(src, sql="SELECT c%d FROM t%d WHERE id = %s" % (i, i, W),
                     abs=((10 * i + 5, 13), (10 * i + 5, 13 + len(src)))))
    return ls(*out), exp


def _perf_sql():
    out, exp = [], []
    for i in range(500):
        out += ["-- query %d" % i, "SELECT c%d," % i, "       d%d," % i, "       e%d" % i, "FROM t%d" % i,
                "WHERE id = %d" % i, "  AND x = 1", "  AND y = 2", "ORDER BY c%d;" % i, ""]
        src = ("SELECT c%d,\n       d%d,\n       e%d\nFROM t%d\nWHERE id = %d\n  AND x = 1\n  AND y = 2\nORDER BY c%d"
               % (i, i, i, i, i, i))
        exp.append(E(src, abs=((10 * i + 1, 0), (10 * i + 8, len("ORDER BY c%d" % i)))))
    return ls(*out), exp


for _lang, _fn in (("python", _perf_python), ("typescript", _perf_typescript), ("sql", _perf_sql)):
    _t, _e = _fn()
    assert _t.count("\n") == 5000, (_lang, _t.count("\n"))
    case("perf_5000_lines_500_queries_" + _lang, "must", "robustness", _lang, _t, _e, max_seconds=1.0)

# ===========================================================================================
# MUST: tokenization traps (a lens must not be lost or invented because of lookalike syntax)
# ===========================================================================================
case("py_apostrophe_in_comment", "must", "tokenization", "python",
     ls("# it's a comment", 'q = "SELECT a FROM t"'), [E("SELECT a FROM t", abs=((1, 5), (1, 20)))])
case("py_triple_quote_in_comment", "must", "tokenization", "python",
     ls('# """ not a string', 'q = "SELECT a FROM t"'), [E("SELECT a FROM t")])
case("py_hash_inside_string", "must", "tokenization", "python",
     ls('h = "# not a comment"; q = "SELECT a FROM t"'), [E("SELECT a FROM t")])
case("py_triple_quote_inside_single_quoted", "must", "tokenization", "python",
     ls("""x = '\"\"\"'""", 'q = "SELECT a FROM t"'), [E("SELECT a FROM t", abs=((1, 5), (1, 20)))])
case("py_string_with_other_quote_kind", "must", "tokenization", "python",
     ls("""x = "it's"; y = 'say "hi"'; q = "SELECT a FROM t" """.rstrip()), [E("SELECT a FROM t")])
case("ts_regex_literal_with_quote", "must", "tokenization", "typescript",
     ls('const re = /"/; const q = "SELECT a FROM t";'), [E("SELECT a FROM t", abs=((0, 27), (0, 42)))])
case("ts_line_comment_apostrophe", "must", "tokenization", "typescript",
     ls("// don't", 'const q = "SELECT a FROM t";'), [E("SELECT a FROM t", abs=((1, 11), (1, 26)))])
case("ts_block_comment_apostrophe", "must", "tokenization", "typescript",
     ls("/* it's", "   a trap */", "const q = `SELECT a FROM t`;"), [E("SELECT a FROM t")])
case("ts_slashes_inside_string", "must", "tokenization", "typescript",
     ls('const u = "http://x/y"; const q = "SELECT a FROM t";'), [E("SELECT a FROM t")])
case("ts_double_dash_and_slashes_inside_template", "must", "tokenization", "typescript",
     ls("const q = `SELECT a FROM t -- x // y /* z`;"), [E("SELECT a FROM t", abs=((0, 11), (0, 26)))])  # the -- comment is a trailing comment: excluded
case("ts_backtick_inside_string", "must", "tokenization", "typescript",
     ls("const x = \"`\"; const q = 'SELECT a FROM t';"), [E("SELECT a FROM t")])

# ===========================================================================================
# SHOULD: judgment calls. Each has its reasoning above it.
# ===========================================================================================
# SELECT without FROM is common (health checks, now()); a FROM-requiring heuristic will miss it. Users would want a lens.
case("select_1_no_from", "should", "what_is_sql", "python", ls('cur.execute("SELECT 1")'), [E("SELECT 1", abs=((0, 13), (0, 21)))])
case("select_now_no_from", "should", "what_is_sql", "python", ls("cur.execute('SELECT now()')"), [E("SELECT now()")])
# SQLite administration statements are SQL; real code runs them via execute().
case("pragma", "should", "what_is_sql", "python", ls('conn.execute("PRAGMA foreign_keys = ON")'), [E("PRAGMA foreign_keys = ON")])
# VACUUM ANALYZE (Postgres) is a statement a user may want to see; weak signal, thus should.
case("vacuum", "should", "what_is_sql", "python", ls('cur.execute("VACUUM ANALYZE users")'), [E("VACUUM ANALYZE users")])
# DDL is SQL. "Explain" on DDL is less useful but the lens is still expected for consistency.
case("create_table", "should", "what_is_sql", "python",
     ls('cur.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")'),
     [E("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")])
case("alter_table", "should", "what_is_sql", "python",
     ls('cur.execute("ALTER TABLE users ADD COLUMN age INT")'), [E("ALTER TABLE users ADD COLUMN age INT")])
case("drop_table", "should", "what_is_sql", "python",
     ls('cur.execute("DROP TABLE IF EXISTS users")'), [E("DROP TABLE IF EXISTS users")])
# SQLite trigger: BEGIN ... END; contains ';' but is ONE statement. Splitting it would produce bogus lenses.
case("sqlite_create_trigger_one_statement", "should", "block_statements", "sql",
     ls("CREATE TRIGGER trg AFTER INSERT ON t", "BEGIN", "  UPDATE c SET n = n + 1 WHERE id = NEW.id;",
        "  INSERT INTO log(x) VALUES (1);", "END;", "SELECT 1 FROM t;"),
     [E("CREATE TRIGGER trg AFTER INSERT ON t\nBEGIN\n  UPDATE c SET n = n + 1 WHERE id = NEW.id;\n  INSERT INTO log(x) VALUES (1);\nEND",
        abs=((0, 0), (4, 3))),
      E("SELECT 1 FROM t", abs=((5, 0), (5, 15)))])
# Postgres 14+ BEGIN ATOMIC body is also one statement.
case("pg_begin_atomic_one_statement", "should", "block_statements", "sql",
     ls("CREATE FUNCTION add(a int, b int) RETURNS int", "LANGUAGE SQL", "BEGIN ATOMIC", "  SELECT a + b;", "END;",
        "SELECT 1 FROM t;"),
     [E("CREATE FUNCTION add(a int, b int) RETURNS int\nLANGUAGE SQL\nBEGIN ATOMIC\n  SELECT a + b;\nEND"),
      E("SELECT 1 FROM t")])
# CREATE FUNCTION ... $$ body $$: whole thing is one piece (the must-tier splitter rule), lens expected.
case("pg_create_function_dollar_body", "should", "block_statements", "sql",
     ls("CREATE FUNCTION f() RETURNS int AS $$", "BEGIN; SELECT 1 FROM t; RETURN 1; END;", "$$ LANGUAGE plpgsql;",
        "SELECT 2 FROM u;"),
     [E("CREATE FUNCTION f() RETURNS int AS $$\nBEGIN; SELECT 1 FROM t; RETURN 1; END;\n$$ LANGUAGE plpgsql"),
      E("SELECT 2 FROM u")])
# BEGIN; / COMMIT; are transaction control, not a block: they must not swallow the INSERT after them
# (a naive "BEGIN ... END" rule would). Whether BEGIN/COMMIT themselves get lenses is left open (extras_ok).
case("begin_commit_is_not_a_block", "should", "block_statements", "sql",
     ls("BEGIN;", "INSERT INTO t (a) VALUES (1);", "COMMIT;"),
     [E("INSERT INTO t (a) VALUES (1)", abs=((1, 0), (1, 28)))], extras_ok=True)
# Lowercase SQL is ordinary in ORMs / scripts.
case("lowercase_sql", "should", "what_is_sql", "python",
     ls('cur.execute("select id from users where id = 1")'), [E("select id from users where id = 1")])
case("mixed_case_sql", "should", "what_is_sql", "python",
     ls('cur.execute("Select id From users Where id = 1")'), [E("Select id From users Where id = 1")])
# Parameter placeholders of the drivers must not break detection.
case("placeholder_percent_s", "should", "placeholders", "python",
     ls('cur.execute("SELECT * FROM t WHERE a = %s AND b = %s", (a, b))'), [E("SELECT * FROM t WHERE a = %s AND b = %s")])
case("placeholder_pyformat", "should", "placeholders", "python",
     ls('cur.execute("SELECT * FROM t WHERE a = %(a)s AND b = %(b)s", d)'), [E("SELECT * FROM t WHERE a = %(a)s AND b = %(b)s")])
case("placeholder_qmark", "should", "placeholders", "python",
     ls('conn.execute("INSERT INTO t (a, b) VALUES (?, ?)", (1, 2))'), [E("INSERT INTO t (a, b) VALUES (?, ?)")])
case("placeholder_named_colon", "should", "placeholders", "python",
     ls('conn.execute("UPDATE t SET a = :a WHERE id = :id", p)'), [E("UPDATE t SET a = :a WHERE id = :id")])
# $1 is a Postgres parameter, not dollar quoting: the ';' after $2 must still split.
case("placeholder_dollar_n_splits", "should", "placeholders", "python",
     ls('conn.execute("SELECT * FROM t WHERE a = $1 AND b = $2; SELECT 2 FROM u")'),
     [E("SELECT * FROM t WHERE a = $1 AND b = $2"), E("SELECT 2 FROM u")])
case("placeholder_dollar_n_ts_template", "should", "placeholders", "typescript",
     ls("const q = `SELECT * FROM t WHERE a = $1`;"), [E("SELECT * FROM t WHERE a = $1")])
# Implicit concatenation: ONE query. Range not tested (ambiguous across literals).
case("implicit_concat_python", "should", "concatenation", "python",
     ls("q = (", '    "SELECT a "', '    "FROM t"', ")"), [E("SELECT a FROM t", pos=False)])
case("implicit_concat_python_same_line", "should", "concatenation", "python",
     ls('q = "SELECT a " "FROM t WHERE b = 1"'), [E("SELECT a FROM t WHERE b = 1", pos=False)])
# sql`...` tag is a strong signal even if the body alone looks weak (VALUES list).
case("ts_sql_tag_weak_body", "should", "markers", "typescript",
     ls("const r = sql`VALUES (${a}), (${b})`;"), [E("VALUES (${a}), (${b})", sql="VALUES (" + W + "), (" + W + ")")])
case("ts_sql_tag_normal", "should", "markers", "typescript",
     ls("const r = await sql`SELECT * FROM users WHERE id = ${id}`;"),
     [E("SELECT * FROM users WHERE id = ${id}", sql="SELECT * FROM users WHERE id = " + W)])
# `# language=sql` (PyCharm / IntelliJ convention) marks the next string as SQL. Body alone is weak.
case("py_language_sql_marker", "should", "markers", "python",
     ls("# language=sql", 'q = "VALUES (1), (2), (3)"'), [E("VALUES (1), (2), (3)")])
case("ts_language_sql_marker_inline", "should", "markers", "typescript",
     ls('const q = /* language=sql */ "VALUES (1), (2), (3)";'), [E("VALUES (1), (2), (3)")])
# SQL in non-call positions.
case("py_dict_values", "should", "positions_in_code", "python",
     ls("QUERIES = {", '    "all": "SELECT * FROM users",', '    "one": "SELECT * FROM users WHERE id = 1",', "}"),
     [E("SELECT * FROM users", abs=((1, 12), (1, 31))), E("SELECT * FROM users WHERE id = 1", abs=((2, 12), (2, 44)))])
case("py_default_argument", "should", "positions_in_code", "python",
     ls('def run(cur, q="SELECT * FROM users"):', "    return cur.execute(q)"), [E("SELECT * FROM users")])
case("ts_object_property_and_array", "should", "positions_in_code", "typescript",
     ls("const Q = { all: 'SELECT * FROM users', one: `SELECT * FROM users WHERE id = 1` };",
        "const L = [\"DELETE FROM t WHERE a = 1\"];"),
     [E("SELECT * FROM users"), E("SELECT * FROM users WHERE id = 1"), E("DELETE FROM t WHERE a = 1")])
case("very_short_select_star", "should", "what_is_sql", "python", ls('cur.execute("SELECT * FROM t")'), [E("SELECT * FROM t")])
# ';' inside an interpolation must not split (a splitter that runs on the raw f-string text might).
case("py_fstring_semicolon_inside_interp", "should", "interpolation", "python",
     ls("""q = f"SELECT * FROM t WHERE a = {';'.join(xs)} AND b = 1" """.rstrip()),
     [E("SELECT * FROM t WHERE a = {';'.join(xs)} AND b = 1", sql="SELECT * FROM t WHERE a = " + W + " AND b = 1")])
case("ts_template_semicolon_inside_interp", "should", "interpolation", "typescript",
     ls("const q = `SELECT * FROM t WHERE a = ${f(';')} AND b = 1`;"),
     [E("SELECT * FROM t WHERE a = ${f(';')} AND b = 1", sql="SELECT * FROM t WHERE a = " + W + " AND b = 1")])
# Python 3.12 allows reusing the same quote inside {}.
case("py312_fstring_same_quote_nested", "should", "interpolation", "python",
     ls('q = f"SELECT * FROM t WHERE a = {d["k"]}"'),
     [E('SELECT * FROM t WHERE a = {d["k"]}', sql="SELECT * FROM t WHERE a = " + W)])
# Postgres E'' strings allow \' as an escape; the ';' inside is not a separator.
case("pg_e_string_backslash_quote", "should", "splitter_dialect", "sql",
     ls("SELECT E'it\\'s; ok' FROM t;", "SELECT 2 FROM u;"), [E("SELECT E'it\\'s; ok' FROM t"), E("SELECT 2 FROM u")])
# Backtick identifiers are accepted by SQLite.
case("backtick_identifier", "should", "splitter_dialect", "sql",
     ls("SELECT `a;b` FROM t;", "SELECT 2 FROM u;"), [E("SELECT `a;b` FROM t"), E("SELECT 2 FROM u")])
# Harder prose: shaped like SELECT..FROM / DELETE FROM / INSERT INTO but plainly English.
# A keyword+partner regex fails these; a smarter check (needs a column list / table identifier) passes.
case("prose_select_item_from_list", "should", "hard_prose", "python", ls('hint = "Select an item from the list"'), [])
case("prose_please_select_file_from_disk", "should", "hard_prose", "typescript", ls('const m = "Please select a file from disk";'), [])
case("prose_delete_from_cart", "should", "hard_prose", "python", ls('msg = "Delete from your cart?"'), [])
case("prose_insert_into_slot", "should", "hard_prose", "python", ls('msg = "Insert into slot 3 to continue"'), [])
case("prose_log_selected_rows_from", "should", "hard_prose", "python",
     ls('logger.info(f"Selected {n} rows from {t}")'), [])
case("prose_docstring_select_from", "should", "hard_prose", "python",
     ls("def f():", '    """Returns the rows we SELECT from the users table, ordered by name."""', "    return 1"), [])
case("prose_update_set_reminder", "should", "hard_prose", "typescript",
     ls("const t = `Update the value and set a reminder`;"), [])
# bytes SQL: contract says no lens; also covered in must. A `bytes` .decode() on a non-bytes string is unrelated.
