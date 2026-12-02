"""Explain SQL: one query in, one English sentence (sometimes two) out.

The query goes below an empty comment, and the model fills in the comment:

    query.sql
    -- ▮                                    <- the model writes here
    SELECT name FROM customers WHERE country = 'DE';

Settings match the explain eval (text2sql-model/src/zeroshot/test5_explain.py), so results here
match what was measured: stop at the end of the comment line, at most 96 new tokens.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from text2sql.build import build
from text2sql.config import ModelConfig
from text2sql.inputs import PromptInput
from text2sql.model import DEFAULT_URL, Completion, call_model, count_tokens

MAX_ANSWER_TOKENS = 96   # eval's EXPLAIN_MAX_NEW; answers are usually 20-40 tokens


class PromptTooLong(ValueError):
    """The prompt plus room for the answer doesn't fit in the model's context."""


def explain(sql: str, schema_ddl: str, current_path: str, dialect: str, config: ModelConfig,
            url: str = DEFAULT_URL, on_text: Callable[[str], None] | None = None) -> Completion:
    """Return the model's description of sql (.text), with its token count and speed.

    schema_ddl    the whole schema as compact CREATE TABLE text (all of it, for now)
    current_path  the file the query is in, e.g. "app/reports.py"; also used as the repo name
    dialect       "postgres" or "sqlite"
    on_text       if given, called with the description so far as the model writes it

    Raises PromptTooLong if the prompt is longer than config.context - MAX_ANSWER_TOKENS.
    """
    t = config.tokens
    query = sql.strip().rstrip(";").rstrip()   # one ";" at the end, as in eval
    p = PromptInput(repo_name=current_path, dialect=dialect, schema_ddl=schema_ddl,
                    current_path=current_path, prefix="-- ", suffix=f"\n{query};\n")
    prompt = build(p, t)

    limit = config.context - MAX_ANSWER_TOKENS
    n = count_tokens(prompt, url=url)
    if n > limit:
        raise PromptTooLong(f"prompt is {n} tokens; {config.name} allows {limit} "
                            f"({config.context} minus {MAX_ANSWER_TOKENS} for the answer)")

    partial = (lambda text: on_text(text.strip())) if on_text else None
    out = call_model(prompt, max_tokens=MAX_ANSWER_TOKENS, stop=["\n", t.file_sep], url=url,
                     on_text=partial)
    return replace(out, text=out.text.strip())
