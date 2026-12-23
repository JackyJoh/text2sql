"""Explore: a question in English in, one SQL query out.

The question becomes a comment, and the model writes the query below it:

    query.sql
    -- top 5 customers by revenue
    ▮                                       <- the model writes here

The model was trained on exactly this (text2sql-model/src/examples/render.py): the same file name,
the question on one line, and nothing after it. This only writes the query; it doesn't run it.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from text2sql.build import build
from text2sql.config import ModelConfig
from text2sql.detect import parse, split_statements
from text2sql.explain import fit_prompt
from text2sql.inputs import PromptInput
from text2sql.layout import lay_out
from text2sql.model import DEFAULT_URL, call_model
from text2sql.select_tables import SupportsSimilarity, Table, singular
from text2sql.tidy import Names, unknown_names

MAX_ANSWER_TOKENS = 256   # the longest answer in training
FILE = "query.sql"        # the file name in training
REPO = "app"              # training used many names, so any short one works


@dataclass(frozen=True)
class Answer:
    sql: str             # one statement ending in ";", or "" if the model didn't write one
    problem: str         # what looks wrong with it, to show the user; "" if nothing does
    cut_off: bool        # the end is missing, so running it would answer something else
    tokens: int
    tok_per_sec: float


def ask(question: str, schema_ddl: str, dialect: str, config: ModelConfig, url: str = DEFAULT_URL,
        tables: Sequence[Table] = (), embedder: SupportsSimilarity | None = None,
        on_sql: Callable[[str], None] | None = None) -> Answer:
    """Return the query that answers question.

    embedder   if the whole schema doesn't fit, also pick tables by meaning, not just by words
    on_sql     if given, called with the query so far as the model writes it
    The rest is the same as for explain(). Raises PromptTooLong if it can't fit.
    """
    t = config.tokens
    question = " ".join(question.split())   # one line, or the rest would fall outside the comment
    if not question:
        raise ValueError("the question is empty")

    def prompt_with(schema: str) -> str:
        return build(PromptInput(repo_name=REPO, dialect=dialect, schema_ddl=schema,
                                 current_path=FILE, prefix=f"-- {question}\n", suffix=""), t)

    prompt = fit_prompt(prompt_with, schema_ddl, "", config, MAX_ANSWER_TOKENS, url, tables,
                        text=question, embedder=embedder)
    partial = (lambda text: on_sql(lay_out(first_statement(text)[0].removesuffix(";")))) if on_sql else None
    out = call_model(prompt, max_tokens=MAX_ANSWER_TOKENS, stop=[t.file_sep], url=url, on_text=partial)
    sql, finished = first_statement(out.text)
    cut_off = out.tokens >= MAX_ANSWER_TOKENS and not finished
    return Answer(lay_out(sql), find_problem(sql, cut_off, tables), cut_off, out.tokens, out.tok_per_sec)


def first_statement(text: str) -> tuple[str, bool]:
    """The first statement in text, ending in ";", and whether the model wrote that ";" itself."""
    spans = split_statements(text)
    if not spans:
        return "", False
    start, end = spans[0]
    return text[start:end] + ";", len(spans) > 1 or ";" in text[end:]


def find_problem(sql: str, cut_off: bool, tables: Sequence[Table]) -> str:
    """A sentence about what looks wrong, or "". Only the database can tell for sure."""
    if not sql:
        return "The model didn't write a query."
    if cut_off:
        return "The query was too long for the model to finish."
    tree = parse(sql)
    if tree is None:
        return "This doesn't look like valid SQL."
    if tables:
        names = Names()
        names.collect(tree)
        unknown = sorted(unknown_names(names, tables))
        if unknown:
            return f"Not in your schema: {', '.join(unknown)}."
    return ""


DATE_COLUMN = re.compile(r"(^|_)(date|time|datetime|timestamp|at)$")


def example_questions(tables: Sequence[Table]) -> list[str]:
    """Up to three questions to start with, from the table names: "how many customers",
    "orders per customer", "latest 5 orders"."""
    if not tables:
        return []
    def many(name: str) -> str:
        name = name.replace("_", " ")
        return name if name.endswith("s") else name + "s"

    questions = [f"how many {many(tables[0].name)}"]
    linked = [t for t in tables if t.references and t.references[0][1] != t.name]
    if linked:
        parent = singular(linked[0].references[0][1].replace("_", " "))
        questions.append(f"{many(linked[0].name)} per {parent}")
    dated = [t for t in [*linked, *tables] if any(DATE_COLUMN.search(c) for c in t.columns)]
    if dated:
        questions.append(f"latest 5 {many(dated[0].name)}")
    return questions
