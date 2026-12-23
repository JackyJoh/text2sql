"""Autocomplete: the cursor in a half-typed query in, the missing piece out.

The file is cut at the cursor, and the model writes what goes in between:

    shop.py
    def us_customers(db):
        return db.execute("SELECT name FROM customers WHERE ▮")     <- the model writes here

What it writes is then shortened and checked (tidy.py) before anyone sees it.

The model was trained on the same shape (text2sql-model/src/examples/render.py): a .sql file with
only the query, or one Python or TypeScript function with the query in it. So that's all we send
of the file, however long it is.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import replace

from text2sql.build import build
from text2sql.config import ModelConfig
from text2sql.detect import SqlAtCursor
from text2sql.explain import fit_prompt
from text2sql.inputs import PromptInput
from text2sql.model import DEFAULT_URL, Completion, call_model
from text2sql.select_tables import Table
from text2sql.tidy import tidy

MAX_ANSWER_TOKENS = 64   # the design doc's cap for autocomplete: a clause or two, and quick
MAX_QUERY_TOKENS = 256   # for a whole query; the longest answer in training

# The most code to send from each side of the query, in characters, so the schema keeps its room.
# My picks. Training kept about 300 tokens after the cursor, which is roughly 900 characters.
MAX_CODE_BEFORE = 1500
MAX_CODE_AFTER = 900


def complete(query: SqlAtCursor, file_text: str, language: str, schema_ddl: str, current_path: str,
             dialect: str, config: ModelConfig, url: str = DEFAULT_URL,
             tables: Sequence[Table] = ()) -> Completion:
    """Return what to insert at the cursor (.text; "" if there's nothing good to show).

    That's one clause, or the rest of the query if a "-- ..." line right above it says what it
    should do.

    query      from sql_at(), for this file_text
    language   "python", "typescript" or "sql"
    The rest is the same as for explain(). Raises PromptTooLong if it can't fit.
    """
    t = config.tokens
    code_before, code_after = code_around(query, file_text, language)
    # Training text only has "\n" line breaks; a file from Windows has "\r\n".
    prefix = (code_before + file_text[query.start:query.cursor]).replace("\r\n", "\n")
    suffix = (file_text[query.cursor:query.end] + code_after).replace("\r\n", "\n")

    def prompt_with(schema: str) -> str:
        return build(PromptInput(repo_name=current_path, dialect=dialect, schema_ddl=schema,
                                 current_path=current_path, prefix=prefix, suffix=suffix), t)

    whole = comment_above(file_text, query.start) != ""
    max_tokens = MAX_QUERY_TOKENS if whole else MAX_ANSWER_TOKENS
    prompt = fit_prompt(prompt_with, schema_ddl, query.before + query.after, config, max_tokens,
                        url, tables, text=code_before)
    out = call_model(prompt, max_tokens=max_tokens, stop=[";", t.file_sep], url=url)
    return replace(out, text=tidy(query, out.text, tables, whole, cut_off=out.tokens >= max_tokens))


def code_around(query: SqlAtCursor, text: str, language: str) -> tuple[str, str]:
    """The parts of the file to show before and after the query.

    .sql: the comment lines right above it, which often say what it should do. Nothing after.
    Python and TypeScript: the rest of the function it's in.
    """
    if language == "sql":
        return comment_above(text, query.start), ""
    start = max(function_start(text, query.start), query.start - MAX_CODE_BEFORE)
    end = min(function_end(text, query.end), query.end + MAX_CODE_AFTER)
    return text[start:query.start], text[query.end:end]


def comment_above(text: str, start: int) -> str:
    """The "-- ..." lines directly above start, with their line breaks. "" if there are none."""
    line = text.rfind("\n", 0, start) + 1
    first = line
    while first > 0:
        previous = text.rfind("\n", 0, first - 1) + 1
        if not text[previous:first].lstrip().startswith("--"):
            break
        first = previous
    return text[first:start] if first < line else ""


def function_start(text: str, start: int) -> int:
    """Where the nearest line that isn't indented starts, such as "def us_customers(db):". The
    query's own first line doesn't count if it's only the query, as in a flush-left \"\"\" string."""
    line = text.rfind("\n", 0, start) + 1
    if line == start and line > 0:
        line = text.rfind("\n", 0, line - 1) + 1
    while line > 0 and text[line] in " \t\r\n":
        line = text.rfind("\n", 0, line - 1) + 1
    return line


# One or more blank lines, then a line that isn't indented: something new starts there.
NEXT_BLOCK = re.compile(r"\n(?:[ \t]*\r?\n)+(?=\S)")


def function_end(text: str, end: int) -> int:
    m = NEXT_BLOCK.search(text, end)
    return m.start() + 1 if m else len(text)
