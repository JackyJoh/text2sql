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

Explain, autocomplete, and Explore work end to end in VS Code. An **Explain** lens sits above every SQL query in Python, TypeScript, and .sql files; clicking it (or highlighting a query, right-clicking, and choosing **text2sql: Explain**) shows the sentence in a hover box. Autocomplete shows gray text when you pause while typing a query, and Tab accepts it. Explore is a page in the sidebar, or a full window: a question in English goes in, and the query and its rows come out, from SQLite or live Postgres. Setup is in `python/START_HERE.md` and `vscode/text2sql/README.md`.

```
VS Code extension      vscode/text2sql, TypeScript
  │  textDocument/codeLens: where are the queries? (standard LSP request)
  │  text2sql/explain {sql, path}: explain this one (our own request)
  │  text2sql/complete {uri, position}: what goes at the cursor? (also ours)
  │  text2sql/ask {question}, then text2sql/run {sql}: Explore
  ▼
LSP server             python -m text2sql.lsp, built on pygls
  │  find_sql() (detect.py): find the queries in a file
  │  explain(): build the prompt, check its length
  │  sql_at(), complete(), tidy(): find the query at the cursor, ask, clean up the answer
  │  ask(), run(): write the query, then run it read-only
  ▼
llama-server           POST /tokenize, then POST /completion
```

The prompt code came over from `text2sql-model/src/wrapper/` into `python/src/text2sql/`, with its tests.

### Decisions so far

- **A custom LSP request** (`text2sql/explain`) rather than a standard one like hover. Explain runs only when asked, and the extension controls how the answer is shown.
- **Model configs in `models.json`.** Each model's marker strings and context length. `build()` takes the markers instead of hard-coding Qwen's, so switching to the 400M is a config name, and users can point at their own JSON.
- **Token budget.** The prompt must fit in the context minus room for the answer: 96 tokens for explain (the eval's limit), 64 for autocomplete, or 256 for a whole query. llama-server's `/tokenize` counts it, so the count is exact for whichever model is loaded. The whole schema goes in if it fits; if not, `select_tables.py` picks the tables the query needs most. A prompt that's still too long is an error.
- **Only the file's name** (like `reports.py`) reaches the model, never the full path.
- **Stats in the reply.** llama-server reports tokens written and tokens per second with each answer; the server passes them along, and the extension adds the total time.
- **A hover box, not the comments API.** We tried an inline block under the query built on VS Code's comments API. It looked heavy (two header rows, and it pushed code down), and it opened VS Code's Comments panel by itself, which an extension can only stop by changing the user's settings. The hover is lighter.
- **Hover tricks.** VS Code won't refresh a hover that's already open, so the extension closes it and reopens it to swap "Explaining…" for the answer (`editor.action.hideHover`, an internal command, not documented API). Opening it focused keeps it open when the mouse moves. Extensions can't set a hover's width, so the extension breaks lines itself at about 64 characters.
- **Streaming is server-side only.** If a request includes an `id`, the server sends the text so far as `text2sql/explainProgress` notifications. The extension doesn't use them, because every hover refresh replays VS Code's fade-in. Explore streams its query the same way (`text2sql/askProgress`).
- **Settings restart the server.** Changing a `text2sql.*` setting, or saving the schema file, restarts the Python server, since it reads the schema once at startup. The hover's model label comes from llama-server's `/props`, falling back to the `text2sql.model` setting.
- **The test window loads no other extensions.** One of the installed extensions crashed it.
- **Finding SQL in code (`detect.py`).** `find_sql(text, language)` returns each query with its exact position, in three steps:
  1. **Find strings.** tree-sitter parses Python and TypeScript, and it copes with half-typed code. Interpolations (`{x}`, `${x}`, `.format()` fields) become placeholders. A .sql file is one big string.
  2. **Split** each string into statements at `;`, skipping any inside quotes, comments, or `$$` bodies. Hand-written, because no library gives back positions for both Postgres and SQLite.
  3. **Check** each piece is SQL. It must start with a SQL word (SELECT, INSERT, …), parse with sqloxide (a SQL parser written in Rust), and pass two guards against English: parsers happily read "Select an option" as `SELECT an AS option`, and "Delete from your cart" as `DELETE FROM your`.
  
  It lives in the server, not the extension, so autocomplete reuses it and any LSP editor gets the lenses.
- **Tests written blind.** Before `detect.py` existed, a separate agent wrote ~190 cases designed to break it, and the coder never saw them. They're now regression tests in `python/tests/detect_cases/`; the gaps we chose to leave are marked as expected failures.
- **Lens clicks.** Clicking a lens selects the query with the cursor at its start, so the hover opens by its first line. Lenses can't show images, so the icon is VS Code's built-in database cylinder.
- **Autocomplete skips the parse check.** Half-typed SQL usually doesn't parse, so `sql_at()` only looks for the string the cursor is in and a SQL word at the start.
- **One clause at a time.** Past the next clause the model is guessing. If a `--` comment above the query says what it should do, the whole query is shown.
- **Broken suggestions are hidden (`tidy.py`):** ones that don't parse, or that use a table or column the schema doesn't have.
- **The extension runs llama-server (`serve.py`)** when `text2sql.llamaServerPath` is set, and stops it when VS Code closes. Our models download from Hugging Face the first time; users add their own in a JSON file (`text2sql.modelsFile`).
- **Explore can only read.** SQLite files open read-only, and Postgres queries run as a cursor in a read-only transaction. Both stop after 5 seconds and return at most 200 rows.
- **One Explore page, two places.** The sidebar and the full window show the same state, which lives in the extension, not the page. The sidebar hides the query to leave room for the rows.
- **Postgres addresses hold passwords,** so they're in VS Code's secret storage and reach Python through an environment variable, never a setting or the command line.
- **Setup installs everything (`setup.ts`, `install.ts`).** One button gets Python (through uv), llama.cpp and the models, at fixed versions with checksums, into the extension's own folder. Windows only for now.
- **The Vulkan build of llama.cpp,** not CUDA. It's 40 MB instead of about 700, runs on NVIDIA, AMD and Intel, and other people's benchmarks show little difference on recent cards.
- **Downloads use Windows' `curl`.** Node's `https` hung once in the F5 window; we never found out why.
- **SQLite files are found by themselves (`databases.ts`)** in the open folder. If there's only one, it's used.

### Open

- **The logo** in the hover is drawn for dark themes, and error hovers don't show it.
- **Setup is Windows only.** Mac and Linux need their own uv and llama.cpp downloads.
- **Detection gaps** we chose to leave: no lens on PRAGMA or VACUUM, and Postgres `BEGIN ATOMIC` function bodies get split.
- **F5 sometimes fails once:** the test window opens and closes, and the second F5 works. Probably the previous window still closing; not confirmed.

## Next up

1. **Publish the extension.** `npm run package` builds the file.
2. **`sql("...")` and the lockfile.**
