# Manual check file. "lens expected above" = an Explain lens must sit above the line the statement starts on.
import sqlite3

conn = sqlite3.connect(":memory:")
user_id, table = 1, "users"

# --- lens expected: simple ---
conn.execute("SELECT id, name FROM users WHERE id = 1")
# lens expected above

# --- two statements in one string: TWO lenses, both on this line ---
conn.executescript("SELECT a FROM t; DELETE FROM t WHERE a = 1")
# 2 lenses expected above

# --- multi-line: lens on the SELECT line (first line inside the string), not on the q = line ---
q = """
    -- leading comment: not part of the range
    SELECT id,
           name
    FROM users
    WHERE id = 1;

    DELETE FROM users WHERE id = 2;
"""
# 2 lenses expected: SELECT and DELETE lines

# --- f-string ---
conn.execute(f"SELECT * FROM {table} WHERE id = {user_id}")
# lens expected above

# --- semicolon traps: ONE lens each ---
conn.execute("SELECT * FROM t WHERE a = 'x;y'")
conn.execute("SELECT 'it''s; ok' FROM t")
# 2 lenses expected above (one per line)

# --- emoji before the query: lens range must still start at S of SELECT ---
s = "\U0001F600\U0001F600"; q2 = "SELECT a FROM t"
# lens expected above (on the previous line)

# --- bytes: no lens ---
b = b"SELECT a FROM t"
# no lens here

# --- non-SQL strings: no lens ---
label = "Select an option"
btn = "Delete"
url = "https://example.com/select?from=a&update=b"
# SELECT * FROM users  <- a comment, no lens
def f():
    """Run a SELECT against the table and return the rows."""
    return 1
# no lens in this whole block

# --- judgment calls (should tier): ideally a lens ---
conn.execute("SELECT 1")
conn.execute("PRAGMA foreign_keys = ON")
conn.execute("select * from users where id = ?", (1,))
conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
# lens ideally above each of the four lines above

# --- judgment calls: ideally NO lens (English prose) ---
hint = "Select an item from the list"
msg = "Delete from your cart?"
# ideally no lens here

# --- broken code below: lenses ABOVE must survive ---
x = "unterminated
conn.execute("DELETE FROM t WHERE a = 1")
# lens expected above (despite the broken line before it)
def half(:
