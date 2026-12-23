"""Explore: run one query on a SQLite file and return the rows. It can only read. (For Postgres,
see postgres.py.)

    run("shop.db", "SELECT name, country FROM customers")
        ->  columns ["name", "country"], rows [["Maya Lopez", "Spain"], ...]

The model writes the SQL, so nothing it does may change data or hang the editor:

1. The file is opened read-only, and SQLite asks allow() about every action in the query before
   running it. Anything but reading is blocked.
2. A query is stopped after MAX_SECONDS.
3. At most MAX_ROWS rows come back.
"""
from __future__ import annotations

import json
import math
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

MAX_SECONDS = 5.0   # my pick
MAX_ROWS = 200      # my pick: enough to look through, and quick to draw

# What a query may do. PRAGMA data_version is what SQLite's own full-text search runs to read.
READING = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}
MAX_JS_INT = 2**53 - 1   # the editor is JavaScript, which rounds bigger whole numbers


@dataclass
class Result:
    columns: list[str] = field(default_factory=list)
    rows: list[list] = field(default_factory=list)   # each value is text, a number, or None (NULL)
    more: bool = False      # there were more than MAX_ROWS
    seconds: float = 0.0
    error: str = ""         # why there are no rows; "" if it worked
    blocked: bool = False   # the error is that it tried to do more than read


def run(path: str | Path, sql: str) -> Result:
    """Run sql, one statement, on the SQLite file at path. A query that fails gives a Result with
    an error, not an exception."""
    path = Path(path).resolve()
    if not path.is_file():
        return Result(error=f"There's no database at {path}.")

    blocked = False

    def allow(action: int, name: str | None, *_) -> int:
        nonlocal blocked
        if action in READING or (action == sqlite3.SQLITE_PRAGMA and name == "data_version"):
            return sqlite3.SQLITE_OK
        blocked = True
        return sqlite3.SQLITE_DENY

    start = time.perf_counter()
    out_of_time = lambda: time.perf_counter() - start > MAX_SECONDS
    try:
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as con:
            con.text_factory = lambda raw: raw.decode("utf-8", "replace")   # one bad letter isn't an error
            con.set_authorizer(allow)
            con.set_progress_handler(out_of_time, 10_000)   # asked every 10,000 small steps; True stops it
            cursor = con.execute(sql)
            rows = cursor.fetchmany(MAX_ROWS + 1)
            columns = [c[0] for c in cursor.description or []]
    except (sqlite3.Error, sqlite3.Warning) as e:
        seconds = time.perf_counter() - start
        if blocked:
            return Result(error="Blocked: Explore only reads data.", blocked=True, seconds=seconds)
        if getattr(e, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT:
            return Result(error=f"Stopped after {MAX_SECONDS:g} seconds.", seconds=seconds)
        return Result(error=str(e), seconds=seconds)
    return Result(columns, [[to_json(v) for v in row] for row in rows[:MAX_ROWS]],
                  len(rows) > MAX_ROWS, time.perf_counter() - start)


def to_json(value: object) -> object:
    """A database value as something the editor can receive and show unchanged."""
    if isinstance(value, bytes):
        return f"<{len(value)} bytes>"
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Decimal) and value.is_finite():   # Postgres's numeric
        value = int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, int):
        return str(value) if abs(value) > MAX_JS_INT else value
    if isinstance(value, float) and math.isfinite(value):   # JSON has no infinity
        return value
    if isinstance(value, (list, dict)):
        return json.dumps(value, default=str, ensure_ascii=False)
    return str(value)
