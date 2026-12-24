"""Pick which tables go in the prompt when the whole schema doesn't fit.

A missing table ruins the answer; an extra one only costs space. So every table gets a place in
one ranking, and the prompt is filled from the top:

    SELECT * FROM orders        1. orders                   named in the SQL
                                2. customers, order_items   one foreign key away
                                3. everything else, by how well its words match

When no table is named yet (an Explore question, or autocomplete at "SELECT "), the best matches
stand in for step 1. Those two also match by meaning, with an embedder. Explain doesn't need to:
a finished query names its tables.

Views count as tables here. The tables a view reads from come right after it in step 2, but not
the other way around: naming orders doesn't bring in every view built on orders.

How a feature uses this file:

    tables = read_tables(ddl)                       # once, at startup
    required = named_tables(tables, sql)            # these must fit
    ranked = rank_tables(tables, sql=sql)                                     # Explain
    ranked = rank_tables(tables, sql=sql, text=nearby_code, embedder=e)       # autocomplete
    ranked = rank_tables(tables, text=question, embedder=e)                   # Explore
    prompt, n = fit_tables(ranked, required, ...)   # the finished prompt and its token count

Nothing here knows about LSP or VS Code.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from typing import Protocol

from text2sql.detect import TOKEN, end_of_block_comment, split_statements
from text2sql.schema import _RESERVED

# How many of the best matches stand in for "named in the SQL" when no table is named. My pick,
# not measured: enough for a typical join, few enough that their neighbors still matter.
BEST_MATCHES = 5

# BM25's usual settings. K1: how much repeating a word helps. B: how much long tables are marked down.
K1 = 1.2
B = 0.75

# Reciprocal rank fusion's usual constant. Larger = less gap between 1st place and 10th.
RRF_K = 60

# fill() stops early in two cases, to save requests to the server. Both numbers are my picks.
SMALLEST_TABLE = 10   # tokens; about a one-column table, so less room than this is useless
MAX_MISSES = 20       # this many tables in a row didn't fit; the rest rank even lower


class PromptTooLong(ValueError):
    """The prompt plus room for the answer doesn't fit in the model's context."""


class SupportsSimilarity(Protocol):
    """What rank_tables needs from an embedder: embed.Embedder, or a fake one in tests."""

    def similarities(self, question: str, texts: list[str]) -> list[float] | None:
        """One score per text, higher = closer. None if the embedder isn't available."""


Name = tuple[str, str]   # (schema, table), lower case; schema is "" when it isn't written


@dataclass(frozen=True)
class Table:
    """One CREATE TABLE or CREATE VIEW. Names are lower case and without quotes; text is as written."""
    position: int                 # 0 for the first table in the schema, 1 for the next, ...
    schema: str                   # "sales" in sales.orders, "" if not written
    name: str
    columns: tuple[str, ...]      # for a view: only the ones listed before AS, so often empty
    words: tuple[str, ...]        # words of the names and comments, for word matching
    text: str                     # what goes in the prompt
    references: tuple[Name, ...]  # tables its foreign keys point to
    reads_from: tuple[int, ...] = ()   # views only: positions of the tables and views in its SELECT


# ---------------------------------------------------------------------------------------------
# Reading SQL as tokens. No parser: half-typed SQL doesn't parse.
# ---------------------------------------------------------------------------------------------

# (kind, text). Kinds: "word" (orders, SELECT, 10), "name" (a quoted name, quotes removed),
# "string", "comment", "symbol" (one character).
Token = tuple[str, str]

BRACKETED = re.compile(r"\[([A-Za-z_][^\[\]\r\n]*)\]")   # SQLite also takes [order details]


def read_tokens(sql: str) -> Iterator[Token]:
    """Cut SQL into tokens, using the same scanner as detect.py."""
    pos = 0
    while pos < len(sql):
        bracketed = BRACKETED.match(sql, pos)
        if bracketed:
            yield "name", bracketed[1]
            pos = bracketed.end()
            continue

        m = TOKEN.match(sql, pos)
        kind, end = m.lastgroup, m.end()
        if kind == "block_comment":
            end = end_of_block_comment(sql, pos)
        elif kind == "dollar":   # $$ ... $$: a string
            closing = sql.find(m.group(), end)
            end = len(sql) if closing == -1 else closing + len(m.group())
        text = sql[pos:end]
        pos = end

        if kind in ("line_comment", "block_comment"):
            yield "comment", text
        elif kind in ("escape_string", "dollar") or text.startswith("'"):
            yield "string", text
        elif kind == "quoted":
            mark = text[0]       # " or `
            yield "name", text[1:].removesuffix(mark).replace(mark * 2, mark)
        elif kind == "word":
            yield "word", text
        elif kind != "space":
            yield "symbol", text


def keyword(tokens: list[Token], i: int) -> str:
    """The word or symbol at i in upper case. "" past either end, or for strings and quoted
    names, which are never keywords."""
    if 0 <= i < len(tokens) and tokens[i][0] in ("word", "symbol"):
        return tokens[i][1].upper()
    return ""


def skip(tokens: list[Token], i: int, words: set[str]) -> int:
    """The first index from i on whose token isn't one of words."""
    while keyword(tokens, i) in words:
        i += 1
    return i


def read_name(tokens: list[Token], i: int) -> tuple[list[str], int]:
    """The dotted name at i, in lower case, and the index after it:
    sales . "Orders"  ->  ["sales", "orders"]. An empty list if there's no name at i."""
    parts: list[str] = []
    while i < len(tokens) and tokens[i][0] in ("word", "name"):
        parts.append(tokens[i][1].lower())
        i += 1
        # Go on only if a dot and another name follow ("orders." may be half-typed).
        if keyword(tokens, i) != "." or i + 1 == len(tokens) or tokens[i + 1][0] not in ("word", "name"):
            break
        i += 1
    return parts, i


def as_table_name(parts: list[str]) -> Name:
    return (parts[-2] if len(parts) > 1 else "", parts[-1])


# ---------------------------------------------------------------------------------------------
# Reading the schema
# ---------------------------------------------------------------------------------------------

# The rows in a Postgres dump. They aren't SQL, and an apostrophe in one would confuse the splitter.
COPY_DATA = re.compile(r"^COPY [^;]* FROM stdin[^;]*;\n.*?^\\\.$", re.MULTILINE | re.DOTALL)

CREATE_OR_ALTER = re.compile(r"(CREATE|ALTER)\b", re.IGNORECASE)
# Words that can come between CREATE and TABLE or VIEW.
CREATE_KINDS = {"TEMP", "TEMPORARY", "UNLOGGED", "GLOBAL", "LOCAL",
                "OR", "REPLACE", "RECURSIVE", "MATERIALIZED"}
# Lines in a CREATE TABLE that start with one of these are rules, not columns.
CONSTRAINT_WORDS = {"PRIMARY", "FOREIGN", "UNIQUE", "CHECK", "CONSTRAINT", "EXCLUDE", "LIKE"}
# Keywords in a view's SELECT that _RESERVED doesn't have. Many are everyday English, so "who left
# in May?" would match every view with a LEFT JOIN. My pick, not a complete list.
SELECT_KEYWORDS = {"all", "asc", "between", "case", "cross", "desc", "distinct", "else", "end",
                   "except", "exists", "false", "full", "having", "in", "inner", "intersect",
                   "interval", "is", "left", "like", "offset", "outer", "over", "partition",
                   "recursive", "right", "then", "true", "union", "using", "when", "with"}


def read_tables(ddl: str) -> tuple[Table, ...]:
    """The tables and views in a schema, in order. Every other statement is left out, except this one:

        ALTER TABLE orders ADD FOREIGN KEY (customer_id) REFERENCES customers(id);

    Postgres dumps write foreign keys this way. It's added to the end of the table's text, as
    written, because otherwise the model couldn't see how the two tables join.
    """
    ddl = COPY_DATA.sub("", ddl)
    tables: list[Table] = []
    alters: list[tuple[Name, str, tuple[Name, ...]]] = []   # (table, statement, references)
    selects: dict[int, list[Token]] = {}                    # {a view's position: its SELECT}
    for start, end in split_statements(ddl):
        if not CREATE_OR_ALTER.match(ddl, start):
            continue   # don't tokenize a long INSERT for nothing
        text = ddl[start:end]
        all_tokens = list(read_tokens(text))
        tokens = [t for t in all_tokens if t[0] != "comment"]
        comments = [t[1] for t in all_tokens if t[0] == "comment"]

        i = skip(tokens, 1, CREATE_KINDS)
        kind = keyword(tokens, i)
        if kind not in ("TABLE", "VIEW"):
            continue
        i = skip(tokens, i + 1, {"IF", "NOT", "EXISTS", "ONLY"})
        parts, i = read_name(tokens, i)
        if not parts:
            continue
        schema, name = as_table_name(parts)
        references = read_references(tokens)

        if keyword(tokens, 0) == "CREATE":
            columns = read_columns(tokens, i)
            name_as_written = tokens[i - 1][1]   # still "OrderItems", which splits into two words
            select = read_select(tokens, i) if kind == "VIEW" else []
            if select:
                selects[len(tables)] = select
            words = split_words(" ".join([name_as_written, *columns, *comments, *select_names(select)]))
            tables.append(Table(position=len(tables), schema=schema, name=name,
                                columns=tuple(c.lower() for c in columns), words=tuple(words),
                                text=text + ";", references=references))
        elif references:
            alters.append(((schema, name), text + ";", references))

    by_name = group_by_name(tables)
    for owner, text, references in alters:   # last, so it doesn't matter which came first
        for found in find(by_name, owner):
            t = tables[found.position]       # found is out of date if this is its second ALTER
            tables[t.position] = replace(t, text=f"{t.text}\n{text}", references=t.references + references)
    for position, select in selects.items():   # also last: a view can come before its tables
        reads_from = tuple(t.position for t in tables_in_tokens(tables, select) if t.position != position)
        tables[position] = replace(tables[position], reads_from=reads_from)
    return tuple(tables)


def read_select(tokens: list[Token], i: int) -> list[Token]:
    """A view's SELECT: everything after the first AS from i on. Empty if there's no AS yet."""
    while i < len(tokens) and keyword(tokens, i) != "AS":
        i += 1
    return tokens[i + 1:]


def select_names(select: list[Token]) -> list[str]:
    """The names and strings in a view's SELECT, for word matching. Leaves out keywords, functions
    (a word before a "("), and single letters, which are nearly always aliases: orders o."""
    found = []
    for i, (kind, text) in enumerate(select):
        if kind == "symbol" or len(text) == 1:
            continue
        is_keyword = text.lower() in _RESERVED | SELECT_KEYWORDS or keyword(select, i + 1) == "("
        if kind == "word" and is_keyword:
            continue
        found.append(text)
    return found


def read_references(tokens: list[Token]) -> tuple[Name, ...]:
    """The table after each REFERENCES: inline, or after FOREIGN KEY (...)."""
    found = []
    for i in range(len(tokens)):
        if keyword(tokens, i) == "REFERENCES":
            parts, _ = read_name(tokens, i + 1)
            if parts:
                found.append(as_table_name(parts))
    return tuple(found)


def read_columns(tokens: list[Token], i: int) -> list[str]:
    """Column names, as written, from the "(" at i: the first word after it and after each comma."""
    if keyword(tokens, i) != "(":
        return []   # CREATE TABLE ... AS SELECT, or PARTITION OF
    columns = []
    depth = 0       # commas in numeric(10, 2) are at depth 2
    for j in range(i, len(tokens)):
        symbol = keyword(tokens, j)
        if symbol == "(":
            depth += 1
        elif symbol == ")":
            depth -= 1
            if depth == 0:
                break
        starts_item = depth == 1 and symbol in ("(", ",")
        if starts_item and j + 1 < len(tokens):
            kind, text = tokens[j + 1]
            if kind == "name" or (kind == "word" and text.upper() not in CONSTRAINT_WORDS):
                columns.append(text)
    return columns


def group_by_name(tables: Sequence[Table]) -> dict[str, list[Table]]:
    """{table name: the tables called that}. More than one if two schemas share a name."""
    groups: dict[str, list[Table]] = {}
    for t in tables:
        groups.setdefault(t.name, []).append(t)
    return groups


def find(by_name: dict[str, list[Table]], wanted: Name) -> list[Table]:
    """The tables a name can mean. Plain "orders" means orders in any schema; "sales.orders"
    means that one, or an orders whose CREATE TABLE doesn't say which schema it's in."""
    schema, name = wanted
    same_name = by_name.get(name, [])
    if not schema:
        return same_name
    return [t for t in same_name if t.schema == schema] or [t for t in same_name if not t.schema]


# ---------------------------------------------------------------------------------------------
# Step 1: tables named in the SQL
# ---------------------------------------------------------------------------------------------

# The name after one of these is a table.
TABLE_KEYWORDS = {"FROM", "JOIN", "INTO", "UPDATE", "TABLE", "ONLY", "COPY", "REFERENCES"}
# Schemas that SQL may write even when the CREATE TABLE doesn't: Postgres's and SQLite's defaults.
DEFAULT_SCHEMAS = {"public", "main"}


def named_tables(tables: Sequence[Table], sql: str) -> list[Table]:
    """Every table whose name is in sql, in schema order. Matches whole names, so it works on
    half-typed SQL. Strings and comments don't count.

    Better one table too many than one too few, so a column with the same name as a table does
    count: with a table called date, SELECT date FROM orders gives both."""
    return tables_in_tokens(tables, [t for t in read_tokens(sql) if t[0] != "comment"])


def tables_in_tokens(tables: Sequence[Table], tokens: list[Token]) -> list[Table]:
    """named_tables, for SQL that's already cut into tokens, without comments."""
    by_name = group_by_name(tables)
    schemas = DEFAULT_SCHEMAS | {t.schema for t in tables if t.schema}
    found: set[Table] = set()
    i = 0
    while i < len(tokens):
        parts, after = read_name(tokens, i)
        if not parts:
            i += 1
            continue
        found.update(tables_in_name(parts, tokens, i, after, by_name, schemas))
        i = after
    return sorted(found, key=lambda t: t.position)


def tables_in_name(parts: list[str], tokens: list[Token], start: int, after: int,
                   by_name: dict[str, list[Table]], schemas: set[str]) -> list[Table]:
    """The tables that one dotted name (tokens[start:after]) mentions."""
    before = keyword(tokens, start - 1)
    is_table_position = before in TABLE_KEYWORDS

    # sales.orders or sales.orders.total. In o.date, o isn't a schema, so date is a column.
    found = []
    for schema, name in zip(parts, parts[1:]):
        if schema in schemas:
            found += find(by_name, (schema, name))
    if is_table_position and len(parts) > 1:
        found += find(by_name, as_table_name(parts))   # a schema the DDL never mentions
    if found:
        return found

    # orders or orders.total. A name on its own isn't a table in these places:
    if len(parts) == 1 and not is_table_position:
        if before in ("AS", ":"):                      # AS orders, x::date, :orders
            return []
        if keyword(tokens, after) == "(" and before != "ON":   # date(x), but CREATE INDEX ON orders (x)
            return []
        if tokens[start][0] == "word" and parts[0] in _RESERVED:   # the "order" in ORDER BY
            return []
    return find(by_name, ("", parts[0]))


# ---------------------------------------------------------------------------------------------
# Ranking
# ---------------------------------------------------------------------------------------------

def rank_tables(tables: Sequence[Table], sql: str = "", text: str = "",
                embedder: SupportsSimilarity | None = None) -> list[Table]:
    """All the tables, most useful first.

    sql       the query, or the half-typed SQL before the cursor
    text      Explore: the question. Autocomplete: the code around the SQL
    embedder  Explore and autocomplete: also match text by meaning, not just by words
    """
    rankings = [rank_by_words(tables, sql_words(sql) + split_words(text))]
    if embedder is not None and text:
        rankings.append(rank_by_meaning(tables, text, embedder))
    scores = merge_rankings(rankings)
    by_score = sorted(tables, key=lambda t: -scores[t.position])   # a tie keeps schema order

    first = named_tables(tables, sql)
    if not first:
        first = [t for t in by_score[:BEST_MATCHES] if scores[t.position] > 0]
    near = neighbors(tables, first)

    rest = [t for t in by_score if t not in first and t not in near]
    return ([t for t in by_score if t in first] + [t for t in by_score if t in near] + rest)


def neighbors(tables: Sequence[Table], start: list[Table]) -> set[Table]:
    """Tables one foreign key away from start, in either direction, and the tables that the views
    in start read from. start itself is left out, so a table that references itself, or two that
    reference each other, don't come up twice."""
    by_name = group_by_name(tables)
    read_by_views = {position for t in start for position in t.reads_from}
    found = {t for t in tables if t.position in read_by_views}
    for t in tables:
        for reference in t.references:
            for target in find(by_name, reference):
                if t in start:
                    found.add(target)
                if target in start:
                    found.add(t)
    return found - set(start)


def split_words(text: str) -> list[str]:
    """"customerId", "customer_id" and "Customer IDs" all give ["customer", "id"]."""
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)   # customerId -> customer Id
    return [singular(word) for word in re.findall(r"[^\W_]+", text.lower())]


# Words where "ies" isn't a "y": movies -> movie, not movy.
_IES_TO_IE = ("movies", "cookies", "calories", "rookies", "zombies", "selfies", "hoodies", "brownies", "smoothies")
_NO_SINGULAR = ("series", "species")


def singular(word: str) -> str:
    """Rough on purpose ("status" -> "statu"). It only has to treat both sides the same, so that
    "customer" in a question matches a table called customers."""
    if word.endswith(_NO_SINGULAR):
        return word
    if len(word) > 4 and word.endswith("ies") and not word.endswith(_IES_TO_IE):
        return word[:-3] + "y"
    if len(word) > 2 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def sql_words(sql: str) -> list[str]:
    """The words in some SQL, without keywords: ORDER BY shouldn't match a table called orders."""
    words = []
    for kind, text in read_tokens(sql):
        if kind != "symbol" and not (kind == "word" and text.lower() in _RESERVED):
            words += split_words(text)
    return words


def rank_by_words(tables: Sequence[Table], clue: list[str]) -> list[Table]:
    """Tables that share a word with clue, best first, scored with BM25 (standard keyword search):
    a rare word counts for more than a common one, and a long table needs more matches."""
    if not tables:
        return []
    wanted = set(clue)
    counts = [Counter(t.words) for t in tables]
    average_length = sum(len(t.words) for t in tables) / len(tables)
    tables_with = {word: sum(word in c for c in counts) for word in wanted}

    scored = []
    for t, count in zip(tables, counts):
        score = 0.0
        for word in wanted:
            if word in count:
                n = tables_with[word]
                rarity = math.log(1 + (len(tables) - n + 0.5) / (n + 0.5))
                length_penalty = 1 - B + B * len(t.words) / average_length
                score += rarity * count[word] * (K1 + 1) / (count[word] + K1 * length_penalty)
        if score > 0:
            scored.append((score, t))
    scored.sort(key=lambda pair: -pair[0])
    return [t for _, t in scored]


def rank_by_meaning(tables: Sequence[Table], question: str, embedder: SupportsSimilarity) -> list[Table]:
    """All the tables, closest in meaning to the question first. Empty if the embedder isn't
    available, which leaves the ranking to word matching."""
    similarities = embedder.similarities(question, [embedding_text(t) for t in tables])
    if similarities is None:
        return []
    order = sorted(range(len(tables)), key=lambda i: -similarities[i])
    return [tables[i] for i in order]


def embedding_text(t: Table) -> str:
    """Names first: the embedder only reads the first 512 tokens, and they matter most. Most views
    don't list their columns, so then it's only the name."""
    names = f"{t.name}: {', '.join(t.columns)}" if t.columns else t.name
    return f"{names}\n{t.text}"


def merge_rankings(rankings: list[list[Table]]) -> Counter[int]:
    """{table position: score}, by reciprocal rank fusion: a table gets 1 / (60 + place) from each
    ranking it's in. Uses places, not scores, because BM25 scores and similarities aren't on the
    same scale. A table in no ranking scores 0."""
    scores: Counter[int] = Counter()
    for ranking in rankings:
        for place, t in enumerate(ranking, start=1):
            scores[t.position] += 1 / (RRF_K + place)
    return scores


# ---------------------------------------------------------------------------------------------
# Filling the prompt
# ---------------------------------------------------------------------------------------------

def fill(ranked: Sequence[Table], required: Sequence[Table], limit: int,
         count: Callable[[str], int]) -> list[Table]:
    """The required tables, then as many ranked ones as fit in limit tokens, in ranked order. One
    that's too big is skipped and the next is tried.

    count is an HTTP request, so it's only called for tables there may still be room for.

    Raises PromptTooLong if the required tables alone don't fit.
    """
    needed = sum(count(t.text) for t in required)
    if needed > limit:
        raise PromptTooLong(f"the tables in the query ({', '.join(t.name for t in required)}) need "
                            f"{needed} tokens, and there is room for {max(limit, 0)}")
    picked = list(required)
    room = limit - needed
    misses = 0
    for t in ranked:
        if room < SMALLEST_TABLE or misses == MAX_MISSES:
            break
        if t in required:
            continue
        size = count(t.text)
        if size <= room:
            picked.append(t)
            room -= size
            misses = 0
        else:
            misses += 1
    return picked


def fit_tables(ranked: Sequence[Table], required: Sequence[Table], limit: int,
               build_prompt: Callable[[str], str], count_prompt: Callable[[str], int],
               count_table: Callable[[str], int]) -> tuple[str, int]:
    """Fill a prompt with tables. Returns the prompt and its token count.

    limit         most tokens the whole prompt may have
    build_prompt  schema text -> the whole prompt
    count_prompt  tokens in a prompt
    count_table   tokens in one table's text; worth caching, since tables come back every time

    The count can still be over limit if there are no optional tables left to drop; the caller
    checks. Raises PromptTooLong if the required tables alone don't fit.
    """
    room = limit - count_prompt(build_prompt(""))
    picked = fill(ranked, required, room, count_table)
    while True:
        prompt = build_prompt(schema_text(picked))
        # Joined text can have a few more tokens than its parts, so count the real thing.
        n = count_prompt(prompt)
        if n <= limit or len(picked) == len(required):
            return prompt, n
        picked.pop()   # the lowest-ranked one; required tables are at the front


def schema_text(tables: Sequence[Table]) -> str:
    """The tables' text, back in the order the schema has them."""
    return "\n".join(t.text for t in sorted(tables, key=lambda t: t.position))
