"""Lay a query out over several lines, so it's easy to read. The model often writes one long line.

    SELECT name, country FROM customers WHERE country = 'US' AND id > 5;

    SELECT name,
           country
    FROM customers
    WHERE country = 'US'
      AND id > 5;

Only spaces and line breaks change, never the SQL itself.
"""
from __future__ import annotations

from text2sql.tidy import LEADING_WORDS, SET_WORDS, starts_clause, tokens

LIST = " " * len("SELECT ")   # lines up what's selected
CONDITION = "  "              # before AND and OR
MARGIN = "  "                 # one level of subquery


def lay_out(sql: str) -> str:
    """sql with a line for each clause, selected column and condition. Left alone if it already
    has line breaks, which also covers every query with a "--" comment."""
    sql = sql.strip()
    if "\n" in sql:
        return sql
    parts = list(tokens(sql))
    words = [token.upper() if kind == "word" else token for kind, token, _, _ in parts]

    breaks: dict[int, str] = {}   # token number -> what goes in front of it instead of a space
    # For each "(" still open, and for the query itself: is it a query, which clause are we in,
    # how deep is it, and is a CASE or BETWEEN open (their AND isn't a new condition).
    levels = [Level(True, 0)]
    for i, word in enumerate(words):
        level = levels[-1]
        previous = words[i - 1] if i else ""
        margin = "\n" + MARGIN * level.depth
        if word == "(":
            is_query = words[i + 1:i + 2] in (["SELECT"], ["WITH"])
            levels.append(Level(is_query, level.depth + is_query))
            if is_query:
                breaks[i + 1] = "\n" + MARGIN * (level.depth + 1)
        elif word == ")" and len(levels) > 1:
            levels.pop()
            if level.is_query:
                breaks[i] = "\n" + MARGIN * levels[-1].depth
        elif not level.is_query or previous == ".":
            pass
        elif word in SET_WORDS:
            breaks[i] = margin
        elif starts_clause(word, previous):
            level.clause, level.between = word, False
            first = i
            if word != "SELECT":   # LEFT JOIN breaks before LEFT
                while first and words[first - 1] in LEADING_WORDS.get(word, ()):
                    first -= 1
            if first and first not in breaks:
                breaks[first] = margin
        elif word == "CASE":
            level.cases += 1
        elif word == "END":
            level.cases = max(0, level.cases - 1)
        elif word == "BETWEEN":
            level.between = True
        elif word == "AND" and level.between:
            level.between = False
        elif word in ("AND", "OR") and not level.cases and level.clause in ("WHERE", "HAVING"):
            breaks[i] = margin + CONDITION
        elif previous == "," and level.clause == "SELECT" and not level.cases:
            breaks[i] = margin + LIST

    out = ""
    for i, (_, token, start, _) in enumerate(parts):
        space = sql[parts[i - 1][3]:start] if i else ""
        out += breaks.get(i, space) + token
    return out


class Level:
    def __init__(self, is_query: bool, depth: int) -> None:
        self.is_query = is_query
        self.depth = depth
        self.clause = ""
        self.cases = 0
        self.between = False
