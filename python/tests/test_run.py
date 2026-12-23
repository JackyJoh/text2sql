"""run(), on small SQLite files made here."""
import sqlite3
from contextlib import closing

import pytest

from text2sql import run as run_module
from text2sql.run import MAX_ROWS, run


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "my shop #1.db"   # characters that mean something in a URI
    with closing(sqlite3.connect(path)) as con:
        con.executescript("""
            CREATE TABLE customers (id integer, name text);
            INSERT INTO customers VALUES (1, 'Ada'), (2, NULL);
            CREATE VIRTUAL TABLE notes USING fts5(body);
            INSERT INTO notes VALUES ('red shoes');
        """)
    return path


def test_rows(db):
    r = run(db, "SELECT id, name AS who FROM customers ORDER BY id;")
    assert (r.columns, r.rows, r.more, r.error) == (["id", "who"], [[1, "Ada"], [2, None]], False, "")
    assert r.seconds > 0


def test_no_rows_still_has_columns(db):
    r = run(db, "SELECT name FROM customers WHERE id = 9")
    assert (r.columns, r.rows, r.error) == (["name"], [], "")


@pytest.mark.parametrize("n, more", [(MAX_ROWS, False), (MAX_ROWS + 1, True)])
def test_row_limit(db, n, more):
    r = run(db, f"WITH RECURSIVE t(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM t WHERE x < {n}) SELECT x FROM t")
    assert (len(r.rows), r.more) == (MAX_ROWS, more)


@pytest.mark.parametrize("sql", [
    "DELETE FROM customers",
    "DELETE FROM customers WHERE id = 99",
    "WITH a AS (SELECT 1) UPDATE customers SET name = 'x'",
    "INSERT INTO customers VALUES (3, 'x') RETURNING id",
    "DROP TABLE customers",
    "CREATE TEMP TABLE t (id integer)",
    "ATTACH 'other.db' AS other",
    "VACUUM INTO 'copy.db'",
    "PRAGMA user_version = 5",
])
def test_only_reading_is_allowed(db, tmp_path, monkeypatch, sql):
    monkeypatch.chdir(tmp_path)
    before = db.read_bytes()
    r = run(db, sql)
    assert r.blocked and "only reads" in r.error and r.rows == []
    assert db.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == [db.name]


def test_slow_query_is_stopped(db, monkeypatch):
    monkeypatch.setattr(run_module, "MAX_SECONDS", 0.2)
    r = run(db, "WITH RECURSIVE t(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM t) SELECT MAX(x) FROM t")
    assert r.error == "Stopped after 0.2 seconds." and not r.blocked
    assert r.seconds < 2


@pytest.mark.parametrize("sql, error", [
    ("SELECT nme FROM customers", "no such column: nme"),
    ("SELECT 1; SELECT 2", "one statement"),
    ("SELECT name FROM customers WHERE id = ?", "binding"),
])
def test_errors_are_returned(db, sql, error):
    r = run(db, sql)
    assert error in r.error and not r.blocked


def test_missing_and_broken_files(tmp_path):
    assert "no database" in run(tmp_path / "nope.db", "SELECT 1").error
    (tmp_path / "notes.db").write_text("just some text, long enough to be read as a header" * 20)
    assert "not a database" in run(tmp_path / "notes.db", "SELECT * FROM t").error


def test_values_the_editor_cant_take_as_they_are(db):
    r = run(db, "SELECT x'0102', 9007199254740993, 9e999, CAST(x'41ff' AS text), 1.5")
    assert r.rows == [["<2 bytes>", "9007199254740993", "inf", "A\ufffd", 1.5]]


def test_full_text_search(db):
    assert run(db, "SELECT body FROM notes WHERE notes MATCH 'shoes'").rows == [["red shoes"]]
