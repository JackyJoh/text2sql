"""Render a PromptInput into the exact prompt string the model reads.

Format: text2sql-model/docs/wrapper_design.md, sections 2 and 3.1. Tests: tests/test_build.py.
"""
from __future__ import annotations

from text2sql.config import Tokens
from text2sql.inputs import PromptInput


def build(p: PromptInput, t: Tokens) -> str:
    """Return the prompt string for p, using the model's marker strings t.

    Layout with Qwen's markers, top to bottom (most stable first, so the schema part stays
    cached while typing). Another model's config swaps in its own markers:

        <|repo_name|>{repo_name}
        <|file_sep|>schema.sql
        -- dialect: {dialect}
        {schema_ddl}
        <|file_sep|>{path}            one per repo query, in the order given
        {text}
        <|file_sep|>hints.sql         only if there are hints
        {one hint per line}
        <|file_sep|>{current_path}
        <|fim_prefix|>{prefix}<|fim_suffix|>{suffix}<|fim_middle|>

    Every line above ends with "\\n" except the last one: the string ends right after
    <|fim_middle|>, because the model's answer starts there.

    No file is skipped except hints.sql when there are no hints, and repo queries when the
    list is empty.
    """
    prompt = ""
    prompt += f"{t.repo_name}{p.repo_name}\n"
    prompt += f"{t.file_sep}schema.sql\n"
    prompt += f"-- dialect: {p.dialect}\n"
    prompt += f"{p.schema_ddl}\n"
    for query in p.repo_queries:
        prompt += f"{t.file_sep}{query.path}\n"
        prompt += f"{query.text}\n"
    if p.hints:
        prompt += f"{t.file_sep}hints.sql\n"
        prompt += "\n".join(p.hints) + "\n"
    prompt += f"{t.file_sep}{p.current_path}\n"
    prompt += f"{t.fim_prefix}{p.prefix}{t.fim_suffix}{p.suffix}{t.fim_middle}"
    return prompt

