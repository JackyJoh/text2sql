"""What goes into one prompt.

A prompt is a fake code repo with one gap in it. The model fills the gap. All three tasks use
the same shape; only where the gap sits changes:

    NL->SQL   prefix = "-- top 5 customers by revenue\n", suffix = ""   (gap: the SQL)
    autofill  prefix = text before the cursor, suffix = text after it   (gap: the missing piece)
    explain   prefix = "-- ", suffix = "\nSELECT ...;\n"                 (gap: the English)

See text2sql-model/docs/wrapper_design.md, sections 2 and 3.1.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class File:
    """One context file shown to the model, such as a lockfile query.

    text has no trailing newline; build() adds the line breaks.
    """
    path: str   # e.g. "sql.lock/revenue_by_country.sql"
    text: str   # the file's contents


@dataclass
class PromptInput:
    repo_name: str              # e.g. "shop"; any short name works
    dialect: str                # "postgres" or "sqlite"
    schema_ddl: str             # CREATE TABLE statements, already compact; no trailing newline
    current_path: str           # the file the gap is in, e.g. "query.sql" or "app/reports.py"
    prefix: str                 # text before the gap
    suffix: str                 # text after the gap ("" when nothing follows)
    repo_queries: list[File] = field(default_factory=list)  # similar queries, most similar first
    hints: list[str] = field(default_factory=list)           # lines like "-- note: ..."; no newlines
