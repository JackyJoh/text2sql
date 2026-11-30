# Start here: vscode/

## Goal

This is the VS Code extension, written in TypeScript. It's a thin client: it starts the Python LSP server from `python/`, sends it what the user is typing or has highlighted, and shows what comes back. No model or prompt logic lives here.

LSP (Language Server Protocol) is the standard way editors talk to language tools. The Python side does the work, and this extension only connects VS Code to it.

## Use cases

**Autocomplete.** The user types in a .sql file or in a SQL string inside Python or TypeScript. A gray suggestion appears at the cursor, like Copilot's, and Tab accepts it.

**Explain.** The user highlights a query, right-clicks, and clicks "Explain". A popup shows what the query does in one plain sentence, styled like Copilot's "Fix" buttons.

## Requirements

- **Two features only:** autocomplete and explain. English to SQL is `sql()` in the Python library, not part of the extension.
- **All the smarts live in the Python server.** The extension never builds prompts or calls the model.
- **Local only.** Nothing is sent to the cloud.

## Undecided

- **Install.** How the user gets the Python package and the model file. The current leaning is that the extension installs them.
- **The explain popup.** The exact look is still to be designed.

## What exists and what's new

| Part | State |
|---|---|
| Extension skeleton | New |
| Starting and connecting to the Python LSP server | New; waits on the server in `python/` |
| Showing gray autocomplete suggestions | New |
| Spotting SQL inside Python and TypeScript strings | New; approach to be determined while building |
| Right-click "Explain" and the popup | New |

## First task

Create an empty extension and get it running. This doesn't need the Python server, so it can start now.

1. **Install Node.js** (the LTS version) if it isn't already installed. VS Code extensions run on it.
2. **Create the extension** with VS Code's starter generator, from `vscode/`:

   ```
   npx --package yo --package generator-code -- yo code
   ```

   It asks a few questions in the terminal. Pick "New Extension (TypeScript)", name it `text2sql`, and answer **No** to "Initialize a git repository?", since this repo already has one. The defaults are fine for the rest. It creates the extension in `vscode/text2sql/`.
3. **Run it.** Open `vscode/text2sql/` in VS Code and press F5. A second VS Code window opens with the extension loaded, and running its "Hello World" command from the command palette (Ctrl+Shift+P) shows a message.

Done when the Hello World command works in that second window.

The MVP is in `devlog.md` at the repo root, and the Python side is in `python/START_HERE.md`.

Update this file as you build.
