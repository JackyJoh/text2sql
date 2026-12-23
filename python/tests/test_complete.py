"""complete() and text2sql/complete, against a fake llama-server (fake_server.py), so no GPU.
"|" marks the cursor."""
import asyncio
import sys

import pytest
from lsprotocol import types
from pygls.exceptions import JsonRpcException
from pygls.lsp.client import LanguageClient

from fake_server import FakeServer
from text2sql.complete import MAX_ANSWER_TOKENS, MAX_CODE_BEFORE, MAX_QUERY_TOKENS
from text2sql.config import load_model_config
from text2sql.detect import Positions
from text2sql.lsp import COMPLETE, Settings, handle_complete
from text2sql.select_tables import read_tables

QWEN = load_model_config("qwen2.5-coder-3b-sql")
SCHEMA = "CREATE TABLE customers (\n  name text,\n  country text\n);"


@pytest.fixture
def server():
    s = FakeServer(reply=" country = 'US'")
    yield s
    s.close()


def ask(server, marked, language="python", path="C:\\Users\\me\\q.py", **settings):
    index = marked.index("|")
    text = marked[:index] + marked[index + 1:]
    s = Settings(**{"schema_ddl": SCHEMA, "dialect": "sqlite", "config": QWEN, "url": server.url, **settings})
    return handle_complete(s, text, language, path, Positions(text).position(index))


def gap(server):
    """(text before the gap, text after it) in the prompt the model got."""
    prompt = server.requests[-1][1]["prompt"]
    before, after = prompt.split("<|fim_prefix|>")[1].split("<|fim_suffix|>")
    return before, after.removesuffix("<|fim_middle|>")


def test_returns_the_text_and_stats(server):
    assert ask(server, 'q = "SELECT name FROM customers WHERE |"') == \
        {"text": "country = 'US'", "tokens": 7, "tokPerSec": 50.0}


def test_prompt_and_settings(server):
    ask(server, "SELECT | FROM customers;", "sql", "q.sql")
    path, body = server.requests[-1]
    assert path == "/completion"
    assert body["prompt"] == (
        f"<|repo_name|>q.sql\n<|file_sep|>schema.sql\n-- dialect: sqlite\n{SCHEMA}\n"
        "<|file_sep|>q.sql\n<|fim_prefix|>SELECT <|fim_suffix|> FROM customers<|fim_middle|>")
    assert body["n_predict"] == MAX_ANSWER_TOKENS
    assert body["stop"] == [";", "<|file_sep|>"]


def test_only_the_file_name_reaches_the_model(server):
    ask(server, 'q = "SELECT |"')
    assert "Users" not in server.requests[-1][1]["prompt"]


@pytest.mark.parametrize("marked, language", [
    ("x = 1|", "python"), ('q = "hello |"', "python"), ("SELECT 1; |", "sql"),
    ('q = "SELECT |"', "ruby"), ('q = "SELECT |"', None),
])
def test_not_in_sql_never_calls_the_model(server, marked, language):
    assert ask(server, marked, language) is None
    assert server.requests == []


# --- the code around the query ---------------------------------------------------------------

def test_sql_file_sends_the_comment_and_the_query_only(server):
    ask(server, "SELECT 1;\n\n-- customers\n-- in the US\nSELECT name FROM |\n\nSELECT 2;", "sql")
    assert gap(server) == ("-- customers\n-- in the US\nSELECT name FROM ", "")


def test_sql_file_ignores_a_comment_further_up(server):
    ask(server, "-- about this file\n\nSELECT name FROM |", "sql")
    assert gap(server) == ("SELECT name FROM ", "")


def test_python_sends_only_the_function(server):
    ask(server, 'import x\n\ndef a():\n    pass\n\n\ndef b(db):\n    y = 1\n\n'
                '    return db.execute("SELECT |")\n\n\ndef c():\n    pass\n')
    assert gap(server) == ('def b(db):\n    y = 1\n\n    return db.execute("SELECT ', '")\n')


def test_query_flush_left_in_a_triple_quoted_string(server):
    ask(server, 'import x\n\nQUERY = """\nSELECT |\n"""\n')
    assert gap(server) == ('QUERY = """\nSELECT ', '\n"""\n')


def test_long_function_is_capped(server):
    ask(server, "def b(db):\n" + "    y = 1\n" * 1000 + '    db.execute("SELECT |")\n')
    assert len(gap(server)[0]) == MAX_CODE_BEFORE + len("SELECT ")


def test_windows_line_breaks(server):
    ask(server, 'def b(db):\r\n    db.execute("""\r\n    SELECT name\r\n    |\r\n    """)\r\n')
    assert gap(server) == ('def b(db):\n    db.execute("""\n    SELECT name\n    ', '\n    """)\n')


# --- one clause or the whole query -----------------------------------------------------------

LONG = "FROM customers WHERE country = 'US' ORDER BY name"


@pytest.mark.parametrize("marked, language, expected, cap", [
    ("SELECT name |", "sql", "FROM customers", MAX_ANSWER_TOKENS),
    ("-- customers in the US\nSELECT name |", "sql", LONG, MAX_QUERY_TOKENS),
    ('q = """\n    -- customers in the US\n    SELECT name |\n"""', "python", LONG, MAX_QUERY_TOKENS),
])
def test_a_comment_asks_for_the_whole_query(server, marked, language, expected, cap):
    server.reply = LONG
    assert ask(server, marked, language, tables=read_tables(SCHEMA))["text"] == expected
    assert server.requests[-1][1]["n_predict"] == cap


# --- limits and errors -----------------------------------------------------------------------

def test_big_schema_keeps_the_table_in_the_query():
    ddl = "\n".join(f"CREATE TABLE t{i} (\n  a{i} text\n);" for i in range(300)) + "\n" + SCHEMA
    s = FakeServer(n_tokens=lambda text: len(text) // 3)
    try:
        ask(s, 'q = "SELECT name FROM customers WHERE |"', schema_ddl=ddl, tables=read_tables(ddl))
        prompt = s.requests[-1][1]["prompt"]
        assert "CREATE TABLE customers" in prompt
        assert len(prompt) // 3 <= QWEN.context - MAX_ANSWER_TOKENS
    finally:
        s.close()


def test_too_long_is_a_readable_error():
    s = FakeServer(n_tokens=QWEN.context)
    try:
        with pytest.raises(JsonRpcException, match="too long"):
            ask(s, 'q = "SELECT |"')
    finally:
        s.close()


def test_end_to_end_over_lsp(server, tmp_path):
    """Open a file, type into it, then ask: the server must use the text after the edit."""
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
                uri=uri, language_id="python", version=1, text='q = "SELECT name FROM customers"\n')))
            client.text_document_did_change(types.DidChangeTextDocumentParams(
                text_document=types.VersionedTextDocumentIdentifier(uri=uri, version=2),
                content_changes=[types.TextDocumentContentChangePartial(
                    range=types.Range(start=types.Position(line=0, character=31), end=types.Position(line=0, character=31)),
                    text=" WHERE")]))
            replies = [await asyncio.wait_for(client.protocol.send_request_async(
                COMPLETE, {"uri": uri, "position": {"line": line, "character": character}}), timeout=30)
                for line, character in ((0, 37), (0, 0))]
            await client.shutdown_async(None)
            client.exit(None)
            return replies
        finally:
            await client.stop()

    in_sql, not_in_sql = asyncio.run(session())
    assert in_sql.text == " country = 'US'"
    assert not_in_sql is None
    assert gap(server) == ('q = "SELECT name FROM customers WHERE', '"\n')


def test_model_off_only_says_if_its_sql():
    s = Settings(schema_ddl=SCHEMA, dialect="sqlite", config=QWEN, url="http://127.0.0.1:9")   # nothing there: asking the model would fail
    sql = 'q = "SELECT name FROM customers "\n'
    assert handle_complete(s, sql, "python", "a.py", (0, 31), model_off=True)["text"] == ""
    assert handle_complete(s, sql, "python", "a.py", (0, 1), model_off=True) is None
