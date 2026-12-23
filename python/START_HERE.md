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
- **Local model only.** The model runs on the user's machine through llama-server, a program from llama.cpp that loads the model file and answers requests over HTTP. Nothing is sent to the cloud. The model files are on Hugging Face (links in the root `README.md`).
- **Schemas from a live connection or from DDL in the code,** turned into the compact format the model was trained on (see the prompt format in `devlog.md`).
- **Test before showing.** Every suggestion is tested on the database first, without changing any data, so broken SQL never reaches the user.
- **Read-only by default.** Generated SQL can't change data unless the developer allows it.
- **Prompts under 2,048 tokens,** the length both models were trained on.

## What exists and what's new

| Part | State |
|---|---|
| Prompt building (`PromptInput`, `build()`), with each model's markers from `models.json` | Done |
| Model call (`call_model()`, `count_tokens()`), with optional streaming | Done |
| `explain()`: one query in, one sentence out | Done |
| LSP server with the `text2sql/explain` request | Done |
| Finding SQL in Python, TypeScript, and .sql files (`find_sql()`), and an Explain lens above each query | Done |
| Schema from a SQLite file or a `.sql` file | Done |
| Schema from live Postgres (`postgres.py`) | Done |
| Schema from DDL in code | New |
| Explore: `ask()` writes a query from a question, `run()` runs it read-only on SQLite or Postgres | Done |
| Starting llama-server (`serve.py`), used by the extension | Done; the extension's setup installs llama.cpp |
| Testing suggestions on the database | New |
| `sql()` and the lockfile | New |
| Autocomplete in the server: `complete()` and the `text2sql/complete` request | Done. Suggestions are cut to one clause and checked against the schema, not on the database |

## Setup

**1. The package.** From `python/`:

```
py -3.12 -m venv .venv
.venv/Scripts/python.exe -m pip install -e . pytest
.venv/Scripts/python.exe -m pytest
```

A venv is a private Python for this project. `-e` installs the package in place, so edits in `src/text2sql/` show up without reinstalling. The tests use a fake llama-server, so they need no model or GPU.

**2. llama-server.** Install llama.cpp from its GitHub releases page: the CUDA build for an NVIDIA GPU (unzip it together with the matching `cudart` zip), or `winget install ggml.llamacpp` for the Vulkan build. Download a model from the Hugging Face links in the root `README.md`, then start it:

```
llama-server -m path/to/qwen_lora-Q8_0.gguf -ngl 99 -c 2048 --port 8080
```

`-ngl 99` puts every layer on the GPU, `-c 2048` matches the length the models were trained on, and port 8080 is where the code looks by default. A `CUDA0` line in the log means it found the GPU. Leave it running.

**3. Try it.** In the venv's Python (`.venv/Scripts/python.exe`):

```python
from text2sql.config import load_model_config
from text2sql.explain import explain

qwen = load_model_config("qwen2.5-coder-3b-sql")
schema = open("../examples/shop/schema.sql").read()
explain("SELECT name FROM customers WHERE country = 'DE'", schema, "q.py", "postgres", qwen).text
```

Use `"cecil-400m-sql"` when llama-server is running the 400M. A config that doesn't match the loaded model gives garbage, because the two use different markers.

The LSP server is `python -m text2sql.lsp --schema ... --dialect ...`. It talks over stdin and stdout, so it isn't useful to run by hand; the VS Code extension starts it (see `vscode/text2sql/README.md`).

## Layout

```
python/
  pyproject.toml
  src/text2sql/
    inputs.py, build.py   the prompt: what goes in, and the exact text the model reads
    config.py, models.json   each model's markers and context length
    schema.py             SQLite schema in the compact format
    model.py              calls to llama-server
    serve.py              runs llama-server for the extension, and stops it when VS Code goes away
    explain.py            explain()
    complete.py           complete(): autocomplete at the cursor
    ask.py                ask(): a question in, a query out, for Explore
    layout.py             splits a one-line query over several lines
    run.py, postgres.py   run a query, read-only, on SQLite or Postgres; postgres.py also reads its schema
    tidy.py               shortens a suggestion to one clause, and hides it if it's broken
    detect.py             find_sql(): where the SQL is in a file (tree-sitter, a splitter, sqloxide);
                          sql_at(): the query at the cursor
    lsp.py                the LSP server: the explain, complete, and Explore requests, and the Explain lenses
  tests/                  fake_server.py stands in for llama-server
    detect_cases/         ~190 cases for find_sql(), written before the code; see its README.md
```

The MVP, the prompt format, and progress so far are in `devlog.md` at the repo root.

Update this file as you build.
