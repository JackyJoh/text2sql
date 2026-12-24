# text2sql

Ask your database questions in plain English, autocomplete SQL as you type, and get any query explained in one sentence. The model runs on your own computer, with no API key and no cloud.

Works with Postgres and SQLite, in `.sql` files and in SQL inside Python and TypeScript.

![Asking a question in the text2sql panel, then explaining a query](https://raw.githubusercontent.com/JackyJoh/text2sql/main/assets/demo-ask-explain.gif)

## Requirements

- 64-bit Windows 10 or 11
- VS Code 1.146 or newer
- 4 to 5 GB of free disk space
- A graphics card with 4 GB of memory is recommended. Without one, use the Cecil 400M model, which still runs at a usable speed.

To check your graphics card, open Task Manager, go to **Performance**, click **GPU**, and look for "Dedicated GPU memory".

## Setup

1. Install **text2sql** from the Extensions panel.
2. Click the text2sql icon on the left edge of VS Code.
3. Tick the models you want. Qwen 3B is recommended, and the most accurate. If your graphics card has less than 4 GB, untick it and tick Cecil 400M.
4. Click **Install** and keep VS Code open until it finishes.

This downloads Python, llama.cpp (the program that runs the model), and the models into the extension's own folder. If you already have Python, it isn't changed.

If you already have llama.cpp or one of the models, click **I already have it…** under it and pick the file.

If the download fails, click **Try again**. It continues from where it stopped.

When the install finishes, the model takes a few seconds to load. Then you can choose a database and ask a question.

## Choose a database

Click the database name at the top left of the text2sql panel to open the list.

- **SQLite in your project:** it's in the list already. If there's only one, it's selected for you.
- **SQLite somewhere else:** click **Open SQLite file…**
- **Postgres:** click **Connect to Postgres…**, enter the address, then give it a name. To rename it later, click the pencil next to it in the list.

A Postgres address looks like this:

```
postgresql://USER:PASSWORD@HOST:5432/DATABASE
```

For a database on your own computer, the host is `localhost`. 5432 is the usual port, so keep it unless you were given another one. If the password has symbols in it, replace them with their codes: `@` is `%40`, `#` is `%23`, `/` is `%2F`, `:` is `%3A`, and `%` is `%25`.

Autocomplete and Explain use the tables of the database you pick here.

Postgres addresses are kept in VS Code's secret storage, not in your settings. To delete one, open the list and click the × next to it.

## Ask a question

1. Type a question in the text2sql panel, like "top 5 customers by revenue".
2. Press Enter.
3. The rows appear below. Click **Show query** to see the SQL.

Your last 10 questions are under **History**. Click the heading to hide them, the × on one to delete it, or **Clear** to delete them all.

Check the query before you use a number from it. The model can misread a question and still return rows that look right. If it does, say exactly what you want: "revenue per country, not counting cancelled orders".

text2sql can only read your data, and blocks any query that would change it. Queries that take longer than 5 seconds are stopped, and you see the first 200 rows.

If your database has a lot of tables, the model only sees the ones that look related to your question. If it uses the wrong table, put the right one's name in the question.

For wide tables, click the full window button at the top of the panel.

## Autocomplete

![Accepting an autocomplete suggestion with Tab](https://raw.githubusercontent.com/JackyJoh/text2sql/main/assets/demo-autocomplete.gif)

1. Start typing a query, then pause. The next part appears in gray.
2. Press Tab to accept it.

The first time, nothing appears for a few seconds while the model loads. Keep typing, or pause again.

To get a whole query, write what you want in a `--` comment on the line above, type `SELECT`, and pause:

```sql
-- number of customers per country
SELECT
```

In Python and TypeScript, the comment goes inside the SQL string, so use a string with several lines:

```python
rows = conn.execute("""
    -- number of customers per country
    SELECT
""")
```

Autocomplete and Explain work in saved `.sql`, `.py` and `.ts` files.

## Explain

Click **Explain** above any query. You can also select a query, right-click, and choose **text2sql: Explain**.

The answer has links to copy it or insert it as a comment above the query.

## Models

| Model | Download | GPU memory | Best for |
|---|---|---|---|
| Qwen 3B (`qwen2.5-coder-3b-sql`) | 3.3 GB | 3.7 GB | Most questions |
| Cecil 400M (`cecil-400m-sql`) | 0.8 GB | 1.5 GB | Simple questions, or a small graphics card |

To switch, click the model's name under the question and pick another. If it isn't installed yet, click **Install** on the page that opens.

To use a different model, make a JSON file shaped like [models.json](https://github.com/JackyJoh/text2sql/blob/main/python/src/text2sql/models.json) and set `text2sql.modelsFile` to its path. Your model then shows up in the same list.

## Turn it off

Click **text2sql: on** in the status bar at the bottom of VS Code. The model leaves your GPU memory, and autocomplete and the Explain links stop. Click it again to turn everything back on.

While it's on, the model only loads when you need it: when you open the text2sql panel or a `.sql` file, click **Explain**, or type a query in Python or TypeScript. It then stays loaded until you turn text2sql off or close VS Code.

## Troubleshooting

| Problem | Fix |
|---|---|
| The install failed | Read the message, then click **Try again**. It keeps what's already downloaded. |
| "The model isn't running" | Click the model's name under the question and pick it again. If that doesn't help, another program may be using port 8080: set `text2sql.serverUrl` to `http://127.0.0.1:8081`. |
| "llama-server stopped by itself" | Your graphics card may not have enough memory. Switch to Cecil 400M. |
| No Explain links and no gray text | Choose a database first. |
| Explain works, but there's no gray text | Turn on `editor.inlineSuggest.enabled`. If you use Copilot, its suggestions may show instead. |
| "Can't use the Postgres database" | Check that Postgres is running, then click **Try again**. |
| A new Postgres table is missing | Pick the database again from the list. |

For anything else, open the Output panel and choose **text2sql** or **text2sql: llama-server** from its list, then [open an issue](https://github.com/JackyJoh/text2sql/issues) with what it says.

## Settings

You don't need any of these for a normal setup.

| Setting | Meaning |
|---|---|
| `text2sql.model` | The model in use |
| `text2sql.modelsFile` | A JSON file with your own models |
| `text2sql.schemaPath` | A `.sql` file with your `CREATE TABLE` statements, if you have no database to connect to. Then pick that file from the database list |
| `text2sql.dialect` | `postgres` or `sqlite`, for the file in `schemaPath` |
| `text2sql.llamaServerPath` | Your own `llama-server.exe` |
| `text2sql.pythonPath` | Your own Python, with this repo's `python/` folder installed as a package |
| `text2sql.serverUrl` | Where llama-server listens. The default is `http://127.0.0.1:8080` |

## Uninstall

1. Uninstall text2sql from the Extensions panel.
2. Close VS Code.
3. Paste this into File Explorer's address bar and press Enter. Delete everything in the folder that opens. It holds the models, llama.cpp, and the extension's Python.

   ```
   %APPDATA%\Code\User\globalStorage\jackyjoh.text2sql
   ```

## License

text2sql is under the MIT license. The models have their own:

- **Cecil 400M:** Apache 2.0. You can use it for anything, including at work.
- **Qwen 3B:** the [Qwen Research License](https://huggingface.co/Qwen/Qwen2.5-Coder-3B/blob/main/LICENSE), for non-commercial use only. Built with Qwen.

## Development

1. To run the Python tests, set up `python/` by following its [START_HERE.md](https://github.com/JackyJoh/text2sql/blob/main/python/START_HERE.md).
2. Run `npm install` in `vscode/text2sql/`.
3. Open the repo in VS Code and press F5. A second window opens with the extension running on `examples/shop`. If it shows the setup page, click **Install**.
4. After a change, press Ctrl+Shift+F5.

To build the `.vsix` file, raise `version` in `package.json` and run `npm run package`.
