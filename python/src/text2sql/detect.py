"""Find the SQL queries in a source file, so the editor can put an "Explain" lens above each.

    find_sql(text, language) -> [SqlQuery(sql, start, end), ...]   in file order

Autocomplete uses the same pieces to find the one query being typed (last section):

    sql_at(text, language, cursor) -> SqlAtCursor(before, after), or None

The work happens in three steps:

1. Find strings (find_chunks). A "chunk" is a piece of the file that might hold SQL: the inside
   of a Python string or a TypeScript string/template, or the whole of a .sql file. tree-sitter
   parses the code for us, and copes with half-typed code.
2. Split (split_statements). A small hand-written scanner cuts each chunk into statements at
   every ";" that isn't inside a quote, a comment, or a $$ body.
3. Check (check_statement). sqloxide, a SQL parser written in Rust, decides whether a piece of
   text really is SQL. A parse alone isn't proof ("Select an option" parses as
   SELECT an AS option), so a small guard (is_prose_select) throws out lookalikes.

Positions: LSP counts a position as (line, character), where "character" is in UTF-16 code
units (what JavaScript strings use). Python strings count code points, and tree-sitter counts
UTF-8 bytes. Positions converts between all three; nothing else in this file deals with it.

find_sql never raises: if something goes wrong part way, it returns what it found so far.
"""
from __future__ import annotations

import bisect
import re
from dataclasses import dataclass

import sqloxide
import tree_sitter
import tree_sitter_python
import tree_sitter_typescript

Position = tuple[int, int]   # (line, character): 0-based, character in UTF-16 code units


@dataclass(frozen=True)
class SqlQuery:
    """One SQL statement found in a file. The range covers the statement itself: no quotes,
    no trailing ";", and no whitespace or comments before or after it. end is exclusive."""
    sql: str
    start: Position
    end: Position


def find_sql(text: str, language: str) -> list[SqlQuery]:
    """All SQL statements in a file, in file order. language is "python", "typescript" or
    "sql". Never raises."""
    found: list[SqlQuery] = []
    try:
        positions = Positions(text)
        for chunk in find_chunks(text, language, positions):
            # One broken chunk shouldn't hide the queries in the others.
            try:
                found.extend(statements_in_chunk(chunk, positions))
            except Exception:
                continue
    except Exception:
        pass   # the contract is "never raises": return what we have
    return found


# ---------------------------------------------------------------------------------------------
# Positions: UTF-8 bytes (tree-sitter) <-> code points (Python) -> (line, UTF-16 character) (LSP)
# ---------------------------------------------------------------------------------------------

# A line ends at "\r\n", "\n" or a lone "\r", the same three the LSP spec counts.
LINE_BREAK = re.compile(r"\r\n|\r|\n")


class Positions:
    """Converts offsets in one text. Build it once per file; each lookup only looks at one line.

    Three ways to point into the same text:
      byte offset       index into text.encode("utf-8"): what tree-sitter gives
      code point index  index into the Python str: what text[i] uses
      (line, character) what LSP wants; character counts UTF-16 code units, so a character
                        outside the Basic Multilingual Plane (most emoji) counts as 2
    """

    def __init__(self, text: str):
        self.text = text
        # Where each line starts, as a code point index and as a byte offset.
        self.line_starts = [0]
        self.line_start_bytes = [0]
        for m in LINE_BREAK.finditer(text):
            line_start = m.end()
            previous = self.line_starts[-1]
            self.line_starts.append(line_start)
            self.line_start_bytes.append(self.line_start_bytes[-1] + utf8_length(text[previous:line_start]))
        # In a plain ASCII file every character is one byte, so bytes and code points agree.
        self.is_ascii = text.isascii()

    def index_from_byte(self, byte_offset: int) -> int:
        """UTF-8 byte offset -> code point index."""
        if self.is_ascii:
            return byte_offset
        line = bisect.bisect_right(self.line_start_bytes, byte_offset) - 1
        start = self.line_starts[line]
        end = self.line_starts[line + 1] if line + 1 < len(self.line_starts) else len(self.text)
        line_bytes = encode(self.text[start:end])
        # Decode the bytes before the offset; "ignore" drops a partial character if the offset
        # lands inside one (tree-sitter never does that, but never raise).
        before = line_bytes[:byte_offset - self.line_start_bytes[line]]
        return start + len(before.decode("utf-8", errors="ignore"))

    def position(self, index: int) -> Position:
        """Code point index -> (line, UTF-16 character)."""
        line = bisect.bisect_right(self.line_starts, index) - 1
        before = self.text[self.line_starts[line]:index]
        return (line, utf16_length(before))

    def index(self, position: Position) -> int:
        """(line, UTF-16 character) -> code point index. Past the end of a line or of the text
        gives the end of it."""
        line, character = position
        if line >= len(self.line_starts):
            return len(self.text)
        start = self.line_starts[line]
        end = self.line_starts[line + 1] if line + 1 < len(self.line_starts) else len(self.text)
        i = start
        while i < end and character > 0 and self.text[i] not in "\r\n":
            character -= utf16_length(self.text[i])
            i += 1
        return i


def encode(text: str) -> bytes:
    """UTF-8 bytes. surrogatepass so a stray half of a surrogate pair can't make us raise."""
    return text.encode("utf-8", errors="surrogatepass")


def utf8_length(text: str) -> int:
    return len(encode(text))


def utf16_length(text: str) -> int:
    """Characters above U+FFFF take two UTF-16 code units; every other character takes one."""
    return len(text) + sum(1 for c in text if ord(c) > 0xFFFF)


# ---------------------------------------------------------------------------------------------
# Step 1: find strings
# ---------------------------------------------------------------------------------------------

@dataclass
class Chunk:
    """A piece of the file that might hold SQL.

    text   the original text, exactly as in the file (this is what SqlQuery.sql shows)
    masked the same text, same length, with the parts SQL tools would trip over made neutral:
           interpolations become an identifier ("{x}" -> "_xx"), and backslash escapes become
           what they stand for ("\\n" -> two spaces, "\\'" -> " '"). Same length means an
           offset in one is the same offset in the other.
    start  code point index in the file where text begins
    file_index  only for joined strings ("SELECT a " "FROM t"), whose text isn't one piece of
           the file: file_index[i] is where text[i] sits in the file. None means text is one
           piece starting at start.
    """
    text: str
    masked: str
    start: int
    file_index: list[int] | None = None

    def file_start(self, i: int) -> int:
        """Where the character at text[i] sits in the file."""
        return self.start + i if self.file_index is None else self.file_index[i]

    def file_end(self, i: int) -> int:
        """Where a range ending (exclusive) at text[i] ends in the file."""
        return self.start + i if self.file_index is None else self.file_index[i - 1] + 1


# Parsers and queries are built once, on first use (building them takes a few milliseconds).
_tools: dict[str, tuple[tree_sitter.Parser, tree_sitter.QueryCursor]] = {}

# The tree-sitter node types that are strings in each language.
STRING_QUERIES = {
    "python": "[(string) (concatenated_string)] @s",
    "typescript": "[(string) (template_string)] @s",
}


def tree_sitter_tools(language: str) -> tuple[tree_sitter.Parser, tree_sitter.QueryCursor]:
    if language not in _tools:
        if language == "python":
            grammar = tree_sitter.Language(tree_sitter_python.language())
        else:
            grammar = tree_sitter.Language(tree_sitter_typescript.language_typescript())
        query = tree_sitter.Query(grammar, STRING_QUERIES[language])
        _tools[language] = (tree_sitter.Parser(grammar), tree_sitter.QueryCursor(query))
    return _tools[language]


def find_chunks(text: str, language: str, positions: Positions) -> list[Chunk]:
    """Every piece of the file that might hold SQL, in file order."""
    if language == "sql":
        return [Chunk(text=text, masked=text, start=0)]   # the whole file is SQL
    if language not in STRING_QUERIES:
        return []

    parser, strings = tree_sitter_tools(language)
    tree = parser.parse(encode(text))
    nodes = strings.captures(tree.root_node).get("s", [])
    nodes.sort(key=lambda n: n.start_byte)   # file order

    # Python joins strings written side by side: "SELECT a " "FROM t" is one string. Those come
    # as a concatenated_string node; its parts are captured too, so skip them on their own.
    joined = [n for n in nodes if n.type == "concatenated_string"]
    parts = {child.start_byte for n in joined for child in n.children if child.type == "string"}

    chunks = []
    for node in nodes:
        if node.type == "concatenated_string":
            chunk = joined_chunk(node, language, positions)
        elif node.start_byte in parts:
            continue
        else:
            chunk = chunk_from_string(node, language, positions)
        if chunk is not None:
            chunks.append(chunk)
    return chunks


def joined_chunk(node: tree_sitter.Node, language: str, positions: Positions) -> Chunk | None:
    """One chunk for strings written side by side, with file_index mapping each character back
    to where it is in the file. None if any part can't hold SQL (a bytes string, say)."""
    pieces = [chunk_from_string(child, language, positions)
              for child in node.children if child.type == "string"]
    if not pieces or any(p is None for p in pieces):
        return None
    file_index = [p.start + i for p in pieces for i in range(len(p.text))]
    return Chunk(text="".join(p.text for p in pieces), masked="".join(p.masked for p in pieces),
                 start=pieces[0].start, file_index=file_index)


# Child node types that open or close a string, per grammar. In Python the opening one includes
# the prefix: 'f"', 'rb"""', ...
OPENERS = {"string_start", '"', "'", "`"}
CLOSERS = {"string_end", '"', "'", "`"}
# Child node types that are code inside a string: Python's {x}, TypeScript's ${x}.
INTERPOLATIONS = {"interpolation", "template_substitution"}


def chunk_from_string(node: tree_sitter.Node, language: str, positions: Positions) -> Chunk | None:
    """The inside of one string literal, or None if it can't hold SQL."""
    children = node.children
    if not children or children[0].type not in OPENERS:
        return None
    opener = children[0]
    # Half-typed code can leave a string with no closing quote; then it runs to the node's end.
    closer = children[-1] if len(children) > 1 and children[-1].type in CLOSERS else None

    is_raw = False
    if language == "python":
        prefix = opener.text.decode("utf-8", errors="ignore").rstrip("'\"").lower()
        if "b" in prefix:
            return None          # bytes, not text: b"..." and rb"..."
        is_raw = "r" in prefix   # r"..." keeps backslashes as they are

    content_start = positions.index_from_byte(opener.end_byte)
    content_end = positions.index_from_byte(closer.start_byte if closer else node.end_byte)
    if content_end <= content_start:
        return None
    text = positions.text[content_start:content_end]

    # Mask interpolations: same length, so offsets still line up with text.
    masked = list(text)
    for child in children:
        if child.type in INTERPOLATIONS:
            a = positions.index_from_byte(child.start_byte) - content_start
            b = positions.index_from_byte(child.end_byte) - content_start
            masked[a:b] = list(placeholder_identifier(b - a))
    masked = "".join(masked)
    if language == "python":
        # Plain strings fill in {name} later with .format(): treat it like an interpolation.
        masked = FORMAT_FIELD.sub(lambda m: placeholder_identifier(len(m.group())), masked)
    if not is_raw:
        masked = BACKSLASH_ESCAPE.sub(unescape_same_length, masked)
    return Chunk(text=text, masked=masked, start=content_start)


def placeholder_identifier(length: int) -> str:
    """A SQL identifier of exactly this length: "_", "_x", "_xx", ... It parses wherever an
    interpolation usually goes (a value, a table name, a column list), and it has no quotes,
    semicolons or comment markers to confuse the splitter."""
    return "_" + "x" * (length - 1)


# A .format() field in a plain Python string: {x}, {0}, {name!r:>10}. No braces or line breaks
# inside, so JSON-ish text and {{ escapes are left alone.
FORMAT_FIELD = re.compile(r"\{[^{}\r\n]*\}")

# A backslash and the character after it (which may be a newline: a line continuation).
BACKSLASH_ESCAPE = re.compile(r"\\(.)", re.DOTALL)


def unescape_same_length(m: re.Match) -> str:
    """'\\n' -> '  ', '\\'' -> " '": what the escape stands for, padded to keep the length.
    So the splitter sees a real quote where the string has an escaped one."""
    c = m.group(1)
    if c in "ntr":
        return "  "
    return " " + c


# ---------------------------------------------------------------------------------------------
# Step 2: split a chunk into statements
# ---------------------------------------------------------------------------------------------

# One token of SQL, tried in order at the current position. Quoted text and line comments are
# matched whole; block comments and $$ bodies are found by hand, because they can't be done
# with one regular expression (block comments nest in Postgres; a $tag$ must find its twin).
TOKEN = re.compile(r"""
      (?P<space>   \s+ )
    | (?P<line_comment> --[^\r\n]* )
    | (?P<block_comment> /\* )
    | (?P<escape_string> [Ee]'(?:[^'\\]|\\.|'')*'? )   # Postgres E'it\'s': \' stays inside
    | (?P<quoted>  '(?:[^']|'')*'?        # 'it''s': a doubled quote stays inside; the closing
                 | "(?:[^"]|"")*"?        #   quote is optional so an unclosed one runs to the end
                 | `[^`]*`? )
    | (?P<dollar>  \$(?:[A-Za-z_]\w*)?\$ )   # $$ or $tag$ opens a Postgres dollar-quoted body
    | (?P<word>    \w+ )
    | (?P<semicolon> ; )
    | (?P<other>   . )
""", re.VERBOSE | re.DOTALL)


def split_statements(text: str) -> list[tuple[int, int]]:
    """Cut SQL text into statements. Returns (start, end) offsets, end exclusive, of each
    statement with its ";", surrounding whitespace, and leading/trailing comments left out.
    Comments in the middle stay in.

    One special case: a SQLite trigger, CREATE TRIGGER ... BEGIN ...; ...; END, has semicolons
    inside its body. It's one statement, so those don't split."""
    spans = []
    pos = 0
    first = None        # where the current statement's first real token starts
    last = None         # where its last real token ends
    words: list[str] = []   # its first few words, upper case, to spot CREATE TRIGGER
    in_trigger_body = False
    case_depth = 0      # CASE ... END inside a trigger body: that END doesn't close the body

    while pos < len(text):
        m = TOKEN.match(text, pos)
        kind = m.lastgroup
        end = m.end()

        if kind == "block_comment":
            end = end_of_block_comment(text, pos)
        elif kind == "dollar":
            closing = text.find(m.group(), end)   # the same $tag$ closes it
            end = len(text) if closing == -1 else closing + len(m.group())

        if kind in ("space", "line_comment", "block_comment"):
            pass   # not part of the statement unless something real follows
        elif kind == "semicolon" and not in_trigger_body:
            if first is not None:
                spans.append((first, last))
            first = last = None
            words = []
            case_depth = 0
        else:
            if first is None:
                first = pos
            last = end
            if kind == "word":
                word = m.group().upper()
                if len(words) < 4:
                    words.append(word)
                # BEGIN opens a trigger body; END closes it, unless it ends a CASE.
                if is_create_trigger(words):
                    if word == "BEGIN":
                        in_trigger_body = True
                    elif word == "CASE" and in_trigger_body:
                        case_depth += 1
                    elif word == "END" and in_trigger_body:
                        if case_depth > 0:
                            case_depth -= 1
                        else:
                            in_trigger_body = False
        pos = end

    if first is not None:   # the last statement needn't end with ";"
        spans.append((first, last))
    return spans


def end_of_block_comment(text: str, pos: int) -> int:
    """Where the /* comment starting at pos ends. Postgres lets them nest:
    /* a /* b */ still a comment */. An unclosed comment runs to the end of the text."""
    depth = 0
    while pos < len(text):
        if text.startswith("/*", pos):
            depth += 1
            pos += 2
        elif text.startswith("*/", pos):
            depth -= 1
            pos += 2
            if depth == 0:
                return pos
        else:
            pos += 1
    return len(text)


def is_create_trigger(words: list[str]) -> bool:
    """CREATE TRIGGER, CREATE TEMP TRIGGER, CREATE TEMPORARY TRIGGER."""
    return len(words) >= 2 and words[0] == "CREATE" and "TRIGGER" in words[1:3]


# ---------------------------------------------------------------------------------------------
# Step 3: check that a statement really is SQL
# ---------------------------------------------------------------------------------------------

# Statements we put a lens on must start with one of these words. Without this, ordinary
# strings like "begin", "end", "commit" or "show results" would get a lens, because each is a
# valid (useless to explain) SQL statement. It also saves parsing every string in the file.
SQL_FIRST_WORDS = {
    "SELECT", "WITH", "VALUES", "INSERT", "REPLACE", "UPDATE", "DELETE", "MERGE",
    "CREATE", "ALTER", "DROP", "TRUNCATE", "EXPLAIN", "PRAGMA", "COPY", "GRANT", "REVOKE",
}
FIRST_WORD = re.compile(r"\w+")

# Query parameters, which differ by database driver. Swapped for a neutral identifier before
# parsing, because not every dialect's parser accepts every style.
PARAMETER = re.compile(r"""
      %\(\w+\)s            # %(name)s   psycopg, named
    | %s                   # %s         psycopg
    | \?\d*                # ? and ?1   sqlite
    | (?<![:\w]):[A-Za-z_]\w*   # :name  sqlite, SQLAlchemy (but not the cast in x::int)
    | \$\d+                # $1         Postgres
""", re.VERBOSE)

# Tried in order; a statement is SQL if either accepts it.
DIALECTS = ("postgres", "sqlite")


def statements_in_chunk(chunk: Chunk, positions: Positions) -> list[SqlQuery]:
    found = []
    for a, b in split_statements(chunk.masked):
        if check_statement(chunk.masked[a:b]):
            found.append(SqlQuery(sql=chunk.text[a:b],
                                  start=positions.position(chunk.file_start(a)),
                                  end=positions.position(chunk.file_end(b))))
    return found


def check_statement(statement: str) -> bool:
    """True if this statement is SQL worth explaining."""
    first = FIRST_WORD.match(statement)
    if not first or first.group().upper() not in SQL_FIRST_WORDS:
        return False
    if has_english_words(statement):
        return False
    parsed = parse(PARAMETER.sub("_p", statement))
    return parsed is not None and not is_prose_select(parsed)


# English words that parse fine as table or column names but almost never are one: "Delete from
# your cart" is valid SQL (DELETE FROM your, with alias cart), and so is "Select an item from
# the list". Kept short on purpose: "a", "to", "for", "with" are real SQL keywords or common
# table aliases (FROM orders a), so they are not on it.
ENGLISH_WORDS = {"your", "my", "our", "their", "the", "these", "those", "his", "her"}
# String literals, quoted names, and comments (which are allowed to be English).
QUOTED_OR_COMMENT = re.compile(r"'(?:[^']|'')*'|\"[^\"]*\"|`[^`]*`|--[^\r\n]*|/\*.*?\*/", re.DOTALL)


def has_english_words(statement: str) -> bool:
    """The guard against English for every statement type (DELETE, UPDATE, INSERT, SELECT...):
    true if a word outside quotes and comments is one of ENGLISH_WORDS."""
    words = FIRST_WORD.findall(QUOTED_OR_COMMENT.sub(" ", statement))
    return any(word.lower() in ENGLISH_WORDS for word in words)


def parse(statement: str) -> dict | None:
    """sqloxide's syntax tree for one statement, or None if no dialect accepts it (or the text
    turns out to hold more than one statement)."""
    for dialect in DIALECTS:
        try:
            tree = sqloxide.parse_sql(statement, dialect=dialect)
        except Exception:   # sqloxide raises ValueError on a syntax error
            continue
        if len(tree) == 1:
            return tree[0]
    return None


def is_prose_select(statement: dict) -> bool:
    """The guard against English that happens to parse: "Select an option" is valid SQL
    (SELECT an AS option), and so is "Select all files" or "Select one".

    The rule: a SELECT with no FROM whose every column is a bare word (an unquoted name,
    optionally with an alias) is prose. Real queries without FROM select values instead:
    SELECT 1, SELECT now(), SELECT 'a' || 'b'. Swap this function out to change the rule."""
    if not isinstance(statement, dict):
        return False
    select =statement.get("Query", {}).get("body", {}).get("Select")
    if not select or select.get("from"):
        return False
    return all(is_bare_word(item) for item in select.get("projection", []))


def is_bare_word(item: dict) -> bool:
    """One column of a SELECT list: `name` or `name AS alias` / `name alias`."""
    if "UnnamedExpr" in item:
        expr = item["UnnamedExpr"]
    elif "ExprWithAlias" in item:
        expr = item["ExprWithAlias"]["expr"]
    else:
        return False   # *, t.*, ...
    identifier = expr.get("Identifier") if isinstance(expr, dict) else None
    return identifier is not None and identifier.get("quote_style") is None


# ---------------------------------------------------------------------------------------------
# Autocomplete: the query at the cursor
# ---------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class SqlAtCursor:
    """The query being typed, cut in two at the cursor. Text is as written in the file."""
    before: str   # "SELECT name FROM customers WHERE "
    after: str    # what the query already has after the cursor, often ""
    # The same places in the file, as code point indexes, for getting the code around the query:
    start: int    # where before starts
    cursor: int
    end: int      # where after ends
    # before and after with {x} and escapes made neutral (see Chunk.masked), for SQL tools:
    masked_before: str
    masked_after: str
    quote: str    # what closes the string it's in: ", ', """, ''' or `. "" in a .sql file


def sql_at(text: str, language: str, cursor: Position) -> SqlAtCursor | None:
    """The query the cursor is in, or None if it isn't in one.

    Half-typed SQL usually doesn't parse, so unlike find_sql this doesn't check that it does.
    The query only has to start with a SQL word and pass the guards against English. A string
    with no closing quote isn't found: tree-sitter doesn't see it as a string, and editors
    add the closing quote themselves.
    """
    positions = Positions(text)
    index = positions.index(cursor)
    chunk, at = None, None
    for c in find_chunks(text, language, positions):
        i = offset_in_chunk(c, index)
        if i is not None:
            chunk, at = c, i   # keep the last: a string inside an f-string's {} comes after it
    if chunk is None or in_interpolation(chunk, at):
        return None

    span = statement_at(chunk.masked, at, split_blank_lines=language == "sql")
    if span is None:
        return None
    start, end = span
    statement = chunk.masked[start:end]
    first = FIRST_WORD.match(statement)
    if not first or first.group().upper() not in SQL_FIRST_WORDS or at < start + first.end():
        return None
    # "Select an option": in code, a capitalized first word is English. SQL is SELECT or select.
    if language != "sql" and first.group().istitle():
        return None
    if has_english_words(statement):
        return None
    return SqlAtCursor(before=chunk.text[start:at], after=chunk.text[at:end],
                       start=chunk.file_start(start), cursor=index, end=max(chunk.file_end(end), index),
                       masked_before=chunk.masked[start:at], masked_after=chunk.masked[at:end],
                       quote="" if language == "sql" else closing_quote(text, chunk))


def closing_quote(text: str, chunk: Chunk) -> str:
    """What comes right after the chunk in the file."""
    end = chunk.file_end(len(chunk.text))
    return text[end:end + 3] if text[end:end + 3] in ('"""', "'''") else text[end:end + 1]


def offset_in_chunk(chunk: Chunk, index: int) -> int | None:
    """Where a place in the file is in chunk.text, or None if it's outside. Right before the
    closing quote counts as inside."""
    if chunk.file_index is None:
        i = index - chunk.start
        return i if 0 <= i <= len(chunk.text) else None
    i = bisect.bisect_left(chunk.file_index, index)
    if i < len(chunk.text) and chunk.file_index[i] == index:
        return i
    if i > 0 and chunk.file_index[i - 1] + 1 == index:   # right after a part's last character
        return i
    return None


def in_interpolation(chunk: Chunk, at: int) -> bool:
    """True inside {x} or ${x}: that's code, not SQL."""
    return any(m.start() < at < m.end() and chunk.text[m.start()] in "{$"
               for m in re.finditer(r"_x+", chunk.masked))


def statement_at(sql: str, at: int, split_blank_lines: bool) -> tuple[int, int] | None:
    """(start, end) of the statement the cursor is in. None if it's between statements or in a
    comment. end is at least the cursor, so the space in "WHERE " isn't lost."""
    spans = [span for span in split_statements(sql) if span[0] < at]
    if not spans:
        return None
    start, end = spans[-1]

    # Walk the tokens up to the cursor, to see if a ";" or a comment is in the way.
    pos = start
    while pos < at:
        m = TOKEN.match(sql, pos)
        kind, token_end = m.lastgroup, m.end()
        if kind == "block_comment":
            token_end = end_of_block_comment(sql, pos)
            if at < token_end:
                return None
        elif kind == "dollar":
            closing = sql.find(m.group(), token_end)
            token_end = len(sql) if closing == -1 else closing + len(m.group())
        elif kind == "line_comment" and at <= token_end:
            return None
        elif kind == "semicolon" and pos >= end:
            return None
        pos = token_end

    if split_blank_lines:
        start, end = cut_at_blank_lines(sql, start, end, at)
    return start, max(end, at)


# A blank line, then maybe comments, then a word that starts a query.
NEXT_QUERY = re.compile(r"""
    \r?\n [ \t]* \r?\n (?: \s | --[^\r\n]* )*
    (?= (?: SELECT | WITH | INSERT | UPDATE | DELETE | CREATE | ALTER | DROP ) \b )
""", re.VERBOSE | re.IGNORECASE)
# After these, a SELECT further down can still be the same query.
CONTINUES = re.compile(r"\s*(WITH|INSERT|CREATE|EXPLAIN)\b|.*\b(UNION|ALL|INTERSECT|EXCEPT|AS)\s*$",
                       re.IGNORECASE | re.DOTALL)


def cut_at_blank_lines(sql: str, start: int, end: int, at: int) -> tuple[int, int]:
    """In a .sql file, a query being typed has no ";" yet, so it would run into the next one:

        SELECT name FROM |

        SELECT country FROM customers;

    So a blank line followed by a new query ends it too, unless it's clearly one query (inside
    parentheses, after WITH, after UNION)."""
    for m in NEXT_QUERY.finditer(sql, start, end):
        so_far = sql[start:m.start()]
        if CONTINUES.match(so_far) or so_far.count("(") > so_far.count(")"):
            continue
        if m.end() < at:
            start = m.end()
        else:
            return start, m.start()
    return start, end
