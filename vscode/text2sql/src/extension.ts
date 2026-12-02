// The text2sql extension: a thin client for the Python language server in python/.
// All prompt and model work happens in Python; this file starts the server, sends it the
// highlighted SQL, and shows what comes back.

import * as path from 'path';
import * as vscode from 'vscode';
import { LanguageClient, ServerOptions } from 'vscode-languageclient/node';

// Hard-coded until the settings step. __dirname is vscode/text2sql/out, so three levels up is the repo.
const REPO = path.resolve(__dirname, '..', '..', '..');
const PYTHON = path.join(REPO, 'python', '.venv', 'Scripts', 'python.exe');
const SCHEMA = path.join(REPO, 'examples', 'shop', 'schema.sql');
const DIALECT = 'postgres';
const MODEL = 'qwen2.5-coder-3b-sql';

const EXPLAIN = 'text2sql/explain';   // must match EXPLAIN in python/src/text2sql/lsp.py

let client: LanguageClient | undefined;
let started: Promise<void> | undefined;

// Runs the first time a text2sql command is used.
export function activate(context: vscode.ExtensionContext) {
	// How to start the server: the client runs this command and talks to it over stdin/stdout.
	const server: ServerOptions = {
		command: PYTHON,
		args: ['-m', 'text2sql.lsp', '--schema', SCHEMA, '--dialect', DIALECT, '--model', MODEL],
	};
	client = new LanguageClient('text2sql', 'text2sql', server, { outputChannelName: 'text2sql' });
	started = client.start();   // the LSP handshake (initialize), in the background

	context.subscriptions.push(
		vscode.commands.registerCommand('text2sql.explainSelection', explainSelection),
	);
}

async function explainSelection() {
	const editor = vscode.window.activeTextEditor;
	if (!editor || editor.selection.isEmpty) {
		vscode.window.showWarningMessage('text2sql: highlight a SQL query first.');
		return;
	}
	const sql = editor.document.getText(editor.selection);
	const file = editor.document.uri.fsPath;

	try {
		await started;
		const result = await vscode.window.withProgress(
			{ location: vscode.ProgressLocation.Notification, title: 'text2sql: explaining…' },
			() => client!.sendRequest<{ text: string }>(EXPLAIN, { sql, path: file }),
		);
		vscode.window.showInformationMessage(result.text);
	} catch (e) {
		// Server errors arrive with the readable message lsp.py wrote.
		vscode.window.showErrorMessage(`text2sql: ${e instanceof Error ? e.message : String(e)}`);
	}
}

// Runs when VS Code shuts the extension down: stop the Python server with it.
export function deactivate() {
	return client?.stop();
}
