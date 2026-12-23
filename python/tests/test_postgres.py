"""postgres.py. Most tests need no database: they check what we build and what we refuse.

The last part needs a real one, and is skipped unless you give an address where it may make and drop
a schema called text2sql_test:

    $env:TEXT2SQL_TEST_POSTGRES = "postgresql://postgres:dev@localhost:5433/shop"
"""
import json
import os
import subprocess
import sys
from datetime import timedelta
from decimal import Decimal

import psycopg
import pytest

from text2sql import postgres
from text2sql.config import load_model_config
from text2sql.lsp import handle_ask, handle_database, postgres_settings
from text2sql.postgres import Column, Postgres, clean, read_schema, render_table, run, short_type
from text2sql.run import MAX_ROWS, to_json

NOBODY = "postgresql://me:secret@127.0.0.1:1/shop"   # nothing listens on port 1


@pytest.mark.parametrize("url, expected", [
    ("postgresql://u:p@h:5432/db", "postgresql://u:p@h:5432/db"),
    (" postgresql+psycopg2://u:p@h/db\n", "postgresql://u:p@h/db"),
    ("postgres://u:p@h/db?schema=public", "postgres://u:p@h/db"),
    ("postgres://u:p@h/db?schema=public&sslmode=require", "postgres://u:p@h/db?sslmode=require"),
])
def test_clean(url, expected):
    assert clean(url) == expected


@pytest.mark.parametrize("name, expected", [
    ("character varying(255)", "varchar(255)"), ("timestamp with time zone", "timestamptz"),
    ("timestamp(3) without time zone", "timestamp(3)"), ("timestamp(3) with time zone", "timestamptz(3)"),
    ("double precision", "double precision"), ("character varying[]", "varchar[]"),
])
def test_short_type(name, expected):
    assert short_type(name) == expected


def test_render_table():
    columns = {
        1: {1: Column("id", "bigint", True, False, None)},
        2: {1: Column("id", "bigint", True, False, None), 2: Column("customer_id", "bigint", True, False, None),
            4: Column("status", "order_status", True, False, ["paid", "sent"]), 5: Column("note", "text", False, True, None)},
    }
    keys = [("p", [1], 0, None), ("f", [2], 1, [1]), ("f", [5], 99, [1])]   # 99: a table we can't read
    assert render_table("orders", columns[2], keys, {1: "customers", 2: "orders"}, columns, {5: ["hi"]}) == (
        "CREATE TABLE orders (\n  id bigint PRIMARY KEY,\n"
        "  customer_id bigint NOT NULL REFERENCES customers(id),\n"
        "  status order_status NOT NULL,  -- e.g. 'paid', 'sent'\n"
        "  note text  -- e.g. 'hi'\n);")


@pytest.mark.parametrize("sql", ["DELETE FROM t", "/* hi */ update t set a = 1", "COPY t TO PROGRAM 'x'", "SET a = 1", "COMMIT"])
def test_writes_are_blocked_before_connecting(sql):
    assert run(NOBODY, sql).blocked


def test_nothing_there():
    r = run(NOBODY, "SELECT 1")
    assert r.error and not r.blocked and "secret" not in r.error and "\n" not in r.error


def test_localhost_tries_127_0_0_1_first(monkeypatch):
    seen = {}
    monkeypatch.setattr(psycopg, "connect", lambda **options: seen.update(options) or 1 / 0)
    with pytest.raises(ZeroDivisionError):
        postgres.connect("postgresql://u:p@localhost:5433/shop")
    assert (seen["host"], seen["hostaddr"], seen["port"]) == ("localhost,localhost", "127.0.0.1,::1", "5433")


def test_an_address_that_makes_no_sense():
    assert run("postgresql://u:p@h:notaport/db", "SELECT 1").error


def test_the_server_starts_without_the_database():
    s = postgres_settings(NOBODY, load_model_config("qwen2.5-coder-3b-sql"), "")
    for request in (lambda: handle_database(s), lambda: handle_ask(s, "hi")):
        with pytest.raises(Exception, match="Can't use the Postgres database"):
            request()


def test_trying_an_address():
    out = subprocess.run([sys.executable, "-m", "text2sql.postgres"], capture_output=True, text=True,
                         env={**os.environ, postgres.URL_VARIABLE: NOBODY})
    assert "error" in json.loads(out.stdout)


def test_the_password_stays_out_of_logs():
    assert "secret" not in repr(Postgres("shop", NOBODY))


@pytest.mark.parametrize("value, expected", [
    (Decimal("12.50"), 12.5), (Decimal("3"), 3), (Decimal("NaN"), "NaN"), (Decimal(2**60), str(2**60)),
    (True, "true"), (["a", 1], '["a", 1]'), (timedelta(days=1), "1 day, 0:00:00"),
])
def test_values(value, expected):
    result = to_json(value)
    assert (result, type(result)) == (expected, type(expected))


# --- on a real database ----------------------------------------------------------------------

REAL = os.environ.get("TEXT2SQL_TEST_POSTGRES", "")


@pytest.fixture(scope="module")
def db():
    if not REAL:
        pytest.skip("TEXT2SQL_TEST_POSTGRES isn't set")
    with psycopg.connect(REAL, autocommit=True) as con:
        con.execute("DROP SCHEMA IF EXISTS text2sql_test CASCADE; CREATE SCHEMA text2sql_test")
        con.execute("""CREATE TABLE text2sql_test.people ("Id" int PRIMARY KEY, name text, born date, pay numeric(9, 2));
                       INSERT INTO text2sql_test.people VALUES (1, 'Ada', '2026-01-02', 12.5), (2, NULL, 'infinity', NULL)""")
        yield REAL
        con.execute("DROP SCHEMA text2sql_test CASCADE")


def test_real_schema(db):
    assert ("CREATE TABLE text2sql_test.people (\n  \"Id\" integer PRIMARY KEY,\n  name text,  -- e.g. 'Ada'\n"
            "  born date,\n  pay numeric(9,2)\n);") in read_schema(db)


def test_real_rows(db):
    r = run(db, 'SELECT * FROM text2sql_test.people ORDER BY "Id";')
    assert (r.columns, r.error) == (["Id", "name", "born", "pay"], "")
    assert r.rows == [[1, "Ada", "2026-01-02", 12.5], [2, None, "infinity", None]]


def test_real_address(db):
    out = subprocess.run([sys.executable, "-m", "text2sql.postgres"], capture_output=True, text=True,
                         env={**os.environ, postgres.URL_VARIABLE: db})
    info = psycopg.conninfo.conninfo_to_dict(db)
    assert json.loads(out.stdout) == {"name": info["dbname"], "server": f"{info['user']}@{info['host']}:{info['port']}"}


def test_real_limits(db, monkeypatch):
    r = run(db, "SELECT * FROM generate_series(1, 1000000)")
    assert (len(r.rows), r.more) == (MAX_ROWS, True)
    monkeypatch.setattr(postgres, "MAX_SECONDS", 0.3)
    assert run(db, "SELECT pg_sleep(5)").error == "Stopped after 0.3 seconds."


@pytest.mark.parametrize("sql, blocked", [
    ("WITH d AS (DELETE FROM text2sql_test.people RETURNING name) SELECT * FROM d", True),
    ("WITH a AS (SELECT 1) DELETE FROM text2sql_test.people", True),
    ("SELECT 1; COMMIT; DELETE FROM text2sql_test.people", True),
    ("SELECT nme FROM text2sql_test.people", False),
])
def test_real_errors(db, sql, blocked):
    r = run(db, sql)
    assert r.error and r.blocked == blocked
    assert run(db, "SELECT COUNT(*) FROM text2sql_test.people").rows == [[2]]
