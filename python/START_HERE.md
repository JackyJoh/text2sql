# Start here: python/

## Goal

This is the Python library, the core of the project. It takes what a developer is doing (a question in English, a half-typed query, or a query to explain), builds a prompt the model understands, asks the local model, tests the SQL on the database without changing any data, and hands back SQL or a sentence. Everything else, like the editor extension, is a thin layer on top of it.

## Use cases

**An app developer writes SQL from English.** In their code:

```python
from text2sql import sql

rows = conn.execute(sql("top 5 customers by revenue")).fetchall()
```

The first time this runs on their machine, the library asks the model for the query and saves the request and the SQL to a lockfile in their repo. They read the SQL, fix it if needed, and commit the lockfile. From then on, `sql()` returns the saved SQL, so production never runs the model and only runs queries a person has reviewed.

**An editor gives autocomplete and explain.** The user types in a .sql file or in a query string inside Python or TypeScript. The editor sends the text around the cursor to the library's LSP server, which builds the prompt, calls the model, tests the result, and sends back the suggestion. Highlighting a query shows what it does in one plain sentence.

LSP (Language Server Protocol) is the standard way editors talk to language tools. One server works in VS Code, JetBrains, Neovim, and any other editor that supports it, each with only a small plugin.

Names in these sketches aren't final.

## Requirements

- **Postgres and SQLite.**
- **Local model only.** The model runs on the user's machine through llama-server, a program from llama.cpp that loads the model file and answers requests over HTTP. Nothing is sent to the cloud. The model files aren't on Hugging Face yet, so get them from the project owner.
- **Schemas from a live connection or from DDL in the code,** turned into the compact format the model was trained on (see the prompt format in `devlog.md`).
- **Test before showing.** Every suggestion is tested on the database first, without changing any data, so broken SQL never reaches the user.
- **Read-only by default.** Generated SQL can't change data unless the developer allows it.
- **Prompts under 2,048 tokens,** the length both models were trained on.

## What exists and what's new

| Part | State |
|---|---|
| Prompt building (`PromptInput`, `build()`) | Exists in the model repo; copy it |
| Schema from SQLite | Exists; copy it |
| Model call (`call_model()`) | Exists; copy it |
| Schema from live Postgres, and from DDL in code | New |
| Starting llama-server with a model | New |
| Testing suggestions on the database | New |
| `sql()` and the lockfile | New |
| LSP server | New |

## Setup and first task

The first task is to bring the existing code over and get its tests passing.

1. **Create `pyproject.toml`.** Name `text2sql`, Python 3.12, and `requests` as the only dependency. It's what makes this folder an installable package.
2. **Copy the code.** From `text2sql-model/src/wrapper/` into `src/text2sql/`: `inputs.py`, `build.py`, `schema.py`, and `model.py`. Copy `tests/test_build.py` and `tests/test_model.py` into `tests/`. Leave `fim.py` behind, since it only makes training examples.
3. **Fix the imports.** The files import each other flat (`from inputs import PromptInput`), and `tests/conftest.py` patches `sys.path` to make that work. Switch to package imports (`from text2sql.inputs import PromptInput`) and drop the patch.
4. **Install and test.** From `python/`:

   ```
   py -3.12 -m venv .venv
   .venv/Scripts/python.exe -m pip install -e . pytest
   .venv/Scripts/python.exe -m pytest
   ```

   `-e` installs the package in place, so edits in `src/text2sql/` show up without reinstalling.

The layout when it's done:

```
python/
  pyproject.toml
  src/text2sql/        users write "import text2sql"
  tests/
```

The MVP and the prompt format are in `devlog.md` at the repo root.

Update this file as you build.
