"""The language server: what an editor talks to.

The editor starts this as a separate program and the two exchange JSON messages over its
stdin and stdout (the Language Server Protocol, LSP). pygls handles that plumbing; this file
only says what to do with each message.

The custom requests:

    text2sql/explain   params {"sql": "...", "path": "...", "id": 7}
                       ->  {"text": "...", "tokens": 22, "tokPerSec": 55.1}

    text2sql/complete  params {"uri": "...", "position": {"line": 3, "character": 20}}
                       ->  the same shape, or null if the cursor isn't in SQL
                           With "modelOff": true the model isn't asked, and "text" is empty

    text2sql/database  params {}
                       ->  {"name": "shop.db", "dialect": "sqlite", "examples": ["how many customers"]}
                           "name" is null if the schema is a .sql file, so there's nothing to query

    text2sql/ask       params {"question": "top 5 customers by revenue", "id": 7}
                       ->  {"sql": "...", "problem": "", "cutOff": false, "tokens": 41, "tokPerSec": 55.1}

    text2sql/run       params {"sql": "..."}
                       ->  {"columns": ["name"], "rows": [["Ada"]], "more": false, "seconds": 0.002,
                            "error": "", "blocked": false}

The last three are for Explore. They're separate, so the query shows up before it's run.

While the model writes an explanation, the server also sends notifications (one-way messages, no reply)
with the text so far, tagged with the request's "id" so the editor knows which one it's for:

    text2sql/explainProgress   {"id": 7, "text": "Returns the names of"}

and the same for text2sql/ask, with the query so far:

    text2sql/askProgress       {"id": 7, "sql": "SELECT c.name,"}

"id" is optional; without it there are no progress notifications.

The server also answers the standard CodeLens request (textDocument/codeLens): one "Explain"
lens above every SQL query in a Python, TypeScript or SQL file (found by detect.py). Clicking
it runs the editor's text2sql.explainRange command with the document's uri and the query's range.

Run (an editor extension does this for you):

    python -m text2sql.lsp --schema shop.sql --dialect sqlite

With a Postgres address in the environment variable TEXT2SQL_POSTGRES_URL, the schema comes from that
database and Explore queries it; --schema and --dialect aren't used.

Never print() in this file: stdout is the message channel, and stray text breaks it. pygls
logs to stderr, which is safe.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import requests
from lsprotocol import types
from pygls.exceptions import JsonRpcException
from pygls.lsp.server import LanguageServer

from text2sql.ask import ask, example_questions
from text2sql.complete import complete
from text2sql.config import SHIPPED, ModelConfig, load_model_config
from text2sql.detect import Position, find_sql, sql_at
from text2sql.explain import PromptTooLong, explain
from text2sql.model import DEFAULT_URL, Completion
from text2sql.run import Result, run
from text2sql.schema import sqlite_tables, sqlite_views
from text2sql.select_tables import Table, read_tables

if TYPE_CHECKING:
    from text2sql.postgres import Postgres

EXPLAIN = "text2sql/explain"
EXPLAIN_PROGRESS = "text2sql/explainProgress"
COMPLETE = "text2sql/complete"
DATABASE = "text2sql/database"
ASK = "text2sql/ask"
ASK_PROGRESS = "text2sql/askProgress"
RUN = "text2sql/run"
EXPLAIN_RANGE_COMMAND = "text2sql.explainRange"   # registered by the extension, in extension.ts

# The editor's language id for a file -> the language name detect.py takes. Others get no lenses
# and no autocomplete.
LENS_LANGUAGES = {"python": "python", "typescript": "typescript", "sql": "sql"}

SQLITE_FILES = (".db", ".sqlite", ".sqlite3")


@dataclass(frozen=True)
class Settings:
    """Everything the server needs, loaded once at startup. Later these come from the
    editor's settings; for now, from command-line flags."""
    schema_ddl: str
    dialect: str
    config: ModelConfig
    url: str
    tables: tuple[Table, ...] = ()   # schema_ddl split into tables and views, for when it's too long to send whole
    database: Path | Postgres | None = None   # what Explore queries; None if the schema is a .sql file
    problem: str = ""   # why the Postgres database can't be used; every request then answers with this


def is_sqlite(path: Path) -> bool:
    """By the name, or by how every SQLite file starts, since people name them anything."""
    if path.suffix.lower() in SQLITE_FILES:
        return True
    try:
        with path.open("rb") as f:
            return f.read(16) == b"SQLite format 3\0"
    except OSError:
        return False


def load_schema(path: str | Path) -> str:
    """Schema text from a .sql file (used as-is) or a SQLite .db file (tables rendered compactly,
    with example values, then the views as written)."""
    path = Path(path)
    if path.suffix == ".sql":
        return path.read_text(encoding="utf-8").strip()
    if is_sqlite(path):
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
    check(s)
    with readable_errors(s.url):
        out = explain(sql, s.schema_ddl, file_name(path), s.dialect, s.config, url=s.url,
                      on_text=on_text, tables=s.tables)
    return reply(out)


def handle_complete(s: Settings, text: str, language_id: str | None, path: str,
                    cursor: Position, model_off: bool = False) -> dict | None:
    """The work behind text2sql/complete: what to insert at the cursor. None if the cursor isn't
    in SQL, and then the model isn't called. With model_off it's never called: the editor only wants
    to know if this is SQL, so it can load the model."""
    language = LENS_LANGUAGES.get(language_id or "")
    if language is None:
        return None
    query = sql_at(text, language, cursor)
    if query is None:
        return None
    if model_off:
        return {"text": "", "tokens": 0, "tokPerSec": 0.0}
    check(s)
    with readable_errors(s.url):
        out = complete(query, text, language, s.schema_ddl, file_name(path), s.dialect, s.config,
                       url=s.url, tables=s.tables)
    return reply(out)


def handle_database(s: Settings) -> dict:
    """The work behind text2sql/database."""
    check(s)
    return {"name": s.database.name if s.database else None, "dialect": explore_dialect(s),
            "examples": example_questions(s.tables)}


def handle_ask(s: Settings, question: str, on_sql: Callable[[str], None] | None = None) -> dict:
    """The work behind text2sql/ask. on_sql gets the query so far while the model writes."""
    check(s)
    with readable_errors(s.url):
        a = ask(question, s.schema_ddl, explore_dialect(s), s.config, url=s.url, tables=s.tables, on_sql=on_sql)
    return {"sql": a.sql, "problem": a.problem, "cutOff": a.cut_off, "tokens": a.tokens,
            "tokPerSec": a.tok_per_sec}


def handle_run(s: Settings, sql: str) -> dict:
    """The work behind text2sql/run."""
    if s.database is None:
        return asdict(Result(error="There's no database to run this on."))
    if isinstance(s.database, Path):
        return asdict(run(s.database, sql))
    return asdict(s.database.run(sql))


def explore_dialect(s: Settings) -> str:
    """The query has to run on this database, whatever the dialect setting (for the code) says."""
    return "sqlite" if isinstance(s.database, Path) else s.dialect


def check(s: Settings) -> None:
    if s.problem:
        raise request_failed(s.problem)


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
        return await asyncio.to_thread(handle_complete, s, doc.source, doc.language_id, doc.path, cursor,
                                       getattr(params, "modelOff", False))

    @server.feature(DATABASE)
    def on_database(ls, params):
        return handle_database(s)

    @server.feature(ASK)
    async def on_ask(ls, params):
        request_id = getattr(params, "id", None)
        on_sql = None
        if request_id is not None:
            on_sql = lambda sql: ls.protocol.notify(ASK_PROGRESS, {"id": request_id, "sql": sql})
        return await asyncio.to_thread(handle_ask, s, params.question, on_sql)

    @server.feature(RUN)
    async def on_run(ls, params):
        return await asyncio.to_thread(handle_run, s, params.sql)

    @server.feature(types.TEXT_DOCUMENT_CODE_LENS)
    def on_code_lens(ls, params: types.CodeLensParams):
        # pygls keeps a copy of every open file, updated as the editor sends changes.
        doc = ls.workspace.get_text_document(params.text_document.uri)
        return code_lenses(doc.uri, doc.source, doc.language_id)

    return server


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m text2sql.lsp", description="text2sql language server")
    ap.add_argument("--schema", help=".sql file or SQLite .db file")
    ap.add_argument("--dialect", default="postgres", choices=["sqlite", "postgres"])
    ap.add_argument("--model", default="qwen2.5-coder-3b-sql", help="model config name")
    ap.add_argument("--models-file", default=str(SHIPPED), help="JSON of your own models, on top of the shipped ones")
    ap.add_argument("--url", default=DEFAULT_URL, help="llama-server address")
    a = ap.parse_args(argv)

    # starts once per session
    config = load_model_config(a.model, a.models_file)
    address = os.environ.pop("TEXT2SQL_POSTGRES_URL", "")   # URL_VARIABLE in postgres.py
    if address:
        s = postgres_settings(address, config, a.url)
    elif a.schema:
        schema_ddl = load_schema(a.schema)
        s = Settings(schema_ddl=schema_ddl, dialect=a.dialect, config=config, url=a.url,
                     tables=read_tables(schema_ddl),
                     database=Path(a.schema) if is_sqlite(Path(a.schema)) else None)
    else:
        ap.error("--schema is required")
    make_server(s).start_io()


def postgres_settings(address: str, config: ModelConfig, url: str) -> Settings:
    """If the database can't be reached, the server still starts, to be able to say so."""
    import psycopg   # here, because it's slow to load and most sessions don't need it

    from text2sql import postgres
    try:
        database = postgres.connect_to(address)
        schema_ddl = postgres.read_schema(address)
    except psycopg.Error as e:
        return Settings("", "postgres", config, url, problem=f"Can't use the Postgres database: {postgres.message(e)}")
    return Settings(schema_ddl, "postgres", config, url, read_tables(schema_ddl), database)


if __name__ == "__main__":
    main()
