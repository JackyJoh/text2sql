# text2sql

Ask your database questions in plain English, autocomplete SQL as you type, and see what any query does. The model runs on your own machine: no API keys, no cloud.

It works with Postgres and SQLite, in `.sql` files and in queries inside Python and TypeScript.

## Setup

The extension isn't packaged yet, so for now you run it from this repo. You need Python 3.12, Node.js, and VS Code.

1. **Install the Python part.** From `python/`:

   ```
   py -3.12 -m venv .venv
   .venv/Scripts/python.exe -m pip install -e .
   ```

2. **Install llama.cpp**, the program that runs the model. Get the CUDA build from its GitHub releases page if you have an NVIDIA GPU, or run `winget install ggml.llamacpp`.

3. **Install the extension's packages.** From `vscode/text2sql/`, run `npm install`.

4. **Open it.** Open the repo in VS Code and press F5. A second window opens on a small example shop, with the extension loaded.

5. **Say where llama-server is.** In that window, open Settings, search for `text2sql.llamaServerPath`, and enter the path to `llama-server`. The extension then starts the model for you. The first time, it downloads it (3.3 GB for the recommended one).

To use it on your own project, open that folder in the second window and set `text2sql.pythonPath` (the `python.exe` inside `.venv`) and `text2sql.schemaPath` (your schema).

## Explore: ask your database

1. Click the text2sql icon on the left edge of VS Code.
2. Type a question, like "top 5 customers by revenue", and press Enter.
3. The query appears as it's written, then the rows.

**Show query** opens the SQL, and **Copy** copies it. Your past questions are under History until you close VS Code. The button at the top opens Explore as a full window, with more room for wide tables.

Explore can only read. A query that would change data is blocked, a slow one is stopped after 5 seconds, and you see the first 200 rows.

The model can misread a question and still return rows that look right, so check the query before you rely on a number. Being specific helps: "revenue per country, not counting cancelled orders".

### Choosing the database

Click the database's name at the top of Explore.

- **SQLite:** files in the folder you have open are listed already, and if there's only one, it's used right away. For one somewhere else, choose **Open SQLite file…**
- **Postgres:** choose **Connect to Postgres…** and paste the address, like `postgresql://user:password@localhost:5432/shop`. Autocomplete and Explain use its tables too.

Addresses are kept in VS Code's secret storage, never in your settings. The × next to a database removes it from the list, and deletes its address and password.

## Autocomplete

Pause while typing a query, and the next part appears in gray. Press Tab to accept it.

You get one clause at a time. To get the whole query, write what you want in a comment above it:

```sql
-- number of customers per country
SELECT
```

Suggestions that use a table or column you don't have are hidden.

## Explain

Click **Explain** above any query, or highlight one, right-click, and choose **text2sql: Explain**. A box shows what it does in one sentence, with links to copy it or insert it as a comment above the query.

## Models

Click the model's name in Explore's question box to switch, or run **text2sql: Choose Model** from Ctrl+Shift+P.

| Model | GPU memory | |
|---|---|---|
| `qwen2.5-coder-3b-sql` | 3.7 GB | Recommended, the most accurate |
| `cecil-400m-sql` | 1.5 GB | Faster, for simple queries on small schemas |

To add your own, make a JSON file shaped like `python/src/text2sql/models.json` and set `text2sql.modelsFile` to it. If you already have one of our models as a file, it only needs a `path`.

## If something isn't working

- **"The model isn't running."** Check `text2sql.llamaServerPath`, or start llama-server yourself on port 8080.
- **No Explain links or suggestions.** Choose a database in Explore first.
- **No gray text.** Turn on `editor.inlineSuggest.enabled`. If Copilot is on, its suggestions can show up instead of ours.
- **"Can't use the Postgres database."** Check that it's running, then click **Try again**.
- **New tables don't show up.** For Postgres, pick the database again from the menu in Explore. Schema files reload when you save them.
- **Anything else:** the Output panel has two logs, **text2sql** and **text2sql: llama-server**.

## Settings

Paths can be absolute or relative to the folder you have open.

| Setting | Default | Meaning |
|---|---|---|
| `text2sql.pythonPath` | none | Your own Python, with the `text2sql` package installed. If empty, the one Setup installs is used |
| `text2sql.schemaPath` | none | Only if you have no database to connect to: a `.sql` file with your `CREATE TABLE`s. A SQLite `.db` file works too |
| `text2sql.dialect` | `postgres` | `postgres` or `sqlite`, for the queries in your code |
| `text2sql.model` | `qwen2.5-coder-3b-sql` | The model |
| `text2sql.modelsFile` | none | Your own models |
| `text2sql.llamaServerPath` | none | Your own llama-server program. If empty, the one Setup installs is used |
| `text2sql.serverUrl` | `http://127.0.0.1:8080` | Where llama-server listens |

## Working on the extension

It's a thin client: the Python server in `python/` does all the prompt and model work.

- `src/extension.ts` starts the server and handles Explain, autocomplete, and the settings. `src/explore.ts` and `media/explore.*` are Explore.
- After an edit, press Ctrl+Shift+F5. That restarts the Python server too.
- To get a test database, run `python examples/shop/make_db.py` with a Postgres address, or use the `shop.db` that's already there.
