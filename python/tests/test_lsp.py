"""The language server, against a fake llama-server (tests/fake_server.py), so no GPU.

Most tests call handle_explain() directly. The last one starts the real server process and
talks to it the way an editor would."""
import asyncio
import sqlite3
import sys
import requests
from contextlib import closing

import pytest
from lsprotocol import types
from pygls.exceptions import JsonRpcException
from pygls.lsp.client import LanguageClient

from fake_server import FakeServer
from text2sql.config import load_model_config
from text2sql.explain import MAX_ANSWER_TOKENS
from text2sql.lsp import (EXPLAIN, EXPLAIN_PROGRESS, EXPLAIN_RANGE_COMMAND, Settings, code_lenses,
                          file_name, handle_explain, load_schema)
from text2sql.select_tables import read_tables

QWEN = load_model_config("qwen2.5-coder-3b-sql")
SCHEMA = "CREATE TABLE t (\n  x integer\n);"


@pytest.fixture
def server():
    s = FakeServer(reply="Returns x from t.")
    yield s
    s.close()


def settings(url):
    return Settings(schema_ddl=SCHEMA, dialect="sqlite", config=QWEN, url=url)


def test_explain_returns_text_and_stats(server):
    assert handle_explain(settings(server.url), "SELECT x FROM t", "C:\\app\\q.py") == \
        {"text": "Returns x from t.", "tokens": 7, "tokPerSec": 50.0}


def test_only_the_file_name_reaches_the_model(server):
    handle_explain(settings(server.url), "SELECT x FROM t", "C:\\Users\\me\\app\\q.py")
    _, body = server.requests[1]
    assert "<|repo_name|>q.py\n" in body["prompt"]
    assert "Users" not in body["prompt"]


@pytest.mark.parametrize("path", ["C:\\a\\b\\q.py", "/home/a/b/q.py", "q.py"])
def test_file_name(path):
    assert file_name(path) == "q.py"


def test_too_long_is_a_readable_error():
    s = FakeServer(n_tokens=QWEN.context)
    try:
        with pytest.raises(JsonRpcException, match="too long") as e:
            handle_explain(settings(s.url), "SELECT 1", "q.py")
        assert e.value.code == types.LSPErrorCodes.RequestFailed
    finally:
        s.close()


def test_no_model_server_is_a_readable_error():
    with pytest.raises(JsonRpcException, match="Is llama-server running"):
        handle_explain(settings("http://127.0.0.1:9"), "SELECT 1", "q.py")   # nothing listens on 9

def test_timeout_is_a_readable_error(monkeypatch):
    def hang(*args, **kwargs):
        raise requests.Timeout()
    monkeypatch.setattr("text2sql.lsp.explain", hang)
    with pytest.raises(JsonRpcException, match="took too long"):
        handle_explain(settings("http://unused"), "SELECT 1", "q.py")

def test_schema_from_sql_file(tmp_path):
    f = tmp_path / "shop.sql"
    f.write_text(SCHEMA + "\n\n")
    assert load_schema(f) == SCHEMA


def test_schema_from_sqlite_file(tmp_path):
    f = tmp_path / "shop.db"
    with closing(sqlite3.connect(f)) as con:
        con.execute("CREATE TABLE customers (id integer PRIMARY KEY, country text)")
        con.executemany("INSERT INTO customers (country) VALUES (?)", [("DE",), ("US",)])
        con.commit()
    assert load_schema(f) == (
        "CREATE TABLE customers (\n"
        "  id integer PRIMARY KEY,\n"
        "  country text  -- e.g. 'DE', 'US'\n"
        ");")


def test_views_from_sqlite_file(tmp_path):
    """After the tables, as written, and each still ends where it should."""
    f = tmp_path / "shop.db"
    with closing(sqlite3.connect(f)) as con:
        con.executescript("CREATE TABLE a (x integer);\n"
                          "CREATE VIEW v AS\n  SELECT x FROM a  -- all of them\n;\n"
                          "CREATE VIEW w AS SELECT x AS y FROM v;\n"
                          "CREATE TABLE b (x integer);")
    schema = load_schema(f)
    assert schema == (
        "CREATE TABLE a (\n  x integer\n);\n"
        "CREATE TABLE b (\n  x integer\n);\n"
        "CREATE VIEW v AS\n  SELECT x FROM a  -- all of them\n;\n"
        "CREATE VIEW w AS SELECT x AS y FROM v;")
    assert [t.name for t in read_tables(schema)] == ["a", "b", "v", "w"]


def test_schema_other_file_type(tmp_path):
    with pytest.raises(ValueError, match=".sql or SQLite"):
        load_schema(tmp_path / "shop.csv")


def test_end_to_end_over_lsp(server, tmp_path):
    """Start `python -m text2sql.lsp` and send it real LSP messages, like an editor would."""
    schema = tmp_path / "shop.sql"
    schema.write_text(SCHEMA)

    async def session():
        client = LanguageClient("test-client", "0")
        await client.start_io(sys.executable, "-m", "text2sql.lsp", "--schema", str(schema),
                              "--dialect", "sqlite", "--url", server.url)
        try:
            await client.initialize_async(types.InitializeParams(capabilities=types.ClientCapabilities()))
            client.initialized(types.InitializedParams())
            result = await asyncio.wait_for(client.protocol.send_request_async(
                EXPLAIN, {"sql": "SELECT x FROM t", "path": "q.py"}), timeout=30)
            await client.shutdown_async(None)
            client.exit(None)
            return result
        finally:
            await client.stop()

    result = asyncio.run(session())
    assert result.text == "Returns x from t."
    _, body = server.requests[1]
    assert body["n_predict"] == MAX_ANSWER_TOKENS


def test_progress_notifications_over_lsp(server, tmp_path):
    """With an id in the request, the server sends the text so far as it streams in."""
    schema = tmp_path / "shop.sql"
    schema.write_text(SCHEMA)
    progress = []

    async def session():
        client = LanguageClient("test-client", "0")

        @client.feature(EXPLAIN_PROGRESS)
        def on_progress(params):
            progress.append((params.id, params.text))

        await client.start_io(sys.executable, "-m", "text2sql.lsp", "--schema", str(schema),
                              "--dialect", "sqlite", "--url", server.url)
        try:
            await client.initialize_async(types.InitializeParams(capabilities=types.ClientCapabilities()))
            client.initialized(types.InitializedParams())
            result = await asyncio.wait_for(client.protocol.send_request_async(
                EXPLAIN, {"sql": "SELECT x FROM t", "path": "q.py", "id": 7}), timeout=30)
            await client.shutdown_async(None)
            client.exit(None)
            return result
        finally:
            await client.stop()

    result = asyncio.run(session())
    assert result.text == "Returns x from t."
    assert progress == [(7, "Returns"), (7, "Returns x"), (7, "Returns x from"), (7, "Returns x from t.")]


def test_code_lenses():
    lenses = code_lenses("file:///q.py", 'a = "SELECT x FROM t"\nb = "hi"', "python")
    assert len(lenses) == 1
    lens = lenses[0]
    assert (lens.range.start.line, lens.range.start.character) == (0, 5)
    assert (lens.range.end.line, lens.range.end.character) == (0, 20)
    assert lens.command.title == "$(database) Explain"
    assert lens.command.command == EXPLAIN_RANGE_COMMAND
    assert lens.command.arguments == ["file:///q.py", lens.range]


def test_code_lenses_other_languages_get_none():
    assert code_lenses("file:///q.rb", 'a = "SELECT x FROM t"', "ruby") == []
    assert code_lenses("file:///q", 'a = "SELECT x FROM t"', None) == []


def test_code_lens_over_lsp(server, tmp_path):
    """Open a file the way an editor does, then ask for its lenses."""
    schema = tmp_path / "shop.sql"
    schema.write_text(SCHEMA)
    uri = (tmp_path / "q.py").as_uri()

    async def session():
        client = LanguageClient("test-client", "0")
        await client.start_io(sys.executable, "-m", "text2sql.lsp", "--schema", str(schema),
                              "--dialect", "sqlite", "--url", server.url)
        try:
            await client.initialize_async(types.InitializeParams(capabilities=types.ClientCapabilities()))
            client.initialized(types.InitializedParams())
            client.text_document_did_open(types.DidOpenTextDocumentParams(text_document=types.TextDocumentItem(
                uri=uri, language_id="python", version=1, text='q = "SELECT x FROM t"\n')))
            lenses = await asyncio.wait_for(client.text_document_code_lens_async(
                types.CodeLensParams(text_document=types.TextDocumentIdentifier(uri=uri))), timeout=30)
            await client.shutdown_async(None)
            client.exit(None)
            return lenses
        finally:
            await client.stop()

    lenses = asyncio.run(session())
    assert len(lenses) == 1
    assert (lenses[0].range.start.line, lenses[0].range.start.character) == (0, 5)
    assert lenses[0].command.command == EXPLAIN_RANGE_COMMAND
