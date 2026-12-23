# Start here: vscode/

## Goal

This is the VS Code extension, written in TypeScript. It's a thin client: it starts the Python LSP server from `python/`, sends it what the user is typing or has highlighted, and shows what comes back. No model or prompt logic lives here.

LSP (Language Server Protocol) is the standard way editors talk to language tools. The Python side does the work, and this extension only connects VS Code to it.

## Use cases

**Autocomplete.** The user types in a .sql file or in a SQL string inside Python or TypeScript. A gray suggestion appears at the cursor, like Copilot's, and Tab accepts it.

**Explain.** The user highlights a query, right-clicks, and chooses **text2sql: Explain**. A hover box shows what the query does in one plain sentence, with the model's speed, and links to insert it as a comment above the query or copy it.

## Requirements

- **Two features only:** autocomplete and explain. English to SQL is `sql()` in the Python library, not part of the extension.
- **All the smarts live in the Python server.** The extension never builds prompts or calls the model.
- **Local only.** Nothing is sent to the cloud.

## Undecided

- **Install.** How the user gets the Python package, llama-server, and the model file. The current leaning is that the extension installs them.
- **More settings.** Picking up the Python extension's interpreter.

## What exists and what's new

| Part | State |
|---|---|
| Extension skeleton | Done |
| Starting and connecting to the Python LSP server | Done |
| Right-click "Explain" and the hover box | Done |
| Settings | Done |
| Spotting SQL inside Python and TypeScript strings, with an Explain lens above each query | Done; the finding happens in the Python server (`detect.py`) |
| Showing gray autocomplete suggestions | Done |

## Setup

1. **Set up `python/` first** (its `START_HERE.md`): the venv, and llama-server running on port 8080.
2. **Install Node.js** (the LTS version). VS Code extensions run on it.
3. **Install the extension's packages.** From `vscode/text2sql/`:

   ```
   npm install
   ```

4. **Run it.** Open the **repo root** in VS Code and press F5. That compiles the TypeScript (and keeps recompiling on save), then opens a second VS Code window with the extension loaded. In that window, open `examples/shop/db_queries.py` and click **Explain** above a query (or highlight one, right-click, and choose **text2sql: Explain**).

Things to know:

- **Settings.** F5 opens the test window on `examples/shop`, whose `.vscode/settings.json` points at the venv's Python and `schema.sql`. In your own project, set at least `text2sql.pythonPath` and `text2sql.schemaPath`.
- **Restarts.** Changing any `text2sql.*` setting, or saving the schema file, restarts the Python server, because it reads the schema once at startup. The Output panel notes each restart. With no schema set, or a missing file, Explain shows the problem in the hover.
- **The lenses** come from the Python server, as the standard LSP CodeLens request, so there are none until a schema is set and the server is running. The extension only handles the click (`text2sql.explainRange`): it selects the query, then runs Explain.
- **The model label** in the hover comes from llama-server's `/props`. If it can't be reached, the `text2sql.model` name is shown instead.
- **The second window loads no other extensions** (`--disable-extensions` in the root `.vscode/launch.json`). With all of them loaded, one of them crashed it.
- **After an edit,** restart with Ctrl+Shift+F5. That also restarts the Python server, so Python edits load too.
- **Logs:** in the second window, Output panel → **text2sql** shows the Python server's output.

## Settings

Paths can be absolute or relative to the workspace folder. A bare command like `python` is found on the PATH.

| Setting | Default | Meaning |
|---|---|---|
| `text2sql.pythonPath` | `python` | Python with the `text2sql` package installed |
| `text2sql.schemaPath` | none | The schema: a `.sql` file or a SQLite `.db` file |
| `text2sql.dialect` | `postgres` | `postgres` or `sqlite` |
| `text2sql.model` | `qwen2.5-coder-3b-sql` | The model; pick it with **Choose model** (also in Ctrl+Shift+P). If you start llama-server yourself, it must match what you loaded |
| `text2sql.modelsFile` | none | The user's own models: a JSON file shaped like `models.json`, added to that list. For our models it can hold just the `path` to a file you already have |
| `text2sql.llamaServerPath` | none | The llama-server program. If set, the extension runs it with the chosen model; if not, start it yourself |
| `text2sql.serverUrl` | `http://127.0.0.1:8080` | Where llama-server listens |

## Layout

```
vscode/text2sql/
  package.json        commands, the right-click menu entry, the settings, and which files wake the extension
  src/extension.ts    everything: starting the server, the requests, the lens click, the hover, the gray text
  media/              the logo
  out/                compiled JavaScript (not committed)
```

The MVP and progress so far are in `devlog.md` at the repo root, and the Python side is in `python/START_HERE.md`.

Update this file as you build.
