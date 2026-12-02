# Devlog

The model work (data, training, eval, and the prompt code) lives in `text2sql-model`.

## The MVP

Three features run on one local model, for Postgres and SQLite.

- **Autocomplete.** You type `SELECT name FROM customers WHERE ` and the model suggests the rest of the clause. This works in .sql files and in SQL strings inside Python or TypeScript.
- **English to SQL.** You write `sql("top 5 customers by revenue")` in your code. The library generates the query once, you review it, and it's saved to a lockfile you commit. Production runs the saved SQL and never calls the model. Writes are off unless config allows them.
- **Explain SQL.** You highlight a query and get a sentence or two back, like "Returns each country and its number of customers, ordered from most to fewest." It names every filter, grouping, order, and limit, so the same sentence can be used to check a generated query against its request.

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

Answer: `Returns the names of customers from Germany.`

In code, `build()` renders all of this from a `PromptInput` (`inputs.py`).

Things to know:

- **Schema first.** The schema is compact `CREATE TABLE` text, with keys inline and up to 3 example values in comments. It goes first because it rarely changes, so llama.cpp caches it and only re-reads the end of the prompt as you type.
- **Temperature 0.** The same prompt always gives the same answer.
- **Prompt length.** Both models were trained on prompts up to 2,048 tokens, so keep prompts under that.
- **400M markers.** The 400M's tokenizer has no gap tokens, so existing tokens stand in: `<|repo_name|>` → `<repo_name>`, `<|file_sep|>` → `<file_sep>`, `<|fim_prefix|>` → `<issue_start>`, `<|fim_suffix|>` → `<issue_comment>`, and `<|fim_middle|>` → `<issue_closed>`.
- **Serving.** llama-server (from llama.cpp) loads the GGUF, and the code sends it prompts over HTTP.

The full design is in `text2sql-model/docs/wrapper_design.md`.

## Where it stands

Explain works end to end in VS Code. Highlight a query, right-click, choose **text2sql: Explain**, and a hover box shows the sentence. Setup for each half is in `python/START_HERE.md` and `vscode/START_HERE.md`.

```
VS Code extension      vscode/text2sql, TypeScript
  │  text2sql/explain {sql, path}, an LSP request over stdin/stdout
  ▼
LSP server             python -m text2sql.lsp, built on pygls
  │  explain(): build the prompt, check its length
  ▼
llama-server           POST /tokenize, then POST /completion
```

The prompt code came over from `text2sql-model/src/wrapper/` into `python/src/text2sql/`, with its tests.

### Decisions so far

- **A custom LSP request** (`text2sql/explain`) rather than a standard one like hover. Explain runs only when asked, and the extension controls how the answer is shown.
- **Model configs in `models.json`.** Each model's marker strings and context length. `build()` takes the markers instead of hard-coding Qwen's, so switching to the 400M is a config name, and users can point at their own JSON.
- **Token budget.** The prompt must fit in the context minus 96 tokens for the answer (the explain eval's limit). llama-server's `/tokenize` counts it, so the count is exact for whichever model is loaded. The whole schema goes in for now; a prompt that's too long is an error. Picking only the needed tables comes later.
- **Only the file's name** (like `reports.py`) reaches the model, never the full path.
- **Stats in the reply.** llama-server reports tokens written and tokens per second with each answer; the server passes them along, and the extension adds the total time.
- **A hover box, not the comments API.** We tried an inline block under the query built on VS Code's comments API. It looked heavy (two header rows, and it pushed code down), and it opened VS Code's Comments panel by itself, which an extension can only stop by changing the user's settings. The hover is lighter.
- **Hover tricks.** VS Code won't refresh a hover that's already open, so the extension closes it and reopens it to swap "Explaining…" for the answer (`editor.action.hideHover`, an internal command, not documented API). Opening it focused keeps it open when the mouse moves. Extensions can't set a hover's width, so the extension breaks lines itself at about 64 characters.
- **Streaming is server-side only.** If a request includes an `id`, the server sends the text so far as `text2sql/explainProgress` notifications. The extension doesn't use them, because every hover refresh replays VS Code's fade-in. They're there for a webview later.
- **The test window loads no other extensions.** One of the installed extensions crashed it.

### Open

- **Settings.** The Python path, schema, dialect, model, and llama-server URL are hard-coded in `vscode/text2sql/src/extension.ts`.
- **The model label** in the hover is hard-coded too; it should come from llama-server's `/props`, which reports the loaded file.
- **The logo** in the hover is drawn for dark themes.
- **llama-server** is started by hand.

## Next up

1. **Settings** for the extension, replacing the hard-coded values.
2. **`sql("...")` and the lockfile.**
3. **Autocomplete**, in the server and the extension.
