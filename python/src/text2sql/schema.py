"""Schema text for prompts: compact CREATE TABLE, one line per column, with example values.

    CREATE TABLE customers (
      id integer PRIMARY KEY,
      country text,  -- e.g. 'US', 'DE'
      plan_id integer NOT NULL REFERENCES plans(id)
    );

Built from SQLite's own metadata (PRAGMA), so every database renders the same way. Copied from
text2sql-model/src/wrapper/schema.py, which training and eval render through, so prompts here match
what the model was trained on. postgres_tables() reads the Postgres schema that text2sql-model's
src/postgres/convert.py writes; postgres.py reads a live database, in the same style.
"""
from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from functools import lru_cache

_SIMPLE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_RESERVED = {"order", "group", "select", "from", "where", "table", "index", "key", "values",
             "limit", "join", "on", "by", "as", "and", "or", "not", "null", "check", "default"}
MAX_VALUE_LEN = 30
N_VALUES = 3
SAMPLE_ROWS = 200


@lru_cache(maxsize=None)
def _needs_quotes(name: str) -> bool:
    """Spaces, symbols, or a word SQLite won't take as a name (to, transaction, ...)."""
    if not _SIMPLE.match(name) or name.lower() in _RESERVED:
        return True
    with closing(sqlite3.connect(":memory:")) as con:
        try:
            con.execute(f"CREATE TABLE {name} ({name} INT)")
            con.execute(f"SELECT {name}.{name} FROM {name}")
            return False
        except sqlite3.Error:
            return True


def always_quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def quote(name: str) -> str:
    """Quote an identifier only when it needs it."""
    return always_quote(name) if _needs_quotes(name) else name


def table_names(con: sqlite3.Connection) -> tuple[str, ...]:
    rows = con.execute("SELECT name FROM sqlite_master WHERE type='table' "
                       "AND name NOT LIKE 'sqlite_%' ORDER BY rowid").fetchall()
    return tuple(r[0] for r in rows)


def is_text(col_type: str) -> bool:
    t = col_type.upper()
    return t == "" or any(k in t for k in ("CHAR", "TEXT", "CLOB"))


def examples(con: sqlite3.Connection, table: str, column: str) -> list[str]:
    """Up to N_VALUES distinct short values from the first SAMPLE_ROWS non-null rows."""
    rows = con.execute(f"SELECT {always_quote(column)} FROM {always_quote(table)} "
                       f"WHERE {always_quote(column)} IS NOT NULL LIMIT {SAMPLE_ROWS}").fetchall()
    return pick_examples(v for (v,) in rows)


def pick_examples(values: Iterable[object]) -> list[str]:
    out: list[str] = []
    for v in values:
        if not isinstance(v, str):
            continue
        v = v.strip()
        if not v or len(v) > MAX_VALUE_LEN or "\n" in v or v.isdigit() or v in out:
            continue  # numbers stored as text are codes; they add tokens, not meaning
        out.append(v)
        if len(out) == N_VALUES:
            break
    return out


def example_comment(values: list[str]) -> str:
    return "  -- e.g. " + ", ".join("'" + v.replace("'", "''") + "'" for v in values)


def create_table(name: str, lines: list[tuple[str, str]]) -> str:
    """lines are (definition, trailing comment or ""); the comma goes before the comment."""
    body = [f"  {text}{'' if i == len(lines) - 1 else ','}{comment}" for i, (text, comment) in enumerate(lines)]
    return f"CREATE TABLE {name} (\n" + "\n".join(body) + "\n);"


# --- SQLite ------------------------------------------------------------------

def sqlite_table(con: sqlite3.Connection, table: str, values: bool) -> str:
    cols = con.execute(f"PRAGMA table_info({always_quote(table)})").fetchall()
    fks = con.execute(f"PRAGMA foreign_key_list({always_quote(table)})").fetchall()
    refs = {fk[3]: (fk[2], fk[4]) for fk in fks}  # from column -> (table, to column)
    pk_cols = [c[1] for c in sorted(cols, key=lambda c: c[5]) if c[5] > 0]
    lines = []
    for _, name, col_type, notnull, _, pk in cols:
        parts = [quote(name), col_type.lower() or "text"]
        if pk and len(pk_cols) == 1:
            parts.append("PRIMARY KEY")
        if notnull and not pk:
            parts.append("NOT NULL")
        if name in refs:
            ref_table, ref_col = refs[name]
            parts.append(f"REFERENCES {quote(ref_table)}({quote(ref_col or name)})")
        comment = ""
        if values and is_text(col_type) and not pk and name not in refs:  # keys: IDs, no meaning
            ex = examples(con, table, name)
            comment = example_comment(ex) if ex else ""
        lines.append((" ".join(parts), comment))
    if len(pk_cols) > 1:
        lines.append((f"PRIMARY KEY ({', '.join(quote(c) for c in pk_cols)})", ""))
    return create_table(quote(table), lines)


def sqlite_tables(con: sqlite3.Connection, values: bool) -> dict[str, str]:
    """{table name in lower case: its CREATE TABLE}, in creation order."""
    return {t.lower(): sqlite_table(con, t, values) for t in table_names(con)}


def sqlite_views(con: sqlite3.Connection) -> list[str]:
    """Each view's CREATE VIEW as its author wrote it, in creation order. Not in text2sql-model."""
    rows = con.execute("SELECT sql FROM sqlite_master WHERE type='view' ORDER BY rowid").fetchall()
    views = []
    for (sql,) in rows:
        # SQLite keeps a comment at the end, and a ";" on the same line would be part of it.
        ends_in_comment = "--" in sql.rsplit("\n", 1)[-1]
        views.append(sql + ("\n;" if ends_in_comment else ";"))
    return views


# --- Postgres ----------------------------------------------------------------

_IDENT = r'"(?:[^"]|"")*"|[a-z_][a-z0-9_]*'
_TABLE = re.compile(rf"CREATE TABLE ({_IDENT}) \(\n(.*?)\n\);", re.S)
_COLUMN = re.compile(rf"({_IDENT}) (.+?)( NOT NULL)?")
_FK = re.compile(rf"FOREIGN KEY \(({_IDENT})\) REFERENCES ({_IDENT}) \(({_IDENT})\)")


def _plain(ident: str) -> str:
    return ident[1:-1].replace('""', '"') if ident.startswith('"') else ident


def _idents(text: str) -> list[str]:
    return re.findall(_IDENT, text)


def postgres_tables(schema: str, con: sqlite3.Connection, values: bool) -> dict[str, str]:
    """The same compact style from convert.py's Postgres schema. con is the SQLite database it was
    made from, for the example values."""
    real = {t.lower(): t for t in table_names(con)}
    out = {}
    for m in _TABLE.finditer(schema):
        table, body = m[1], [line.removesuffix(",") for line in m[2].split("\n")]
        body = [line.removeprefix("  ") for line in body]
        pk: list[str] = []
        refs: dict[str, tuple[str, str]] = {}
        tail = []
        for line in body:
            if line.startswith("PRIMARY KEY ("):
                pk = _idents(line[len("PRIMARY KEY ("):-1])
            elif line.startswith("FOREIGN KEY ("):
                fk = _FK.fullmatch(line)
                if fk:
                    refs[fk[1]] = (fk[2], fk[3])
                else:
                    tail.append((line, ""))      # several columns: keep it as its own line
        source = real.get(_plain(table).lower())
        names = {c[1].lower(): c[1] for c in con.execute(f"PRAGMA table_info({always_quote(source)})")} if source else {}
        lines = []
        for line in body:
            if line.startswith(("PRIMARY KEY (", "FOREIGN KEY (", "UNIQUE (")):
                continue
            name, typ, not_null = _COLUMN.fullmatch(line).groups()
            parts = [name, typ.lower()]
            if pk == [name]:
                parts.append("PRIMARY KEY")
            elif not_null and name not in pk:
                parts.append("NOT NULL")
            if name in refs:
                parts.append(f"REFERENCES {refs[name][0]}({refs[name][1]})")
            comment = ""
            column = names.get(_plain(name).lower())
            if values and is_text(typ) and name not in pk and name not in refs and column:
                ex = examples(con, source, column)
                comment = example_comment(ex) if ex else ""
            lines.append((" ".join(parts), comment))
        if len(pk) > 1:
            lines.append((f"PRIMARY KEY ({', '.join(pk)})", ""))
        out[_plain(table).lower()] = create_table(table, lines + tail)
    return out
