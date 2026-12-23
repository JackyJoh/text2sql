"""Explore on a live Postgres database: read its tables, and run queries that can only read.

    db = connect_to("postgresql://postgres:dev@localhost:5432/shop")
    db.name                                 ->  "shop"
    read_schema(db.url)                     ->  "CREATE TABLE customers (...); ..."
    db.run("SELECT name FROM customers")    ->  a Result, the same as run.py gives for SQLite

The model writes the SQL, so a query is limited the same way as in run.py:

1. It runs in a read-only transaction, as a cursor. Postgres refuses to change data in the first,
   and only takes one plain SELECT for the second.
2. Postgres stops it after MAX_SECONDS.
3. At most MAX_ROWS rows come back.

Every setting is for one transaction only. Hosted databases often share one connection between
programs, and a setting that stayed behind would reach the user's own app.

The address has a password in it, so it never goes in a command line, where other programs could
see it. The editor passes it in the environment variable URL_VARIABLE.

    python -m text2sql.postgres     tries that address; prints {"name": "shop", "server": "me@localhost:5432"}
                                    or {"error": "..."}
"""
from __future__ import annotations

import json
import os
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.types.string import TextLoader

from text2sql.run import MAX_ROWS, MAX_SECONDS, Result, to_json
from text2sql.schema import MAX_VALUE_LEN, SAMPLE_ROWS, create_table, example_comment, pick_examples
from text2sql.tidy import tokens

URL_VARIABLE = "TEXT2SQL_POSTGRES_URL"
CONNECT_SECONDS = 5     # my pick
SAMPLE_SECONDS = 10     # my pick: for the example values of all tables together

READS = {"SELECT", "WITH", "VALUES", "TABLE", "("}   # what a query that only reads starts with
WRITES = {"INSERT", "UPDATE", "DELETE", "MERGE"}     # WITH can lead up to one of these
MAX_ENUM_VALUES = 8     # my pick

# Shown the way Postgres writes them. As Python values, some (a date like 'infinity') don't load.
AS_TEXT = ("date", "time", "timetz", "timestamp", "timestamptz", "interval", "json", "jsonb")

# The short names people write, and the schemas in training use.
SHORT_TYPES = [("character varying", "varchar"), ("character(", "char("),
               ("timestamp without time zone", "timestamp"), ("timestamp with time zone", "timestamptz"),
               ("time without time zone", "time"), ("time with time zone", "timetz")]


@dataclass(frozen=True)
class Postgres:
    name: str
    url: str = field(repr=False)   # has the password

    def run(self, sql: str) -> Result:
        return run(self.url, sql)


def connect_to(url: str) -> Postgres:
    """Try the address. Raises psycopg.Error if it doesn't work."""
    with connect(url) as con:
        return Postgres(con.info.dbname, url)


def connect(url: str) -> psycopg.Connection:
    """A connection whose transactions are read-only and time-limited."""
    options = conninfo_to_dict(clean(url))
    if options.get("host") == "localhost" and "hostaddr" not in options:
        # Windows tries ::1 first, and takes 2 seconds to find nothing there (Docker only uses 127.0.0.1).
        options |= {"host": "localhost,localhost", "hostaddr": "127.0.0.1,::1"}
    options |= {"connect_timeout": CONNECT_SECONDS, "client_encoding": "UTF8"}
    con = psycopg.connect(**options, prepare_threshold=None)
    con.read_only = True
    for name in AS_TEXT:
        con.adapters.register_loader(name, TextLoader)
    con.execute(f"SET LOCAL statement_timeout = {int(MAX_SECONDS * 1000)}")   # starts the transaction
    return con


def clean(url: str) -> str:
    """The address as Postgres's own library takes it. Apps' settings often hold a version for
    another library: postgresql+psycopg://... (SQLAlchemy) or ...?schema=public (Prisma)."""
    url = re.sub(r"^(postgres(?:ql)?)\+\w+://", r"\1://", url.strip())
    start, mark, options = url.partition("?")
    kept = [o for o in options.split("&") if o and not o.startswith("schema=")]
    return start + ("?" + "&".join(kept) if kept else "")


def message(e: psycopg.Error) -> str:
    """What went wrong, on one line, without the "LINE 1: DECLARE ..." that Postgres adds."""
    return e.diag.message_primary or str(e).strip().split("\n")[0] or type(e).__name__


# ---------------------------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------------------------

BLOCKED = "Blocked: Explore only reads data."


def run(url: str, sql: str) -> Result:
    """Run sql, one statement. A query that fails gives a Result with an error, not an exception."""
    words = [token.upper() for _, token, _, _ in tokens(sql)]
    if words and words[0] not in READS:
        return Result(error=BLOCKED, blocked=True)
    start = time.perf_counter()
    try:
        with connect(url) as con:
            start = time.perf_counter()   # connecting isn't the query's fault
            # A named cursor stays in Postgres, so only the rows we fetch are sent.
            with con.cursor(name="explore") as cursor:
                cursor.execute(sql.strip().rstrip(";"))
                rows = cursor.fetchmany(MAX_ROWS + 1)
                columns = [c.name for c in cursor.description or []]
            seconds = time.perf_counter() - start
    except psycopg.Error as e:
        seconds = time.perf_counter() - start
        if isinstance(e, psycopg.errors.ReadOnlySqlTransaction) or (e.sqlstate and WRITES & set(words)):
            return Result(error=BLOCKED, blocked=True, seconds=seconds)
        if isinstance(e, psycopg.errors.QueryCanceled):
            return Result(error=f"Stopped after {MAX_SECONDS:g} seconds.", seconds=seconds)
        return Result(error=message(e), seconds=seconds)
    return Result(columns, [[to_json(v) for v in row] for row in rows[:MAX_ROWS]], len(rows) > MAX_ROWS, seconds)


# ---------------------------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------------------------

# Tables and views the user can read, oldest first. Not Postgres's own, not an extension's, and
# not the pieces of a partitioned table. A name gets its schema in front only if it needs it.
RELATIONS = """
SELECT c.oid::int8, c.relkind::text,
       CASE WHEN pg_table_is_visible(c.oid) THEN '' ELSE quote_ident(n.nspname) || '.' END || quote_ident(c.relname),
       CASE WHEN c.relkind IN ('v', 'm') THEN pg_get_viewdef(c.oid, true) END
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p', 'f', 'v', 'm') AND NOT c.relispartition
  AND n.nspname <> 'information_schema' AND n.nspname !~ '^pg_'
  AND has_schema_privilege(n.oid, 'USAGE') AND has_table_privilege(c.oid, 'SELECT')
  AND NOT EXISTS (SELECT 1 FROM pg_depend d
                  WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e')
ORDER BY c.oid
"""
# typcategory S: any kind of text.
COLUMNS = """
SELECT a.attrelid::int8, a.attnum::int4, quote_ident(a.attname), format_type(a.atttypid, a.atttypmod),
       a.attnotnull, t.typcategory = 'S',
       (SELECT array_agg(e.enumlabel::text ORDER BY e.enumsortorder) FROM pg_enum e WHERE e.enumtypid = a.atttypid)
FROM pg_attribute a
JOIN pg_type t ON t.oid = a.atttypid
WHERE a.attrelid = ANY(%s::oid[]) AND a.attnum > 0 AND NOT a.attisdropped
ORDER BY a.attrelid, a.attnum
"""
KEYS = """
SELECT conrelid::int8, contype::text, conkey::int4[], confrelid::int8, confkey::int4[]
FROM pg_constraint
WHERE contype IN ('p', 'f') AND conrelid = ANY(%s::oid[])
ORDER BY oid
"""


@dataclass
class Column:
    name: str                   # quoted if it needs it
    type: str
    not_null: bool
    is_text: bool
    enum_values: list[str] | None


def read_schema(url: str) -> str:
    """Every table and view as compact CREATE TABLE and CREATE VIEW text, in the same style as
    schema.py. Raises psycopg.Error if the database can't be read."""
    with connect(url) as con:
        relations = con.execute(RELATIONS).fetchall()
        oids = [oid for oid, *_ in relations]
        columns: dict[int, dict[int, Column]] = defaultdict(dict)
        for oid, number, *rest in con.execute(COLUMNS, [oids]):
            columns[oid][number] = Column(*rest)
        keys = con.execute(KEYS, [oids]).fetchall()

        names = {oid: name for oid, _, name, _ in relations}
        stop = time.perf_counter() + SAMPLE_SECONDS
        out = []
        for oid, kind, name, view in relations:
            if view is not None:
                listed = ", ".join(c.name for c in columns[oid].values())
                out.append(f"CREATE VIEW {name} ({listed}) AS\n{view.strip().rstrip(';')};")
                continue
            mine = [k[1:] for k in keys if k[0] == oid]
            no_examples = {number for _, numbers, _, _ in mine for number in numbers}   # keys: IDs, no meaning
            sampled = {n: c.name for n, c in columns[oid].items() if c.is_text and n not in no_examples}
            # Not from foreign tables: those are on another server.
            values = sample(con, name, sampled) if kind != "f" and time.perf_counter() < stop else {}
            out.append(render_table(name, columns[oid], mine, names, columns, values))
    return "\n".join(out)


def sample(con: psycopg.Connection, table: str, columns: dict[int, str]) -> dict[int, list[str]]:
    """A few example values for each column, from the table's first rows. {} if it can't be read."""
    if not columns:
        return {}
    # One character more than fits, so pick_examples can tell it's too long.
    selected = ", ".join(f"left({name}::text, {MAX_VALUE_LEN + 1})" for name in columns.values())
    try:
        with con.transaction():   # so that an error here doesn't end the whole transaction
            rows = con.execute(f"SELECT {selected} FROM {table} LIMIT {SAMPLE_ROWS}").fetchall()
    except psycopg.Error:
        return {}
    return {number: pick_examples(row[i] for row in rows) for i, number in enumerate(columns)}


def render_table(name: str, columns: dict[int, Column], keys: list[tuple], names: dict[int, str],
                 all_columns: dict[int, dict[int, Column]], values: dict[int, list[str]]) -> str:
    """One CREATE TABLE.

    keys     (kind, column numbers, table it points to, column numbers there); kind is "p" or "f"
    names    {table id: name}, to name the tables that keys point to
    values   {column number: example values}
    """
    primary = next((numbers for kind, numbers, _, _ in keys if kind == "p"), [])
    references, tail = {}, []
    if len(primary) > 1:
        tail.append((f"PRIMARY KEY ({', '.join(columns[n].name for n in primary)})", ""))
    for kind, numbers, target, target_numbers in keys:
        if kind != "f" or target not in names:   # a table the user can't read
            continue
        there = ", ".join(all_columns[target][n].name for n in target_numbers)
        if len(numbers) == 1:
            references[numbers[0]] = f"REFERENCES {names[target]}({there})"
        else:
            here = ", ".join(columns[n].name for n in numbers)
            tail.append((f"FOREIGN KEY ({here}) REFERENCES {names[target]} ({there})", ""))

    lines = []
    for number, c in columns.items():
        parts = [c.name, short_type(c.type)]
        if primary == [number]:
            parts.append("PRIMARY KEY")
        elif c.not_null and number not in primary:
            parts.append("NOT NULL")
        if number in references:
            parts.append(references[number])
        shown = c.enum_values[:MAX_ENUM_VALUES] if c.enum_values else values.get(number)
        lines.append((" ".join(parts), example_comment(shown) if shown else ""))
    return create_table(name, lines + tail)


def short_type(name: str) -> str:
    for long, short in SHORT_TYPES:
        name = name.replace(long, short)
    # timestamp(3) without time zone: the precision sits in the middle
    name = re.sub(r"(time|timestamp)\((\d)\) with time zone", r"\1tz(\2)", name)
    return re.sub(r"(time|timestamp)\((\d)\) without time zone", r"\1(\2)", name)


def main() -> None:
    try:
        with connect(os.environ.get(URL_VARIABLE, "")) as con:
            i = con.info
            print(json.dumps({"name": i.dbname, "server": f"{i.user}@{i.host}:{i.port}"}))
    except psycopg.Error as e:
        print(json.dumps({"error": message(e)}))


if __name__ == "__main__":
    main()
