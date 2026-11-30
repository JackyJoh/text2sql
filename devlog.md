# Devlog

The model work (data, training, eval, and the prompt code) lives in `text2sql-model`.

## The MVP

Three features run on one local model, for Postgres and SQLite.

- **Autocomplete.** You type `SELECT name FROM customers WHERE ` and the model suggests the rest of the clause. This works in .sql files and in SQL strings inside Python or TypeScript.
- **English to SQL.** You write `sql("top 5 customers by revenue")` in your code. The library generates the query once, you review it, and it's saved to a lockfile you commit. Production runs the saved SQL and never calls the model. Writes are off unless config allows them.
- **Explain SQL.** You highlight a query and get one sentence back, like "Number of distinct customers with a paid order in the last 30 days, per country, most buyers first." The same sentence is used to check a generated query against its request.

Every suggestion is checked against the database before it's shown. Schemas come from a database connection or from DDL in your code.

The model writes solid SQL but doesn't know your business. It doesn't know whether "sales" means units or dollars. It doesn't know which column is cost and which is price. That meaning has to reach it through the prompt, as a glossary, similar past queries, and the right parts of the schema. Building that context is the library's main job.

## The prompt format

Every task uses the same layout: a few files in a row, with a gap to fill in the last one. This is a full English to SQL prompt, exactly as the model sees it:

```
<|repo_name|>shop
<|file_sep|>schema.sql
-- dialect: postgres
CREATE TABLE customers (
  id bigint PRIMARY KEY,
  name text,
  country text -- e.g. 'US', 'DE'
);
<|file_sep|>queries/us_customers.sql
-- customers in the US
SELECT name FROM customers WHERE country = 'US';
<|file_sep|>query.sql
<|fim_prefix|>-- number of customers per country
<|fim_suffix|><|fim_middle|>
```

Top to bottom:

1. **`<|repo_name|>`**: any short name for the repo.
2. **`schema.sql`**: a dialect line, then the compact schema.
3. **Past queries** (optional, up to 3, most similar first): each is its own file, an English comment and then the SQL. Any file name works.
4. **The last file**: the task. `<|fim_prefix|>` is the text before the gap, `<|fim_suffix|>` is the text after it, and the model writes after `<|fim_middle|>`, stopping at `<|endoftext|>`.

Expected answer:

```sql
SELECT country, COUNT(*) AS customers
FROM customers
GROUP BY country;
```

The other two tasks keep everything above `query.sql` and change only the last file.

**Autocomplete.** The gap sits at the cursor, and the model writes only the missing characters:

```
<|file_sep|>query.sql
<|fim_prefix|>SELECT country, COUNT(*) FROM customers <|fim_suffix|>;
<|fim_middle|>
```

Answer: `GROUP BY country`

**Explain SQL.** The gap is a comment line above the query, and the model writes one sentence:

```
<|file_sep|>query.sql
<|fim_prefix|>-- <|fim_suffix|>
SELECT name FROM customers WHERE country = 'DE';
<|fim_middle|>
```

Answer: `Names of customers in Germany.`

In code, `build()` renders all of this from a `PromptInput` (`inputs.py`).

Things to know:

- **Schema first.** The schema is compact `CREATE TABLE` text, with keys inline and up to 3 example values in comments. It goes first because it rarely changes, so llama.cpp caches it and only re-reads the end of the prompt as you type.
- **Temperature 0.** The same prompt always gives the same answer.
- **Prompt length.** Both models were trained on prompts up to 2,048 tokens, so keep prompts under that.
- **400M markers.** The 400M's tokenizer has no gap tokens, so existing tokens stand in: `<|repo_name|>` → `<repo_name>`, `<|file_sep|>` → `<file_sep>`, `<|fim_prefix|>` → `<issue_start>`, `<|fim_suffix|>` → `<issue_comment>`, and `<|fim_middle|>` → `<issue_closed>`.
- **Serving.** llama-server (from llama.cpp) loads the GGUF, and the code sends it prompts over HTTP.

## Code to start from

In `text2sql-model/src/wrapper/`:

| File | What it does |
|---|---|
| `inputs.py` | `PromptInput`, everything that goes into one prompt |
| `build.py` | `build()`, which turns a `PromptInput` into the prompt string |
| `schema.py` | Renders a SQLite or Postgres schema in the compact format |
| `model.py` | `call_model()`, which sends a prompt to llama-server |

The full design is in `text2sql-model/docs/wrapper_design.md`.

## Next up

The repo splits into `python/`, the package (core, `sql("...")`, and the LSP server), and `vscode/`, the extension.

1. **Python package.** Move `src/wrapper/` over (`inputs`, `build`, `schema`, `model`) with its tests.
2. **`sql("...")` and the lockfile.**
3. **LSP server**, a thin layer on the package, so any editor can use it.
4. **VS Code extension**, a small client for the LSP server.
