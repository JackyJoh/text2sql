# Contract: `text2sql.detect.find_sql`

```python
from text2sql.detect import find_sql
found = find_sql(text: str, language: str)   # language in {"python", "typescript", "sql"}
```

Returns a `list`, in file order (ascending start position), of objects with:

| attribute | type | meaning |
|-----------|------|---------|
| `.sql`    | `str` | the statement text |
| `.start`  | `(line, character)` | 0-based, LSP style, `character` counts UTF-16 code units |
| `.end`    | `(line, character)` | same convention, exclusive |

`.start` / `.end` must be 2-sequences of ints (tuple preferred). One result per SQL statement (not per string).
Non-SQL strings and pieces produce no result. The function never raises, for any `text`, including
broken, half-typed, or garbage input (return `[]` or a partial list).

## Pipeline

1. **Chunks.** Find string literals.
   - `python`: every string literal except bytes literals (any prefix containing `b`/`B`: `b""`, `rb""`, `Rb""`, ...)
     which never produce results (a bytes literal is not text SQL). Prefixes `r`, `u`, `f`, `fr`/`rf` (any case) are fine.
     Triple-quoted strings are one chunk. Comments are never chunks.
   - `typescript`: `'...'`, `"..."`, and template literals `` `...` ``. Comments are never chunks.
   - `sql`: the whole `text` is one chunk (`text` is raw SQL, so quotes are SQL quotes).
2. **Split** each chunk into pieces on `;`. A `;` does not split when it is inside:
   - a single-quoted string `'...'` (`''` is an escaped quote),
   - a double-quoted identifier `"..."` (`""` is an escaped quote),
   - a line comment `-- ...` (to end of line) or a block comment `/* ... */` (block comments NEST, Postgres rule),
   - a Postgres dollar-quoted body `$$ ... $$` or `$tag$ ... $tag$` (tag starts with a letter or underscore; `$1` is a
     parameter, not a quote),
   - an interpolation (`{x}` in a Python f-string, `${x}` in a TS template literal).
3. **Check** each piece is SQL. Not specified beyond the cases in this suite. Comment-only, whitespace-only, and empty
   pieces are never SQL.
4. **Report** each SQL piece as one result.

Dialects: Postgres and SQLite.

## Interpolations

In Python f-strings (`{x}`, also with `!r`, `:fmt`, nested quotes) and TS template literals (`${x}`, arbitrarily nested)
the interpolation is a placeholder. `.sql` may contain ANY non-empty placeholder text in its place (the raw `{x}`, `?`,
`$1`, `x`, ...). The range still covers the raw source of the interpolation, i.e. the range is simply where the statement
sits in the file.

## Range convention (exact)

The range of a statement is the span of the *piece's source text in the file* from the first character that is neither
whitespace nor part of a comment, to just after the last character that is neither whitespace nor part of a comment.

- Excludes: the terminating `;`, the string's quotes/backticks, string prefixes (`f`, `r`, ...), leading and trailing
  whitespace, leading comments and trailing comments of the piece.
- Includes: interior comments, interior whitespace and newlines, interpolations.
- `.sql` is that same text (so, for non-interpolated statements, `.sql` equals `text[start:end]` byte-for-byte except
  that tests compare it whitespace-normalized: runs of whitespace == one space, stripped).
- Lines are separated by `\n`, `\r\n`, or `\r` (LSP). `\r\n` counts as one line break.
- `character` counts UTF-16 code units: a character outside the BMP (emoji, etc.) counts as 2, BMP characters (e, u-umlaut,
  CJK) as 1, a tab as 1.
- Example: in `cur.execute("SELECT 1 FROM t;")` the result is `start=(0,13)`, `end=(0,28)`, `sql="SELECT 1 FROM t"`.
- Python escape sequences (`\n`, `\"` inside a normal string) are NOT exercised by this suite; do not worry about them.

## Other decisions (the tests assume these)

- Statements that span several string literals via implicit concatenation (`"SELECT a " "FROM t"`) are ONE result with
  `.sql == "SELECT a FROM t"` (whitespace-normalized). Its range is not tested (`should` tier).
- A SQL string nested in an interpolation of another string is not reported separately.
- Prose that merely mentions SQL keywords is not SQL. The `must` tier has only unambiguous prose (`"Select an option"`,
  `"select all"`, `"Update your profile"`, `"Delete"`, `"from"`, URLs, empty strings, docstrings without a query shape,
  anything in comments). The `should` tier has the harder prose (`"Select an item from the list"`).

## Tiers

- `must`: unambiguous behaviour given the contract above. A correct implementation passes all of them.
- `should`: judgment calls (what counts as SQL: `SELECT 1`, `PRAGMA`, `CREATE TABLE`, `?`/`%s`/`:name`/`$1` placeholders,
  lowercase, `BEGIN ... END` trigger bodies, `sql` tags, `language=sql` markers, hard prose). Each has its reasoning in
  `cases.py`. Failing some of these is acceptable; they are scored separately.
