// The text2sql extension: a thin client for the Python language server in python/.
// All prompt and model work happens in Python; this file starts the server and shows its answers:
// an explanation of the highlighted SQL in a hover box, and autocomplete as gray text while typing.
// Explore, the page in the sidebar, is in explore.ts.

import { ChildProcess, execFile, spawn } from 'child_process';
import * as fs from 'fs';
import * as http from 'http';
import * as path from 'path';
import * as readline from 'readline';
import * as vscode from 'vscode';
import { LanguageClient, ServerOptions } from 'vscode-languageclient/node';
import { Databases, sqliteSchemaVersion } from './databases';
import { ASK_PROGRESS, Explore, EXPLORE_VIEW, ModelStatus } from './explore';
import { cancelInstall, pythonEnv } from './install';
import { Setup } from './setup';

// Must match EXPLAIN in python/src/text2sql/lsp.py. (The server can also stream progress, but
// a hover can't show it: every update re-runs VS Code's hover fade-in.)
const EXPLAIN = 'text2sql/explain';
const COMPLETE = 'text2sql/complete';   // same name in lsp.py

// How long typing must pause before we ask for a suggestion. My pick; lower feels faster but
// sends the model more requests that are dropped.
const TYPING_PAUSE_MS = 300;

// The files we work in: the client tells the server about these (open, edit, close), and only
// these get suggestions.
const FILES = [
	{ scheme: 'file', language: 'python' },
	{ scheme: 'file', language: 'typescript' },
	{ scheme: 'file', language: 'sql' },
];

let client: LanguageClient | undefined;
let started: Promise<void> = Promise.resolve();   // the latest start; restarts queue behind it
let problem: string | undefined;                  // why the server isn't running, shown in the hover
let output: vscode.LogOutputChannel;
let schemaWatcher: vscode.FileSystemWatcher | undefined;
let hover: HoverExplanation | undefined;
let llama: LlamaServer | undefined;
let explore: Explore | undefined;
let setup: Setup;
let databases: Databases;
let storage: vscode.ExtensionContext;
let lastSuggestError: string | undefined;         // so a repeated autocomplete problem is logged once

// Runs the first time a text2sql command is used, Explore opens, or a Python, TypeScript or SQL file opens
// (see activationEvents in package.json), so the lenses show up without a command first.
export function activate(context: vscode.ExtensionContext) {
	// One channel for the whole session, so each restart doesn't add another "text2sql" entry.
	output = vscode.window.createOutputChannel('text2sql', { log: true });
	storage = context;
	setup = new Setup(context, {
		python: pythonSource(),
		log: (line) => output.info(line),
		settings: () => {
			const config = vscode.workspace.getConfiguration('text2sql');
			const { modelsFile, model } = readSettings();
			return {
				ownPython: !!config.get<string>('pythonPath')?.trim(),
				ownLlama: config.get<string>('llamaServerPath')?.trim() ?? '',
				modelsFile,
				model,
			};
		},
		show: (page) => explore!.showSetup(page),
		saveModel,
		finished: () => { restartServer('setup finished'); llama!.update(); },
	});
	hover = new HoverExplanation(vscode.Uri.joinPath(context.extensionUri, 'media', 'mark.svg'));
	databases = new Databases(context, {
		settings: readSettings,
		changed: () => {
			explore!.clear();   // the rows on the page are from the other one
			restartServer('database changed');
		},
		listed: () => explore!.refresh(),
	});
	started = beginServer();   // the LSP handshake (initialize), in the background
	started.catch(() => { /* shown in the hover on the next Explain */ });
	explore = new Explore(vscode.Uri.joinPath(context.extensionUri, 'media'), {
		request,
		modelStatus,
		modelNames: () => modelNames(readSettings()),
		recommendedModel: () => vscode.workspace.getConfiguration('text2sql').inspect<string>('model')?.defaultValue ?? '',
		setModel,
		databases,
		setup: (message) => setup.receive(message),
		needsDownload: (name) => setup.missing(name),
		isOn,
		toggle,
		loadModel: () => llama!.need(),
	});
	setup.start();
	llama = new LlamaServer(() => explore!.updateModel());
	started.then(loadForSqlFile, () => { /* no server, so no use for the model */ });

	context.subscriptions.push(
		output,
		hover,
		llama,
		explore,
		{ dispose: () => schemaWatcher?.dispose() },
		vscode.workspace.onDidChangeConfiguration((e) => {
			if (e.affectsConfiguration('text2sql')) {
				restartServer('settings changed');
				llama!.update();   // so may the model
			}
		}),
		vscode.commands.registerCommand('text2sql.explainSelection', explainSelection),
		// The server's "Explain" lenses (above each SQL query) run this when clicked.
		vscode.commands.registerCommand('text2sql.explainRange', explainRange),
		vscode.commands.registerCommand('text2sql.chooseModel', chooseModel),
		vscode.commands.registerCommand('text2sql.toggle', toggle),
		vscode.window.onDidChangeActiveTextEditor(loadForSqlFile),
		vscode.window.registerWebviewViewProvider(EXPLORE_VIEW, explore),
		vscode.commands.registerCommand('text2sql.clearExplore', () => explore!.clear()),
		vscode.commands.registerCommand('text2sql.openExploreTab', () => explore!.openTab()),
		// The hover's links. There is only ever one explanation open, so they take no argument.
		vscode.commands.registerCommand('text2sql.insertComment', () => hover!.insertAsComment()),
		vscode.commands.registerCommand('text2sql.copy', () => hover!.copy()),
		// VS Code calls this after every keystroke, draws the gray text, and handles Tab.
		vscode.languages.registerInlineCompletionItemProvider(FILES, { provideInlineCompletionItems: suggest }),
	);
}

interface Settings {
	pythonPath: string;   // '' if there's none yet: setup hasn't been done
	pythonEnv: Record<string, string>;
	schemaPath: string;   // '' if unset
	dialect: string;
	model: string;
	modelsFile: string;   // '' if unset
	llamaServerPath: string;   // '' if there's none: the user starts llama-server
	modelFile: string;         // where Setup put the model, '' if it didn't
	serverUrl: string;
}

function readSettings(): Settings {
	const config = vscode.workspace.getConfiguration('text2sql');
	const get = (key: string) => (config.get<string>(key) ?? '').trim();
	const ownPython = resolvePath(get('pythonPath'), true);
	return {
		pythonPath: ownPython || (setup.python ?? ''),
		pythonEnv: ownPython ? {} : pythonEnv(pythonSource()),
		schemaPath: resolvePath(get('schemaPath'), false),
		dialect: get('dialect'),
		model: get('model'),
		modelsFile: resolvePath(get('modelsFile'), false),
		llamaServerPath: resolvePath(get('llamaServerPath'), true) || (setup.llama ?? ''),
		modelFile: setup.modelFile(get('model')) ?? '',
		serverUrl: get('serverUrl'),
	};
}

// Our python/ folder: inside the extension once it's packaged, next to it in the repo.
function pythonSource(): string {
	const inRepo = storage.extensionMode === vscode.ExtensionMode.Development;   // F5
	return path.join(storage.extensionPath, ...(inRepo ? ['..', '..', 'python'] : ['python']));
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
// With no usable database it doesn't start anything; it records why, for the hover.
async function beginServer(): Promise<void> {
	const s = readSettings();
	problem = undefined;
	if (!isOn()) {
		problem = 'text2sql is off. Click "text2sql: off" in the status bar to turn it on.';
		return;
	}
	if (!s.pythonPath) {
		problem = 'text2sql isn\'t set up yet. Click its icon in the sidebar to install it.';
		return;
	}
	const options = await databases.serverOptions();
	watchSchema();   // it may be another file now
	if ('problem' in options) {
		problem = options.problem;
		return;
	}
	await startClient(s, options.args, options.env);
}

async function startClient(s: Settings, database: string[], env: Record<string, string> = {}): Promise<void> {
	// How to start the server: the client runs this command and talks to it over stdin/stdout.
	const server: ServerOptions = {
		command: s.pythonPath,
		args: ['-m', 'text2sql.lsp', ...database, '--model', s.model, '--url', s.serverUrl, ...modelsFileArgs(s)],
		options: { env: { ...process.env, ...s.pythonEnv, ...env } },
	};
	client = new LanguageClient('text2sql', 'text2sql', server, {
		outputChannel: output,
		// The server needs these files' text to find the SQL in them, for the "Explain" lenses
		// and for autocomplete.
		documentSelector: FILES,
	});
	client.onNotification(ASK_PROGRESS, (p: { id: number; sql: string }) => explore!.progress(p));
	await client.start();
}

// The switch in the status bar. Off stops both servers: no model in GPU memory, no gray text, no
// Explain links. It stays off until it's turned on again, also after a restart.
function isOn(): boolean {
	return storage.globalState.get('on', true);
}

async function toggle() {
	await storage.globalState.update('on', !isOn());
	restartServer(isOn() ? 'turned on' : 'turned off');
	if (isOn()) { llama!.need(); } else { llama!.turnOff(); }
}

// The model takes up to 4 GB of GPU memory, so it's loaded when it's first needed: Explore opens, a
// .sql file is in front, someone clicks Explain, or types in a query in Python or TypeScript.
async function loadForSqlFile() {
	if (vscode.window.activeTextEditor?.document.languageId !== 'sql') { return; }
	try { await started; } catch { return; }
	if (!problem) { llama!.need(); }   // a problem: off, not set up, or no database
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
	explore?.refresh(true);   // it waits for the new server
}

// Send the Python server a request, once it's up. Throws a message to show the user as is.
async function request<T>(method: string, params: object, token?: vscode.CancellationToken): Promise<T> {
	await started;   // throws if the server failed to start
	if (problem || !client) { throw new Error(problem ?? 'The server is not running.'); }
	// Not (method, params, undefined): that sends a list of both instead of params.
	return token ? client.sendRequest<T>(method, params, token) : client.sendRequest<T>(method, params);
}

// Restart when the current database's tables change (the server reads them once, at startup). A
// SQLite file also changes whenever an app saves a row, and that doesn't matter here.
function watchSchema() {
	schemaWatcher?.dispose();
	schemaWatcher = undefined;
	const file = databases.currentFile();
	if (!file) { return; }
	let version = sqliteSchemaVersion(file);
	schemaWatcher = vscode.workspace.createFileSystemWatcher(new vscode.RelativePattern(vscode.Uri.file(path.dirname(file)), path.basename(file)));
	const restart = () => {
		const now = sqliteSchemaVersion(file);
		if (now !== undefined && now === version) { return; }
		version = now;
		restartServer('schema changed');
	};
	schemaWatcher.onDidChange(restart);
	schemaWatcher.onDidCreate(restart);
	schemaWatcher.onDidDelete(restart);
}

function modelsFileArgs(s: Settings): string[] {
	return s.modelsFile ? ['--models-file', s.modelsFile] : [];
}

// "text2sql: Choose Model": a list of the shipped models and the user's own. A Settings page
// dropdown can't do this, because its choices are fixed in package.json.
async function chooseModel() {
	const s = readSettings();
	let names: string[];
	try {
		names = await modelNames(s);
	} catch (e) {
		vscode.window.showErrorMessage(`text2sql: ${e instanceof Error ? e.message : String(e)}`);
		return;
	}
	const items = names.map((name) => ({ label: name, description: name === s.model ? 'current' : setup.missing(name) ? 'not installed' : undefined }));
	const picked = await vscode.window.showQuickPick(items, {
		title: 'Choose a model',
		placeHolder: s.llamaServerPath ? undefined : 'Must match the model llama-server has loaded',
	});
	if (picked) { await setModel(picked.label); }
}

async function setModel(name: string) {
	if (!isOn()) { await toggle(); }
	if (setup.missing(name)) {
		setup.open(name);
		await vscode.commands.executeCommand(`${EXPLORE_VIEW}.focus`);
		return;
	}
	await saveModel(name);
}

async function saveModel(name: string) {
	if (name === readSettings().model) {
		llama!.need(true);   // nothing to save, but if it failed to start, this tries again
		return;
	}
	// Save it where it's set now, or the old value there would win: the workspace's settings, or
	// else the user's. Saving restarts the server (onDidChangeConfiguration).
	const config = vscode.workspace.getConfiguration('text2sql');
	const inWorkspace = config.inspect('model')?.workspaceValue !== undefined;
	await config.update('model', name, inWorkspace ? vscode.ConfigurationTarget.Workspace : vscode.ConfigurationTarget.Global);
}

// Ask Python for the names (config.py prints them). Not the language server: it isn't running
// when no schema is set, or when the current model's name is wrong.
function modelNames(s: Settings): Promise<string[]> {
	if (!s.pythonPath) { return Promise.reject(new Error('Not set up yet. Click the text2sql icon in the sidebar to install it.')); }
	return new Promise((resolve, reject) => {
		const options = { timeout: 10_000, env: { ...process.env, ...s.pythonEnv } };
		execFile(s.pythonPath, ['-m', 'text2sql.config', ...modelsFileArgs(s)], options, (error, stdout, stderr) => {
			if (error) {
				// The last line of stderr says what went wrong; there's none if Python didn't start.
				reject(new Error(stderr.trim().split(/\r?\n/).pop() || error.message));
				return;
			}
			try { resolve(JSON.parse(stdout) as string[]); } catch (e) { reject(e); }
		});
	});
}

// What serve.py prints, one JSON line per change.
interface LlamaState {
	state: 'starting' | 'ready' | 'in_use' | 'failed';
	download?: boolean;
	model?: string | null;
	matches?: boolean | null;
	message?: string;
}

// Runs llama-server with the chosen model, if text2sql.llamaServerPath is set. The work is in
// serve.py; this starts it, stops it (by closing its stdin), and shows what it says.
class LlamaServer implements vscode.Disposable {
	private child?: ChildProcess;
	private running = '';                              // the command line child was started with
	private queue: Promise<void> = Promise.resolve();   // one start or stop at a time
	private status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left);
	private log = vscode.window.createOutputChannel('text2sql: llama-server');
	private loadingText = '';
	private needed = false;                            // until something needs the model, it's not loaded
	private waiting: (() => void)[] = [];              // for it to finish loading
	loading = false;
	failed = false;                                    // it crashed or couldn't start, and hasn't been started again

	constructor(private onChange: () => void) {
		this.status.command = 'text2sql.toggle';
		this.drawStatus();
	}

	get isNeeded(): boolean { return this.needed; }

	// Load the model if it isn't. again: also if it was needed before, and failed.
	need(again = false) {
		if (!isOn() || (this.needed && !again)) { return; }
		this.needed = true;
		this.update();
	}

	turnOff() {
		this.needed = false;
		this.update();
	}

	// Once it's done loading, or failed to.
	async loaded(): Promise<void> {
		await this.queue;
		if (this.loading) { await new Promise<void>((resolve) => this.waiting.push(resolve)); }
	}

	// Make what's running match the settings. Does nothing if it already does.
	update() {
		this.queue = this.queue.then(async () => {
			const s = readSettings();
			const args = ['-m', 'text2sql.serve', '--llama-server', s.llamaServerPath, '--model', s.model, '--url', s.serverUrl,
				...modelsFileArgs(s), ...(s.modelFile ? ['--model-file', s.modelFile] : [])];
			const wanted = this.needed && s.llamaServerPath && s.pythonPath ? JSON.stringify([s.pythonPath, ...args]) : '';
			if (this.child && this.running === wanted) { return; }
			await this.stopChild();
			if (wanted) {
				this.running = wanted;
				this.start(s, args);
			}
			this.drawStatus();
		});
	}

	private start(s: Settings, args: string[]) {
		const child = spawn(s.pythonPath, args, { windowsHide: true, env: { ...process.env, ...s.pythonEnv } });
		this.child = child;
		this.failed = false;
		this.setLoading(true, `loading ${s.model}`);
		const ended = (failed: boolean) => {
			if (this.child === child) {
				this.child = undefined;
				this.failed = failed;
				this.setLoading(false);
			}
		};
		child.on('error', (e) => { ended(true); this.showProblem(`can't run ${s.pythonPath}: ${e.message}`); });
		child.on('exit', (code) => ended(code !== 0));
		child.stderr.on('data', (data) => this.log.append(String(data)));
		readline.createInterface({ input: child.stdout }).on('line', (line) => {
			if (this.child !== child && this.child) { return; }   // from one we already replaced
			try { this.show(JSON.parse(line) as LlamaState, s.model); } catch { this.log.appendLine(line); }
		});
	}

	private show(now: LlamaState, model: string) {
		this.setLoading(now.state === 'starting', now.download
			? `loading ${model} (the first time, it downloads)` : `loading ${model}`);
		if (now.state === 'failed') { this.showProblem(now.message ?? 'llama-server failed'); }
		if (now.state === 'in_use' && now.matches === false) {
			vscode.window.showWarningMessage(`text2sql: llama-server is already running with ${now.model}, not ${model}. `
				+ 'Stop it, then choose the model again.');
		}
	}

	private setLoading(loading: boolean, text = '') {
		this.loading = loading;
		this.loadingText = text;
		this.drawStatus();
		if (!loading) { this.waiting.splice(0).forEach((done) => done()); }
		this.onChange();
	}

	private drawStatus() {
		if (setup.needed) { this.status.hide(); return; }
		this.status.text = !isOn() ? '$(circle-slash) text2sql: off'
			: this.loading ? `$(loading~spin) text2sql: ${this.loadingText}` : '$(database) text2sql: on';
		this.status.tooltip = !isOn() ? 'Click to turn on'
			: this.child ? 'Click to turn off and free the GPU memory' : 'The model loads when you need it. Click to turn off';
		this.status.show();
	}

	private async showProblem(message: string) {
		const open = 'Show Output';
		if (await vscode.window.showErrorMessage(`text2sql: ${message}`, open) === open) { this.log.show(); }
	}

	// Closing stdin tells serve.py to stop llama-server. Wait for it, so the port is free again.
	private async stopChild() {
		const child = this.child;
		if (!child) { return; }
		this.child = undefined;
		this.setLoading(false);
		if (child.exitCode !== null || child.pid === undefined) { return; }
		const exited = new Promise((done) => child.once('exit', done));
		child.stdin?.end();
		await exited;
	}

	stop(): Promise<void> {
		this.queue = this.queue.then(() => this.stopChild());
		return this.queue;
	}

	dispose() {
		this.child?.stdin?.end();   // in case deactivate didn't get to it
		this.status.dispose();
		this.log.dispose();
	}
}

// The name of the model llama-server has loaded, e.g. "qwen_lora-Q8_0". Never throws: it's '' if
// llama-server doesn't answer.
async function loadedModel(s: Settings): Promise<string> {
	try {
		const props = JSON.parse(await httpGet(`${s.serverUrl.replace(/\/+$/, '')}/props`, 1500)) as { model_path?: string };
		// model_path is a file path like "..\models\qwen_lora-Q8_0.gguf"; keep just the name.
		return (props.model_path ?? '').split(/[\\/]/).pop()!.replace(/\.gguf$/i, '');
	} catch {
		return '';
	}
}

async function modelLabel(s: Settings): Promise<string> {
	return await loadedModel(s) || s.model;
}

// For the top of the Explore page.
async function modelStatus(): Promise<ModelStatus> {
	const s = readSettings();
	const onDevice = /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])(:|\/|$)/i.test(s.serverUrl);
	const loaded = llama!.loading ? '' : await loadedModel(s);
	const status = llama!.loading ? 'loading' : loaded ? 'ready' : 'off';
	return { name: s.model, status, loaded, onDevice };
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

// Autocomplete: the gray text for the cursor's position, or nothing. VS Code cancels the token
// when the user types on: then we don't ask, or we drop the answer.
async function suggest(doc: vscode.TextDocument, pos: vscode.Position, context: vscode.InlineCompletionContext,
	token: vscode.CancellationToken): Promise<vscode.InlineCompletionItem[]> {
	// Automatic: wait for a pause in typing. Asked for by the user (Trigger Inline Suggestion): don't.
	if (context.triggerKind === vscode.InlineCompletionTriggerKind.Automatic) {
		await new Promise((done) => setTimeout(done, TYPING_PAUSE_MS));
	}
	if (token.isCancellationRequested || llama!.loading) { return []; }
	try {
		const result = await request<ModelResult | null>(COMPLETE, {
			uri: doc.uri.toString(),
			position: { line: pos.line, character: pos.character },
			modelOff: !llama!.isNeeded,
		}, token);
		lastSuggestError = undefined;
		if (result && !llama!.isNeeded) { llama!.need(); return []; }   // it's SQL, so load the model for next time
		// null: the cursor isn't in SQL.
		if (!result || !result.text.trim() || token.isCancellationRequested) { return []; }
		return [new vscode.InlineCompletionItem(result.text, new vscode.Range(pos, pos))];
	} catch (e) {
		// No popup: it would interrupt typing. The Output panel gets each new problem once.
		const message = e instanceof Error ? e.message : String(e);
		if (!token.isCancellationRequested && message !== lastSuggestError) {
			output.warn(`No suggestion: ${message}`);
			lastSuggestError = message;
		}
		return [];
	}
}

// The server's reply to text2sql/explain and text2sql/complete (see reply in lsp.py).
interface ModelResult {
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
	llama!.need(llama!.failed);   // if it crashed, start it again
	await llama!.loaded();
	const label = modelLabel(settings);   // asked alongside the explain request
	const result = await request<ModelResult>(EXPLAIN, {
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

// Runs when VS Code shuts the extension down: stop llama-server and the Python server with it.
export async function deactivate() {
	cancelInstall();
	await llama?.stop();
	try { await started; } catch { /* nothing running */ }
	try { await client?.stop(); } catch { /* it never fully started */ }
}
