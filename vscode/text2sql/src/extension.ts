// The text2sql extension: a thin client for the Python language server in python/.
// All prompt and model work happens in Python; this file starts the server, sends it the
// highlighted SQL, and shows the answer in a hover box at the cursor.

import * as fs from 'fs';
import * as http from 'http';
import * as path from 'path';
import * as vscode from 'vscode';
import { LanguageClient, ServerOptions } from 'vscode-languageclient/node';

// Must match EXPLAIN in python/src/text2sql/lsp.py. (The server can also stream progress, but
// a hover can't show it: every update re-runs VS Code's hover fade-in.)
const EXPLAIN = 'text2sql/explain';

let client: LanguageClient | undefined;
let started: Promise<void> = Promise.resolve();   // the latest start; restarts queue behind it
let problem: string | undefined;                  // why the server isn't running, shown in the hover
let output: vscode.LogOutputChannel;
let schemaWatcher: vscode.FileSystemWatcher | undefined;
let hover: HoverExplanation | undefined;

// Runs the first time a text2sql command is used, or a Python, TypeScript or SQL file opens
// (see activationEvents in package.json), so the lenses show up without a command first.
export function activate(context: vscode.ExtensionContext) {
	// One channel for the whole session, so each restart doesn't add another "text2sql" entry.
	output = vscode.window.createOutputChannel('text2sql', { log: true });
	hover = new HoverExplanation(vscode.Uri.joinPath(context.extensionUri, 'media', 'mark.svg'));
	started = beginServer();   // the LSP handshake (initialize), in the background
	started.catch(() => { /* shown in the hover on the next Explain */ });
	watchSchema();

	context.subscriptions.push(
		output,
		hover,
		{ dispose: () => schemaWatcher?.dispose() },
		vscode.workspace.onDidChangeConfiguration((e) => {
			if (e.affectsConfiguration('text2sql')) {
				restartServer('settings changed');
				watchSchema();   // schemaPath may have changed
			}
		}),
		vscode.commands.registerCommand('text2sql.explainSelection', explainSelection),
		// The server's "Explain" lenses (above each SQL query) run this when clicked.
		vscode.commands.registerCommand('text2sql.explainRange', explainRange),
		// The hover's links. There is only ever one explanation open, so they take no argument.
		vscode.commands.registerCommand('text2sql.insertComment', () => hover!.insertAsComment()),
		vscode.commands.registerCommand('text2sql.copy', () => hover!.copy()),
	);
}

interface Settings {
	pythonPath: string;
	schemaPath: string;   // '' if unset
	dialect: string;
	model: string;
	serverUrl: string;
}

function readSettings(): Settings {
	const config = vscode.workspace.getConfiguration('text2sql');
	const get = (key: string) => (config.get<string>(key) ?? '').trim();
	return {
		pythonPath: resolvePath(get('pythonPath') || 'python', true),
		schemaPath: resolvePath(get('schemaPath'), false),
		dialect: get('dialect'),
		model: get('model'),
		serverUrl: get('serverUrl'),
	};
}

// Absolute paths are used as-is; relative ones start from the first workspace folder.
// A bare command like "python" is left alone (when isCommand) so the PATH finds it.
function resolvePath(value: string, isCommand: boolean): string {
	if (!value || path.isAbsolute(value)) { return value; }
	if (isCommand && !value.includes('/') && !value.includes('\\')) { return value; }
	const folder = vscode.workspace.workspaceFolders?.[0];
	return folder ? path.resolve(folder.uri.fsPath, value) : value;
}

// Build a client from the current settings and start it. Rejects if the Python can't be run.
// With no usable schema it doesn't start anything; it records why, for the hover.
async function beginServer(): Promise<void> {
	const s = readSettings();
	problem = undefined;
	if (!s.schemaPath) {
		problem = 'No schema set: add text2sql.schemaPath in Settings.';
		return;
	}
	if (!fs.existsSync(s.schemaPath)) {
		problem = `Schema file not found: ${s.schemaPath}`;
		return;
	}
	// How to start the server: the client runs this command and talks to it over stdin/stdout.
	const server: ServerOptions = {
		command: s.pythonPath,
		args: ['-m', 'text2sql.lsp', '--schema', s.schemaPath, '--dialect', s.dialect, '--model', s.model, '--url', s.serverUrl],
	};
	client = new LanguageClient('text2sql', 'text2sql', server, {
		outputChannel: output,
		// The files the client tells the server about (open, edit, close). The server needs
		// their text to find the SQL in them for the "Explain" lenses.
		documentSelector: [
			{ scheme: 'file', language: 'python' },
			{ scheme: 'file', language: 'typescript' },
			{ scheme: 'file', language: 'sql' },
		],
	});
	await client.start();
}

// Stop the old server, then start a new one. Each restart waits for the one before it, so two
// quick saves never run two servers at once.
function restartServer(reason: string) {
	const previous = started;
	started = (async () => {
		try { await previous; } catch { /* that start failed; there is nothing to stop */ }
		const old = client;
		client = undefined;
		try { await old?.stop(); } catch { /* it never fully started */ }
		output.info(`Restarting the server: ${reason}.`);
		await beginServer();
	})();
	started.catch(() => { /* shown in the hover on the next Explain */ });
}

// Restart when the schema file changes (the server reads it once, at startup).
function watchSchema() {
	schemaWatcher?.dispose();
	schemaWatcher = undefined;
	const { schemaPath } = readSettings();
	if (!schemaPath) { return; }
	const folder = vscode.Uri.file(path.dirname(schemaPath));
	schemaWatcher = vscode.workspace.createFileSystemWatcher(new vscode.RelativePattern(folder, path.basename(schemaPath)));
	const restart = () => restartServer('schema changed');
	schemaWatcher.onDidChange(restart);
	schemaWatcher.onDidCreate(restart);
	schemaWatcher.onDidDelete(restart);
}

// The name of the model llama-server has loaded, e.g. "qwen_lora-Q8_0". Never throws: if
// llama-server doesn't answer, use the model name from the settings instead.
async function modelLabel(s: Settings): Promise<string> {
	try {
		const props = JSON.parse(await httpGet(`${s.serverUrl.replace(/\/+$/, '')}/props`, 1500)) as { model_path?: string };
		// model_path is a file path like "..\models\qwen_lora-Q8_0.gguf"; keep just the name.
		const name = (props.model_path ?? '').split(/[\\/]/).pop()!.replace(/\.gguf$/i, '');
		return name || s.model;
	} catch {
		return s.model;
	}
}

// GET a URL and return the body. Node's own http, not fetch: VS Code swaps in its own fetch for
// extensions, and that one never answered llama-server's /props (it hung, ignoring the timeout).
function httpGet(url: string, timeoutMs: number): Promise<string> {
	return new Promise((resolve, reject) => {
		const req = http.get(url, (res) => {
			let body = '';
			res.setEncoding('utf8');
			res.on('data', (chunk) => { body += chunk; });
			res.on('end', () => resolve(body));
			res.on('error', reject);
		});
		req.setTimeout(timeoutMs, () => req.destroy(new Error('timed out')));
		req.on('error', reject);
	});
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

// A position or range as LSP sends it: plain JSON, lines and characters counted from 0.
interface LspPosition { line: number; character: number }
interface LspRange { start: LspPosition; end: LspPosition }

// Clicking an "Explain" lens: select the query the lens sits on, then explain it as if the
// user had highlighted it. The server sends the arguments (see code_lenses in lsp.py).
async function explainRange(uri: string, range: LspRange) {
	const editor = await vscode.window.showTextDocument(vscode.Uri.parse(uri));
	const start = new vscode.Position(range.start.line, range.start.character);
	const end = new vscode.Position(range.end.line, range.end.character);
	// Anchor at the end, cursor at the start: the hover opens at the cursor, so it shows by the
	// query's first line.
	editor.selection = new vscode.Selection(end, start);
	editor.revealRange(editor.selection);
	await explainSelection();
}

// Ask the server to explain the editor's selection. Returns the sentence and the stats line,
// e.g. "qwen_lora-Q8_0 · 0.4 s · 22 tok · 55 tok/s".
async function requestExplanation(editor: vscode.TextEditor): Promise<{ text: string; stats: string }> {
	const t0 = performance.now();
	const settings = readSettings();
	const label = modelLabel(settings);   // asked alongside the explain request
	await started;   // throws if the server failed to start; that message reaches the hover
	if (problem || !client) { throw new Error(problem ?? 'The server is not running.'); }
	const result = await client.sendRequest<ExplainResult>(EXPLAIN, {
		sql: editor.document.getText(editor.selection),
		path: editor.document.uri.fsPath,
	});
	const seconds = (performance.now() - t0) / 1000;   // everything the user waited for
	// A backstop, so the model-name lookup can never hold up the answer: after 2 s (my pick), show
	// the setting instead. It shouldn't come to this; the lookup has its own 1.5 s timeout.
	const name = await Promise.race([label, new Promise<string>((done) => setTimeout(() => done(settings.model), 2000))]);
	const stats = `${name} · ${seconds.toFixed(1)} s · ${result.tokens} tok · ${Math.round(result.tokPerSec)} tok/s`;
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
		// An HTML <img> rather than Markdown, for align="middle": a Markdown image sits on the
		// text baseline, so the logo stood higher than the text. Needs supportHtml on the body.
		this.header = `<img src="${icon.toString()}" width="24" height="24" align="middle"> **text2sql**`;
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
		const body = new vscode.MarkdownString(`${this.header} · _Explaining…_`);
		body.supportHtml = true;   // for the header's <img>
		this.current = { id, uri, selection, body };
		this.show();
		return id;
	}

	showText(id: number, text: string, stats: string) {
		if (this.current?.id !== id) { return; }
		const body = new vscode.MarkdownString(
			`${this.header} · _${escapeMarkdown(stats)}_\n\n${narrow(text)}\n\n` +
			`${commandLink('Insert as comment', 'text2sql.insertComment')} · ${commandLink('Copy', 'text2sql.copy')}`);
		body.isTrusted = { enabledCommands: ['text2sql.insertComment', 'text2sql.copy'] };
		body.supportHtml = true;   // for the header's <img>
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
export async function deactivate() {
	try { await started; } catch { /* nothing running */ }
	try { await client?.stop(); } catch { /* it never fully started */ }
}
