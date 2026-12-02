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
- **Settings.** Which settings the extension exposes and their defaults. For now, every path is hard-coded at the top of `src/extension.ts`.

## What exists and what's new

| Part | State |
|---|---|
| Extension skeleton | Done |
| Starting and connecting to the Python LSP server | Done |
| Right-click "Explain" and the hover box | Done |
| Settings | New |
| Showing gray autocomplete suggestions | New |
| Spotting SQL inside Python and TypeScript strings | New; approach to be determined while building |

## Setup

1. **Set up `python/` first** (its `START_HERE.md`): the venv, and llama-server running on port 8080.
2. **Install Node.js** (the LTS version). VS Code extensions run on it.
3. **Install the extension's packages.** From `vscode/text2sql/`:

   ```
   npm install
   ```

4. **Run it.** Open the **repo root** in VS Code and press F5. That compiles the TypeScript (and keeps recompiling on save), then opens a second VS Code window with the extension loaded. In that window, open `examples/shop/db_queries.py`, highlight a query, right-click, and choose **text2sql: Explain**.

Things to know:

- **Paths are hard-coded** at the top of `src/extension.ts`: the venv's Python, the example schema, the dialect, and the model. They assume this repo's layout and Windows. Change them there until settings exist.
- **The second window loads no other extensions** (`--disable-extensions` in the root `.vscode/launch.json`). With all of them loaded, one of them crashed it.
- **After an edit,** restart with Ctrl+Shift+F5. That also restarts the Python server, so Python edits load too.
- **Logs:** in the second window, Output panel → **text2sql** shows the Python server's output.

## Layout

```
vscode/text2sql/
  package.json        commands and the right-click menu entry
  src/extension.ts    everything: starting the server, the request, the hover
  media/              the logo
  out/                compiled JavaScript (not committed)
```

The MVP and progress so far are in `devlog.md` at the repo root, and the Python side is in `python/START_HERE.md`.

Update this file as you build.
