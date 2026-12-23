"""The language server: what an editor talks to.

The editor starts this as a separate program and the two exchange JSON messages over its
stdin and stdout (the Language Server Protocol, LSP). pygls handles that plumbing; this file
only says what to do with each message.

Two custom requests:

    text2sql/explain   params {"sql": "...", "path": "...", "id": 7}
                       ->  {"text": "...", "tokens": 22, "tokPerSec": 55.1}

    text2sql/complete  params {"uri": "...", "position": {"line": 3, "character": 20}}
                       ->  the same shape, or null if the cursor isn't in SQL

While the model writes an explanation, the server also sends notifications (one-way messages, no reply)
with the text so far, tagged with the request's "id" so the editor knows which one it's for:

    text2sql/explainProgress   {"id": 7, "text": "Returns the names of"}

"id" is optional; without it there are no progress notifications.

The server also answers the standard CodeLens request (textDocument/codeLens): one "Explain"
lens above every SQL query in a Python, TypeScript or SQL file (found by detect.py). Clicking
it runs the editor's text2sql.explainRange command with the document's uri and the query's range.

Run (an editor extension does this for you):

    python -m text2sql.lsp --schema shop.sql --dialect sqlite

Never print() in this file: stdout is the message channel, and stray text breaks it. pygls
logs to stderr, which is safe.
"""
from __future__ import annotations

import argparse
import asyncio
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

import requests
from lsprotocol import types
from pygls.exceptions import JsonRpcException
from pygls.lsp.server import LanguageServer

from text2sql.complete import complete
from text2sql.config import SHIPPED, ModelConfig, load_model_config
from text2sql.detect import Position, find_sql, sql_at
from text2sql.explain import PromptTooLong, explain
from text2sql.model import DEFAULT_URL, Completion
from text2sql.schema import sqlite_tables, sqlite_views
from text2sql.select_tables import Table, read_tables

EXPLAIN = "text2sql/explain"
EXPLAIN_PROGRESS = "text2sql/explainProgress"
COMPLETE = "text2sql/complete"
EXPLAIN_RANGE_COMMAND = "text2sql.explainRange"   # registered by the extension, in extension.ts

# The editor's language id for a file -> the language name detect.py takes. Others get no lenses
# and no autocomplete.
LENS_LANGUAGES = {"python": "python", "typescript": "typescript", "sql": "sql"}


@dataclass(frozen=True)
class Settings:
    """Everything the server needs, loaded once at startup. Later these come from the
    editor's settings; for now, from command-line flags."""
    schema_ddl: str
    dialect: str
    config: ModelConfig
    url: str
    tables: tuple[Table, ...] = ()   # schema_ddl split into tables and views, for when it's too long to send whole


def load_schema(path: str | Path) -> str:
    """Schema text from a .sql file (used as-is) or a SQLite .db file (tables rendered compactly,
    with example values, then the views as written)."""
    path = Path(path)
    if path.suffix == ".sql":
        return path.read_text(encoding="utf-8").strip()
    if path.suffix in (".db", ".sqlite", ".sqlite3"):
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as con:   # read-only
            return "\n".join([*sqlite_tables(con, values=True).values(), *sqlite_views(con)])
    raise ValueError(f"schema must be a .sql or SQLite .db file, got {path.name}")


def file_name(path: str) -> str:
    """'C:\\code\\app\\reports.py' -> 'reports.py'. Only the name goes to the model."""
    return path.replace("\\", "/").rsplit("/", 1)[-1]


def handle_explain(s: Settings, sql: str, path: str,
                   on_text: Callable[[str], None] | None = None) -> dict:
    """The work behind text2sql/explain. on_text gets the text so far while the model writes.
    Failures become an LSP error whose message the editor can show as is."""
    with readable_errors(s.url):
        out = explain(sql, s.schema_ddl, file_name(path), s.dialect, s.config, url=s.url,
                      on_text=on_text, tables=s.tables)
    return reply(out)


def handle_complete(s: Settings, text: str, language_id: str | None, path: str,
                    cursor: Position) -> dict | None:
    """The work behind text2sql/complete: what to insert at the cursor. None if the cursor isn't
    in SQL, and then the model isn't called."""
    language = LENS_LANGUAGES.get(language_id or "")
    if language is None:
        return None
    query = sql_at(text, language, cursor)
    if query is None:
        return None
    with readable_errors(s.url):
        out = complete(query, text, language, s.schema_ddl, file_name(path), s.dialect, s.config,
                       url=s.url, tables=s.tables)
    return reply(out)


def reply(out: Completion) -> dict:
    return {"text": out.text, "tokens": out.tokens, "tokPerSec": out.tok_per_sec}


@contextmanager
def readable_errors(url: str) -> Iterator[None]:
    """Turns what can go wrong with a model call into LSP errors with a message to show as is."""
    try:
        yield
    except PromptTooLong as e:
        raise request_failed(f"Query and schema are too long for the model: {e}")
    except requests.ConnectionError:
        raise request_failed(f"Can't reach the model server at {url}. Is llama-server running?")
    except requests.HTTPError as e:
        raise request_failed(f"The model server returned an error: {e}")
    except requests.Timeout:
        raise request_failed(f"The model server at {url} took too long to answer.")


def request_failed(message: str) -> JsonRpcException:
    """LSP's error for 'the request was valid, but it didn't work'."""
    return JsonRpcException(message=message, code=types.LSPErrorCodes.RequestFailed)


def code_lenses(uri: str, text: str, language_id: str | None) -> list[types.CodeLens]:
    """One "Explain" lens per SQL query in the file. The editor redraws lenses as you type, so
    this runs on (nearly) every edit; find_sql is fast enough for that."""
    language = LENS_LANGUAGES.get(language_id or "")
    if language is None:
        return []
    lenses = []
    for query in find_sql(text, language):
        # find_sql's positions are already what LSP wants: 0-based lines, UTF-16 characters.
        lens_range = types.Range(start=types.Position(line=query.start[0], character=query.start[1]),
                                 end=types.Position(line=query.end[0], character=query.end[1]))
        # $(database) is a VS Code built-in icon (a cylinder, like the logo); lenses can't show images.
        command = types.Command(title="$(database) Explain", command=EXPLAIN_RANGE_COMMAND,
                                arguments=[uri, lens_range])
        lenses.append(types.CodeLens(range=lens_range, command=command))
    return lenses


def make_server(s: Settings) -> LanguageServer:
    server = LanguageServer("text2sql", "0.0.1")

    @server.feature(EXPLAIN)
    @server.thread()      # run in a worker thread, so the server keeps answering while the model works
    def on_explain(ls, params):   # a first parameter named "ls" gets the server from pygls
        request_id = getattr(params, "id", None)
        on_text = None
        if request_id is not None:
            on_text = lambda text: ls.protocol.notify(EXPLAIN_PROGRESS, {"id": request_id, "text": text})
        return handle_explain(s, params.sql, params.path, on_text)

    @server.feature(COMPLETE)
    async def on_complete(ls, params):
        # Read the file now, not in the worker thread: by then the user may have typed more, and
        # the position wouldn't match the text.
        doc = ls.workspace.get_text_document(params.uri)
        cursor = (params.position.line, params.position.character)
        return await asyncio.to_thread(handle_complete, s, doc.source, doc.language_id, doc.path, cursor)

    @server.feature(types.TEXT_DOCUMENT_CODE_LENS)
    def on_code_lens(ls, params: types.CodeLensParams):
        # pygls keeps a copy of every open file, updated as the editor sends changes.
        doc = ls.workspace.get_text_document(params.text_document.uri)
        return code_lenses(doc.uri, doc.source, doc.language_id)

    return server


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m text2sql.lsp", description="text2sql language server")
    ap.add_argument("--schema", required=True, help=".sql file or SQLite .db file")
    ap.add_argument("--dialect", required=True, choices=["sqlite", "postgres"])
    ap.add_argument("--model", default="qwen2.5-coder-3b-sql", help="model config name")
    ap.add_argument("--models-file", default=str(SHIPPED), help="JSON of your own models, on top of the shipped ones")
    ap.add_argument("--url", default=DEFAULT_URL, help="llama-server address")
    a = ap.parse_args(argv)

    # starts once per session
    schema_ddl = load_schema(a.schema)
    s = Settings(schema_ddl=schema_ddl, dialect=a.dialect,
                 config=load_model_config(a.model, a.models_file), url=a.url,
                 tables=read_tables(schema_ddl))
    make_server(s).start_io()


if __name__ == "__main__":
    main()
