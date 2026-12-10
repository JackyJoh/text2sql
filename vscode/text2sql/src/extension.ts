// The text2sql extension: a thin client for the Python language server in python/.
// All prompt and model work happens in Python; this file starts the server, sends it the
// highlighted SQL, and shows the answer in a hover box at the cursor.

import * as path from 'path';
import * as vscode from 'vscode';
import { LanguageClient, ServerOptions } from 'vscode-languageclient/node';

// Hard-coded until the settings step. __dirname is vscode/text2sql/out, so three levels up is the repo.
const REPO = path.resolve(__dirname, '..', '..', '..');
const PYTHON = path.join(REPO, 'python', '.venv', 'Scripts', 'python.exe');
const SCHEMA = path.join(REPO, 'examples', 'shop', 'schema.sql');
const DIALECT = 'postgres';
const MODEL = 'qwen2.5-coder-3b-sql'; // 'cecil-400m-sql';
const MODEL_LABEL = 'Qwen 3B';

// Must match EXPLAIN in python/src/text2sql/lsp.py. (The server can also stream progress, but
// a hover can't show it: every update re-runs VS Code's hover fade-in.)
const EXPLAIN = 'text2sql/explain';

let client: LanguageClient | undefined;
let started: Promise<void> | undefined;
let hover: HoverExplanation | undefined;

// Runs the first time a text2sql command is used.
export function activate(context: vscode.ExtensionContext) {
	// How to start the server: the client runs this command and talks to it over stdin/stdout.
	const server: ServerOptions = {
		command: PYTHON,
		args: ['-m', 'text2sql.lsp', '--schema', SCHEMA, '--dialect', DIALECT, '--model', MODEL],
	};
	client = new LanguageClient('text2sql', 'text2sql', server, { outputChannelName: 'text2sql' });
	hover = new HoverExplanation(vscode.Uri.joinPath(context.extensionUri, 'media', 'mark.svg'));
	started = client.start();   // the LSP handshake (initialize), in the background

	context.subscriptions.push(
		hover,
		vscode.commands.registerCommand('text2sql.explainSelection', explainSelection),
		// The hover's links. There is only ever one explanation open, so they take no argument.
		vscode.commands.registerCommand('text2sql.insertComment', () => hover!.insertAsComment()),
		vscode.commands.registerCommand('text2sql.copy', () => hover!.copy()),
	);
}

// The server's reply to text2sql/explain (see handle_explain in lsp.py).
interface ExplainResult {
	text: string;
	tokens: number;      // tokens the model wrote
	tokPerSec: number;   // the model's writing speed, from llama-server
}

async function explainSelection() {
	const editor = vscode.window.activeTextEditor;
	if (!editor || editor.selection.isEmpty) {
		vscode.window.showWarningMessage('text2sql: highlight a SQL query first.');
		return;
	}
	const id = hover!.open(editor.document.uri, editor.selection);
	const request = requestExplanation(editor);
	vscode.window.setStatusBarMessage('$(loading~spin) text2sql: explaining…', request);   // gone when it settles
	try {
		const { text, stats } = await request;
		hover!.showText(id, text, stats);
	} catch (e) {
		// Server errors arrive with the readable message lsp.py wrote.
		hover!.showError(id, e instanceof Error ? e.message : String(e));
	}
}

// Ask the server to explain the editor's selection. Returns the sentence and the stats line,
// e.g. "Qwen 3B · 0.4 s · 22 tok · 55 tok/s".
async function requestExplanation(editor: vscode.TextEditor): Promise<{ text: string; stats: string }> {
	await started;
	const t0 = performance.now();
	const result = await client!.sendRequest<ExplainResult>(EXPLAIN, {
		sql: editor.document.getText(editor.selection),
		path: editor.document.uri.fsPath,
	});
	const seconds = (performance.now() - t0) / 1000;   // everything the user waited for
	const stats = `${MODEL_LABEL} · ${seconds.toFixed(1)} s · ${result.tokens} tok · ${Math.round(result.tokPerSec)} tok/s`;
	return { text: result.text, stats };
}

// The hover box. VS Code asks every hover provider "anything to show here?" whenever the mouse
// rests on text, or when the "Show Hover" command runs. Ours answers only inside the query being
// explained; Explain runs "Show Hover" at the cursor, which sits at the end of the selection.
class HoverExplanation implements vscode.HoverProvider, vscode.Disposable {
	private current?: { id: number; uri: vscode.Uri; selection: vscode.Range; body: vscode.MarkdownString; text?: string };
	private nextId = 1;
	private subscriptions: vscode.Disposable[];
	private header: string;   // logo + "text2sql", the start of every hover

	constructor(icon: vscode.Uri) {
		// "|width=18,height=18" after an image's address is VS Code's way to size Markdown images.
		this.header = `![](${icon.toString()}|width=18,height=18) **text2sql**`;
		this.subscriptions = [
			vscode.languages.registerHoverProvider({ scheme: 'file' }, this),
			// Forget the explanation once the user selects something else.
			vscode.window.onDidChangeTextEditorSelection((e) => {
				if (this.current && e.textEditor.document.uri.toString() === this.current.uri.toString()
					&& !e.selections[0].isEqual(this.current.selection)) {
					this.current = undefined;
				}
			}),
		];
	}

	provideHover(doc: vscode.TextDocument, pos: vscode.Position): vscode.Hover | undefined {
		const c = this.current;
		if (c && doc.uri.toString() === c.uri.toString() && c.selection.contains(pos)) {
			return new vscode.Hover(c.body, c.selection);
		}
		return undefined;
	}

	// Start a new explanation: show "Explaining…" now. Returns its id, so a slow answer to an
	// older request can't overwrite a newer one.
	open(uri: vscode.Uri, selection: vscode.Range): number {
		const id = this.nextId++;
		this.current = { id, uri, selection, body: new vscode.MarkdownString(`${this.header} · _Explaining…_`) };
		this.show();
		return id;
	}

	showText(id: number, text: string, stats: string) {
		if (this.current?.id !== id) { return; }
		const body = new vscode.MarkdownString(
			`${this.header} · _${escapeMarkdown(stats)}_\n\n${narrow(text)}\n\n` +
			`${commandLink('Insert as comment', 'text2sql.insertComment')} · ${commandLink('Copy', 'text2sql.copy')}`);
		body.isTrusted = { enabledCommands: ['text2sql.insertComment', 'text2sql.copy'] };
		this.current = { ...this.current, body, text };
		this.show();
	}

	showError(id: number, message: string) {
		if (this.current?.id !== id) { return; }
		this.current = { ...this.current, body: new vscode.MarkdownString(`$(error) ${escapeMarkdown(message)}`, true) };
		this.show();
	}

	// Adds "-- <explanation>" on its own line above the query, at the query's indentation.
	async insertAsComment() {
		const c = this.current;
		if (!c?.text) { return; }
		const doc = await vscode.workspace.openTextDocument(c.uri);
		const start = c.selection.start;
		const line = doc.lineAt(start.line).text;
		if (line.slice(0, start.character).trim() !== '') {
			// e.g. "SELECT ..." inside a one-line Python string: a new line there would break the string.
			vscode.window.showWarningMessage('text2sql: the query shares its first line with other code, so there is no line to put the comment on.');
			return;
		}
		const indent = line.match(/^\s*/)![0];
		const edit = new vscode.WorkspaceEdit();
		edit.insert(c.uri, new vscode.Position(start.line, 0), `${indent}-- ${c.text}\n`);
		await vscode.workspace.applyEdit(edit);
	}

	async copy() {
		if (!this.current?.text) { return; }
		await vscode.env.clipboard.writeText(this.current.text);
		vscode.window.setStatusBarMessage('text2sql: copied', 2000);
	}

	dispose() {
		this.subscriptions.forEach((s) => s.dispose());
	}

	// (Re)open the hover at the cursor, so VS Code asks provideHover again. "Show Hover" alone
	// does nothing while a hover is already open, so close it first to swap in the new text.
	// Focusing the hover keeps it open when the mouse moves (until Esc or a click elsewhere),
	// and lets Tab reach its links.
	private async show() {
		await vscode.commands.executeCommand('editor.action.hideHover');
		await vscode.commands.executeCommand('editor.action.showHover', { focus: 'autoFocusImmediately' });
	}
}

// "[label](command:name?args)": a Markdown link that runs a command when clicked. The Markdown
// must also list the command in isTrusted, or VS Code refuses to run it.
function commandLink(label: string, command: string, args: unknown[] = []): string {
	return `[${label}](command:${command}?${encodeURIComponent(JSON.stringify(args))})`;
}

// Show text literally inside Markdown: backslash every character Markdown treats as syntax.
// (MarkdownString.appendText does this too, but also turns spaces into non-breaking ones,
// so the sentence can never wrap.)
function escapeMarkdown(text: string): string {
	return text.replace(/[\\`*_{}[\]()#+\-.!|<>~$]/g, '\\$&');
}

// A hover is as wide as its longest line, and extensions can't set its width. So break the
// text into lines of at most `width` characters ourselves, as Markdown hard line breaks.
const HOVER_LINE_CHARS = 64;
function narrow(text: string, width = HOVER_LINE_CHARS): string {
	const lines: string[] = [];
	let line = '';
	for (const word of text.split(/\s+/).filter(Boolean)) {
		if (line && line.length + 1 + word.length > width) {
			lines.push(line);
			line = word;
		} else {
			line = line ? `${line} ${word}` : word;
		}
	}
	if (line) { lines.push(line); }
	return lines.map(escapeMarkdown).join('\\\n');   // backslash at line end = line break
}

// Runs when VS Code shuts the extension down: stop the Python server with it.
export function deactivate() {
	return client?.stop();
}
