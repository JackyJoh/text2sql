"""Explain SQL: one query in, one English sentence (sometimes two) out.

The query goes below an empty comment, and the model fills in the comment:

    query.sql
    -- ▮                                    <- the model writes here
    SELECT name FROM customers WHERE country = 'DE';

Settings match the explain eval (text2sql-model/src/zeroshot/test5_explain.py), so results here
match what was measured: stop at the end of the comment line, at most 96 new tokens.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from functools import lru_cache

from text2sql.build import build
from text2sql.config import ModelConfig
from text2sql.inputs import PromptInput
from text2sql.model import DEFAULT_URL, Completion, call_model, count_tokens
from text2sql.select_tables import (PromptTooLong, SupportsSimilarity, Table, fit_tables, named_tables,
                                    rank_tables)

MAX_ANSWER_TOKENS = 96   # eval's EXPLAIN_MAX_NEW; answers are usually 20-40 tokens


@lru_cache(maxsize=None)   # thread-safe; holds one number per table, so it needs no size limit
def count_table_tokens(text: str, url: str) -> int:
    """Tokens one table takes up in the prompt, with the line break after it."""
    return count_tokens(text + "\n", url=url)


def explain(sql: str, schema_ddl: str, current_path: str, dialect: str, config: ModelConfig,
            url: str = DEFAULT_URL, on_text: Callable[[str], None] | None = None,
            tables: Sequence[Table] = ()) -> Completion:
    """Return the model's description of sql (.text), with its token count and speed.

    schema_ddl    the whole schema as CREATE TABLE and CREATE VIEW text; used as it is if it fits
    current_path  the file the query is in, e.g. "app/reports.py"; also used as the repo name
    dialect       "postgres" or "sqlite"
    on_text       if given, called with the description so far as the model writes it
    tables        read_tables(schema_ddl), to pick from if the whole schema doesn't fit

    Raises PromptTooLong if the prompt is longer than config.context - MAX_ANSWER_TOKENS, even
    with only the tables the query names.
    """
    t = config.tokens
    query = sql.strip().rstrip(";").rstrip()   # one ";" at the end, as in eval

    def prompt_with(schema: str) -> str:
        p = PromptInput(repo_name=current_path, dialect=dialect, schema_ddl=schema,
                        current_path=current_path, prefix="-- ", suffix=f"\n{query};\n")
        return build(p, t)

    prompt = fit_prompt(prompt_with, schema_ddl, query, config, MAX_ANSWER_TOKENS, url, tables)
    partial = (lambda text: on_text(text.strip())) if on_text else None
    out = call_model(prompt, max_tokens=MAX_ANSWER_TOKENS, stop=["\n", t.file_sep], url=url,
                     on_text=partial)
    return replace(out, text=out.text.strip())


def fit_prompt(prompt_with: Callable[[str], str], schema_ddl: str, sql: str, config: ModelConfig,
               answer_tokens: int, url: str, tables: Sequence[Table] = (), text: str = "",
               embedder: SupportsSimilarity | None = None) -> str:
    """The finished prompt: with the whole schema if it fits, else with the tables sql needs most.
    Autocomplete and Explore use this too.

    prompt_with    schema text -> the whole prompt
    answer_tokens  room to leave for the answer
    text           more to rank tables by, such as the code around the query, or the question
    embedder       if given, also rank tables by meaning, from text

    Raises PromptTooLong if it can't fit.
    """
    limit = config.context - answer_tokens
    prompt = prompt_with(schema_ddl)
    n = count_tokens(prompt, url=url)
    if n > limit and tables:
        prompt, n = fit_tables(rank_tables(tables, sql=sql, text=text, embedder=embedder),
                               named_tables(tables, sql), limit,
                               build_prompt=prompt_with,
                               count_prompt=lambda text: count_tokens(text, url=url),
                               count_table=lambda text: count_table_tokens(text, url))
    if n > limit:
        raise PromptTooLong(f"prompt is {n} tokens; {config.name} allows {limit} "
                            f"({config.context} minus {answer_tokens} for the answer)")
    return prompt
