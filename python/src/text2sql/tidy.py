"""Autocomplete's last step: shorten what the model wrote, and hide it if it's broken.

    tidy(query, "FROM customers WHERE id IN (SELECT ...", tables)  ->  "FROM customers"
    tidy(query, "FROM custmers", tables)                           ->  ""     (no such table)

1. Trim (one_clause). Past the next clause the model is guessing what the user wants, so only one
   clause is shown. Accepting it brings the next one.
2. Check (is_broken). The query, with the suggestion in it, has to parse, and every table and
   column the suggestion mentions has to be in the schema.

When the check can't be sure it lets the suggestion through: a wrong one costs the user a glance,
but hiding good ones makes the feature look dead.
"""
from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field

from text2sql.detect import PARAMETER, TOKEN, SqlAtCursor, end_of_block_comment, parse
from text2sql.select_tables import Table

# A clause starts at one of these words (same idea as text2sql-model/src/wrapper/fim.py, which cut
# the training examples), or at the leading words right before it: LEFT in "LEFT JOIN".
CLAUSE_WORDS = {"SELECT", "FROM", "WHERE", "GROUP", "HAVING", "ORDER", "LIMIT", "JOIN", "RETURNING"}
SET_WORDS = {"UNION", "INTERSECT", "EXCEPT"}
LEADING_WORDS = {
    "JOIN": {"NATURAL", "INNER", "LEFT", "RIGHT", "FULL", "CROSS", "OUTER"},
    "SELECT": SET_WORDS | {"ALL"},
}
# FROM doesn't start a clause after these: DELETE FROM t, a IS DISTINCT FROM b.
NOT_BEFORE_FROM = {"DELETE", "DISTINCT"}


def tidy(query: SqlAtCursor, text: str, tables: Sequence[Table], whole: bool = False,
         cut_off: bool = False) -> str:
    """The text to show for a suggestion, or "" to show nothing.

    text     what the model wrote
    whole    show all of it, not one clause (a comment above the query says what it should do)
    cut_off  the model ran out of tokens, so the end of text is missing
    """
    if query.before[-1:].isspace():
        text = text.lstrip(" ")   # the space is already there
    if query.quote in ('"', "'"):
        text = re.sub(r"\s*[\r\n]\s*", " ", text)   # a one-line string can't hold a line break

    # With text after the cursor the model fills exactly the gap, so a part of it wouldn't fit.
    if not whole and not query.after.strip():
        shorter = one_clause(query.masked_before, text)
        cut_off = cut_off and shorter == text
        text = shorter
    if not query.after.strip():
        text = text.rstrip()
    if cut_off or not text.strip() or is_broken(query, text, tables):
        return ""
    return escape(text, query.quote)


def escape(text: str, quote: str) -> str:
    """Keep the suggestion from ending the string it's in. "" if there's no simple way to."""
    if quote and quote in text:
        return text.replace(quote, "\\" + quote) if quote in ('"', "'") else ""
    return text


# ---------------------------------------------------------------------------------------------
# Trim
# ---------------------------------------------------------------------------------------------

def tokens(sql: str) -> Iterator[tuple[str, str, int, int]]:
    """(kind, text, start, end) for each token but spaces and comments. Uses detect.py's scanner."""
    pos = 0
    while pos < len(sql):
        m = TOKEN.match(sql, pos)
        kind, end = m.lastgroup, m.end()
        if kind == "block_comment":
            end = end_of_block_comment(sql, pos)
        elif kind == "dollar":
            closing = sql.find(m.group(), end)
            end = len(sql) if closing == -1 else closing + len(m.group())
        if kind not in ("space", "line_comment", "block_comment"):
            yield kind, sql[pos:end], pos, end
        pos = end


def one_clause(before: str, text: str) -> str:
    """The part of text up to where its second clause starts.

    before is needed to know where we are: in "SELECT na" + "me FROM t", text starts mid-word.
    """
    parens: list[bool] = []   # for each "(" still open: does a subquery start there?
    at_cursor: int | None = None   # how many were open at the cursor
    words: list[tuple[str, int]] = []   # the (word, start)s right before this token
    previous = ""
    for kind, token, start, _ in tokens(before + text):
        if at_cursor is None and start >= len(before):
            at_cursor = len(parens)
        word = token.upper() if kind == "word" else ""
        if previous == "(":
            parens[-1] = word in ("SELECT", "WITH")

        # In EXTRACT(YEAR FROM d) or OVER (ORDER BY x) these words don't start a clause.
        in_query = not parens or parens[-1]
        if at_cursor is not None and in_query and len(parens) <= at_cursor and starts_clause(word, previous):
            clause = start
            for leading, leading_start in reversed(words):
                if leading not in LEADING_WORDS.get(word, ()):
                    break
                clause = leading_start
            # The clause the suggestion itself starts with doesn't count.
            if clause > len(before) and text[:clause - len(before)].strip():
                return text[:clause - len(before)]

        if token == "(":
            parens.append(False)
        elif token == ")" and parens:
            parens.pop()
        words = [*words, (word, start)] if word else []
        previous = word or token
    return text


def starts_clause(word: str, previous: str) -> bool:
    if word == "FROM" and previous in NOT_BEFORE_FROM:
        return False
    return word in CLAUSE_WORDS


# ---------------------------------------------------------------------------------------------
# Check
# ---------------------------------------------------------------------------------------------

# These don't parse until they have their second half, so a failed parse says nothing about them.
NEEDS_MORE = {"WITH", "INSERT", "REPLACE", "UPDATE", "MERGE", "CREATE", "ALTER", "COPY", "GRANT", "REVOKE"}
# Names every table or query has without them being in the schema.
BUILT_IN = {"rowid", "oid", "ctid", "xmin", "excluded", "new", "old", "current_date", "current_time",
            "current_timestamp", "current_user", "localtime", "localtimestamp"}
PLACEHOLDER = re.compile(r"_x*|_p")   # {x} and %s, as detect.py masks them


def is_broken(query: SqlAtCursor, text: str, tables: Sequence[Table]) -> bool:
    """True if the query wouldn't work with the suggestion in it, because of the suggestion."""
    typed, after = query.masked_before, query.masked_after
    open_parens = open_after(typed)
    if open_parens is None:
        return False   # what the user typed is already unbalanced; not ours to judge
    open_now = open_after(typed + text)
    if open_now is None:
        return True    # closes one that was never opened
    if open_now > open_parens and open_after(typed + text + after) != 0:
        return True    # opens one and never closes it

    sql = typed + text + after
    sql += ")" * (open_after(sql) or 0)   # the user hasn't closed theirs yet
    tree = parse(PARAMETER.sub("_p", sql))
    if tree is None:
        first = typed.split(None, 1)[0].upper()
        # With text after the cursor, that text may be the unfinished part.
        return first not in NEEDS_MORE and not after.strip()
    if not tables:
        return False
    names = Names()
    names.collect(tree)
    mentioned = {token.strip('"`').lower() for kind, token, _, end in tokens(typed + text)
                 if end > len(typed) and kind in ("word", "quoted")}
    return any(name in mentioned for name in unknown_names(names, tables))


def open_after(sql: str) -> int | None:
    """How many "(" are still open at the end. None if there's a ")" too many."""
    depth = 0
    for _, token, _, _ in tokens(sql):
        if token == "(":
            depth += 1
        elif token == ")":
            depth -= 1
            if depth < 0:
                return None
    return depth


@dataclass
class Names:
    """The names one statement uses, from sqloxide's syntax tree, all lower case. Subqueries go in
    the same pile, so a name from the wrong subquery isn't noticed."""
    tables: list[tuple[str, str]] = field(default_factory=list)   # (table, its alias or own name)
    opaque: set[str] = field(default_factory=set)    # sources whose columns we don't know: CTEs, subqueries
    schemas: set[str] = field(default_factory=set)   # sales in sales.orders
    aliases: set[str] = field(default_factory=set)   # SELECT ... AS total
    columns: set[str] = field(default_factory=set)               # total
    qualified: set[tuple[str, str]] = field(default_factory=set)   # o.total
    missing_from: bool = False   # some SELECT has no FROM (yet), so its columns can be from any table

    def collect(self, node: object) -> None:
        if isinstance(node, list):
            for item in node:
                self.collect(item)
            return
        if not isinstance(node, dict):
            return
        for key, value in node.items():
            if key == "Select" and not value.get("from"):
                self.missing_from = True
            if key == "Table" and isinstance(value, dict) and "name" in value:
                self.add_table(value)
            elif key == "TableName":   # INSERT INTO this
                self.add_table({"name": value})
            elif key == "Derived" and isinstance(value, dict):
                self.opaque.add(alias_of(value) or "")
                self.collect(value.get("subquery"))
            elif key == "cte_tables":
                for cte in value:
                    self.opaque.add(alias_of(cte) or "")
                    self.collect(cte.get("query"))
            elif key == "ExprWithAlias":
                self.aliases.add(value["alias"]["value"].lower())
                self.collect(value["expr"])
            elif key == "Identifier" and isinstance(value, dict):
                self.columns.add(value["value"].lower())
            elif key == "CompoundIdentifier":
                parts = [part["value"].lower() for part in value]
                self.qualified.add((parts[-2], parts[-1]))
            elif key in ("name", "ColumnName"):
                pass   # a function's name, or the column being set
            else:
                self.collect(value)

    def add_table(self, table: dict) -> None:
        parts = [part["Identifier"]["value"].lower() for part in table["name"] if "Identifier" in part]
        alias = alias_of(table)
        if not parts or table.get("args") or len(parts) != len(table["name"]):
            self.opaque.add(alias or (parts[-1] if parts else ""))   # generate_series(1, 9) g
            return
        self.schemas.update(parts[:-1])
        self.tables.append((parts[-1], alias or parts[-1]))


def alias_of(node: dict) -> str | None:
    alias = node.get("alias")
    return alias["name"]["value"].lower() if alias else None


def unknown_names(names: Names, schema: Sequence[Table]) -> set[str]:
    """The tables and columns that aren't in the schema, or aren't in the tables the query uses."""
    known: dict[str, set[str] | None] = {}   # {table: its columns, or None if we can't tell}
    for t in schema:
        columns = set(t.columns) or None   # most views don't list theirs
        if t.name in known and (columns is None or known[t.name] is None):
            known[t.name] = None
        else:
            known[t.name] = (known.get(t.name) or set()) | (columns or set()) or None

    unknown: set[str] = set()
    sources: dict[str, set[str] | None] = {name: None for name in names.opaque}
    for table, alias in names.tables:
        if table in names.opaque or PLACEHOLDER.fullmatch(table) or is_system(table, names.schemas):
            sources[alias] = None
        elif table in known:
            sources[alias] = known[table]
        else:
            unknown.add(table)
            sources[alias] = None

    for source, column in names.qualified:
        if source in BUILT_IN or PLACEHOLDER.fullmatch(source) or PLACEHOLDER.fullmatch(column):
            continue
        if source not in sources:
            if sources and not names.missing_from:   # else its table may still come
                unknown.add(source)
        elif sources[source] is not None and column not in sources[source] | BUILT_IN:
            unknown.add(column)

    if any(columns is None for columns in sources.values()):
        return unknown            # a plain column could come from the source we can't see into
    visible = list(sources.values())
    if names.missing_from or not sources:   # any table's column will do
        visible += known.values()
    if any(columns is None for columns in visible):
        return unknown
    allowed = set().union(*visible) | names.aliases | BUILT_IN | set(sources)
    unknown.update(c for c in names.columns if c not in allowed and not PLACEHOLDER.fullmatch(c))
    return unknown


def is_system(table: str, schemas: set[str]) -> bool:
    """Postgres's and SQLite's own tables, which a schema file doesn't list."""
    return table.startswith(("pg_", "sqlite_")) or bool(schemas & {"information_schema", "pg_catalog"})
