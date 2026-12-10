"""The language server: what an editor talks to.

The editor starts this as a separate program and the two exchange JSON messages over its
stdin and stdout (the Language Server Protocol, LSP). pygls handles that plumbing; this file
only says what to do with each message.

One custom request so far:

    text2sql/explain   params {"sql": "...", "path": "...", "id": 7}
                       ->  {"text": "...", "tokens": 22, "tokPerSec": 55.1}

While the model writes, the server also sends notifications (one-way messages, no reply)
with the text so far, tagged with the request's "id" so the editor knows which one it's for:

    text2sql/explainProgress   {"id": 7, "text": "Returns the names of"}

"id" is optional; without it there are no progress notifications.

Run (an editor extension does this for you):

    python -m text2sql.lsp --schema shop.sql --dialect sqlite

Never print() in this file: stdout is the message channel, and stray text breaks it. pygls
logs to stderr, which is safe.
"""
from __future__ import annotations

import argparse
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import requests
from lsprotocol import types
from pygls.exceptions import JsonRpcException
from pygls.lsp.server import LanguageServer

from text2sql.config import SHIPPED, ModelConfig, load_model_config
from text2sql.explain import PromptTooLong, explain
from text2sql.model import DEFAULT_URL
from text2sql.schema import sqlite_tables

EXPLAIN = "text2sql/explain"
EXPLAIN_PROGRESS = "text2sql/explainProgress"


@dataclass(frozen=True)
class Settings:
    """Everything the server needs, loaded once at startup. Later these come from the
    editor's settings; for now, from command-line flags."""
    schema_ddl: str
    dialect: str
    config: ModelConfig
    url: str


def load_schema(path: str | Path) -> str:
    """Schema text from a .sql file (used as-is) or a SQLite .db file (rendered compactly,
    with example values)."""
    path = Path(path)
    if path.suffix == ".sql":
        return path.read_text(encoding="utf-8").strip()
    if path.suffix in (".db", ".sqlite", ".sqlite3"):
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as con:   # read-only
            return "\n".join(sqlite_tables(con, values=True).values())
    raise ValueError(f"schema must be a .sql or SQLite .db file, got {path.name}")


def file_name(path: str) -> str:
    """'C:\\code\\app\\reports.py' -> 'reports.py'. Only the name goes to the model."""
    return path.replace("\\", "/").rsplit("/", 1)[-1]


def handle_explain(s: Settings, sql: str, path: str,
                   on_text: Callable[[str], None] | None = None) -> dict:
    """The work behind text2sql/explain. on_text gets the text so far while the model writes.
    Failures become an LSP error whose message the editor can show as is."""
    try:
        out = explain(sql, s.schema_ddl, file_name(path), s.dialect, s.config, url=s.url,
                      on_text=on_text)
    except PromptTooLong as e:
        raise request_failed(f"Query and schema are too long for the model: {e}")
    except requests.ConnectionError:
        raise request_failed(f"Can't reach the model server at {s.url}. Is llama-server running?")
    except requests.HTTPError as e:
        raise request_failed(f"The model server returned an error: {e}")
    except requests.Timeout:
        raise request_failed(f"The model server at {s.url} took too long to answer.")
    return {"text": out.text, "tokens": out.tokens, "tokPerSec": out.tok_per_sec}


def request_failed(message: str) -> JsonRpcException:
    """LSP's error for 'the request was valid, but it didn't work'."""
    return JsonRpcException(message=message, code=types.LSPErrorCodes.RequestFailed)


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

    return server


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m text2sql.lsp", description="text2sql language server")
    ap.add_argument("--schema", required=True, help=".sql file or SQLite .db file")
    ap.add_argument("--dialect", required=True, choices=["sqlite", "postgres"])
    ap.add_argument("--model", default="qwen2.5-coder-3b-sql", help="model config name")
    ap.add_argument("--models-file", default=str(SHIPPED), help="JSON of model configs")
    ap.add_argument("--url", default=DEFAULT_URL, help="llama-server address")
    a = ap.parse_args(argv)

    # starts once per session
    s = Settings(schema_ddl=load_schema(a.schema), dialect=a.dialect,
                 config=load_model_config(a.model, a.models_file), url=a.url)
    make_server(s).start_io()


if __name__ == "__main__":
    main()
