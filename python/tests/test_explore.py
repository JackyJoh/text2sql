"""Explore's three requests over a real language server, with a fake model and a small database."""
import asyncio
import sqlite3
import sys
from contextlib import closing

import pytest
from lsprotocol import types
from pygls.lsp.client import LanguageClient

from fake_server import FakeServer
from text2sql.config import load_model_config
from text2sql.lsp import ASK, ASK_PROGRESS, DATABASE, RUN, Settings, handle_database, handle_run, is_sqlite, load_schema

DDL = "CREATE TABLE customers (id integer, name text);"


@pytest.fixture
def server():
    s = FakeServer(reply="SELECT name FROM customers;")
    yield s
    s.close()


def test_question_to_rows(server, tmp_path):
    path = tmp_path / "shop.db"
    with closing(sqlite3.connect(path)) as con:
        con.executescript(DDL + "INSERT INTO customers VALUES (1, 'Ada'), (2, NULL);")

    progress = []

    async def session():
        client = LanguageClient("test-client", "0")
        client.feature(ASK_PROGRESS)(lambda params: progress.append((params.id, params.sql)))
        # The default dialect setting is postgres; a SQLite file still has to get SQLite queries.
        await client.start_io(sys.executable, "-m", "text2sql.lsp", "--schema", str(path),
                              "--dialect", "postgres", "--url", server.url)
        send = lambda method, params: asyncio.wait_for(client.protocol.send_request_async(method, params), timeout=30)
        try:
            await client.initialize_async(types.InitializeParams(capabilities=types.ClientCapabilities()))
            client.initialized(types.InitializedParams())
            database = await send(DATABASE, {})
            answer = await send(ASK, {"question": "all customers", "id": 3})
            result = await send(RUN, {"sql": answer.sql})
            blocked = await send(RUN, {"sql": "DELETE FROM customers"})
            await client.shutdown_async(None)
            client.exit(None)
            return database, answer, result, blocked
        finally:
            await client.stop()

    database, answer, result, blocked = asyncio.run(session())
    assert (database.name, database.dialect, database.examples) == ("shop.db", "sqlite", ["how many customers"])
    assert (answer.sql, answer.problem, answer.cutOff, answer.tokens) == ("SELECT name\nFROM customers;", "", False, 7)
    assert progress[-1] == (3, "SELECT name\nFROM customers") and len(progress) > 1
    assert "-- dialect: sqlite" in server.requests[-1][1]["prompt"]
    assert (result.columns, result.rows, result.more, result.error) == (["name"], [["Ada"], [None]], False, "")
    assert blocked.blocked


def test_no_database():
    s = Settings(schema_ddl=DDL, dialect="postgres", config=load_model_config("qwen2.5-coder-3b-sql"), url="")
    assert handle_database(s) == {"name": None, "dialect": "postgres", "examples": []}
    assert "no database" in handle_run(s, "SELECT 1")["error"]


def test_a_sqlite_file_with_any_name(tmp_path):
    for name in ("shop.db3", "shop.DB", "shop.data"):
        with closing(sqlite3.connect(tmp_path / name)) as con:
            con.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY)")
        assert is_sqlite(tmp_path / name) and "customers" in load_schema(tmp_path / name)
    (tmp_path / "notes.txt").write_text("hello")
    assert not is_sqlite(tmp_path / "notes.txt") and not is_sqlite(tmp_path / "missing.data")
