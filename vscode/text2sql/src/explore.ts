// Explore: the page where you ask a question in English and get the query and its rows.
//
// The page (media/explore.html, .js, .css) is a webview: a small web page inside VS Code that can
// only talk to us by messages. It keeps nothing itself. Everything it shows is in `state` here, and
// every change sends it the whole state again, so closing and reopening it loses nothing.
// It can be open in the sidebar and in an editor tab at once; both show the same state.

import { randomBytes } from 'crypto';
import * as fs from 'fs';
import * as vscode from 'vscode';
import { Databases } from './databases';
import { SetupMessage, SetupPage } from './setup';

export const EXPLORE_VIEW = 'text2sql.explore';   // these two ids are also in package.json
const EXPLORE_TAB = 'text2sql.exploreTab';

// Must match the names in python/src/text2sql/lsp.py, which also documents the replies.
const DATABASE = 'text2sql/database';
const ASK = 'text2sql/ask';
const RUN = 'text2sql/run';
export const ASK_PROGRESS = 'text2sql/askProgress';

const MAX_HISTORY = 10;          // my pick
const CHECK_MODEL_MS = 5000;     // my pick: how often to look for a llama-server that isn't there yet

interface DatabaseInfo { name: string | null; dialect: string; examples: string[] }
interface Answer { sql: string; problem: string; cutOff: boolean; tokens: number; tokPerSec: number }
interface Result { columns: string[]; rows: (string | number | null)[][]; more: boolean; seconds: number; error: string; blocked: boolean }

export interface ModelStatus {
	name: string;          // from the settings
	status: 'loading' | 'ready' | 'off';
	loaded: string;        // the file llama-server has loaded, '' if not ready
	onDevice: boolean;
}

// One question, filled in as the answer comes: first the query, then the rows.
interface Run {
	id: number;
	question: string;
	phase: 'asking' | 'running' | 'done';
	partial?: string;      // the query so far, while asking
	answer?: Answer & { seconds: number; model: string };
	result?: Result;
	error?: string;        // there's no answer at all, and why
}

// What Explore needs from the rest of the extension.
export interface Backend {
	request<T>(method: string, params: object): Promise<T>;   // to the Python server
	modelStatus(): Promise<ModelStatus>;
	modelNames(): Promise<string[]>;
	recommendedModel(): string;
	setModel(name: string): Promise<void>;
	databases: Databases;
	setup(message: SetupMessage): void;   // a click on the setup page
	needsDownload(model: string): boolean;
	isOn(): boolean;       // the switch in the status bar
	toggle(): void;
	loadModel(): void;
}

type FromPage =
	| { type: 'ready' }
	| { type: 'ask'; question: string }
	| { type: 'show'; index: number }      // a question in the history
	| { type: 'forgetQuestion'; id: number }
	| { type: 'clearHistory' }
	| { type: 'setModel'; name: string }
	| { type: 'toggle' }
	| { type: 'copy'; text: string }
	| { type: 'openSettings' }
	| { type: 'useDatabase'; id: string }
	| { type: 'openFile' }
	| { type: 'connectPostgres' }
	| { type: 'renameDatabase'; id: string }
	| { type: 'forgetDatabase'; id: string }
	| SetupMessage;

export class Explore implements vscode.WebviewViewProvider, vscode.Disposable {
	private pages = new Set<vscode.Webview>();
	private tab?: vscode.WebviewPanel;
	private database?: DatabaseInfo;
	private problem = '';                  // why there's no database info, e.g. there's none
	private model?: ModelStatus;
	private models: string[] = [];
	private run?: Run;
	private history: Run[] = [];           // newest first
	private nextId = 1;
	private setup?: SetupPage;                 // while there is one, the page shows it instead of Explore
	private timer: NodeJS.Timeout;

	constructor(private media: vscode.Uri, private backend: Backend) {
		this.timer = setInterval(() => {
			if (this.pages.size && this.model?.status === 'off') { this.updateModel(); }
		}, CHECK_MODEL_MS);
	}

	// VS Code calls this when the sidebar opens. It throws the page away when the sidebar is hidden
	// or shows something else, and calls this again next time.
	resolveWebviewView(view: vscode.WebviewView) {
		this.addPage(view.webview, 'sidebar');
		view.onDidDispose(() => this.pages.delete(view.webview));
	}

	openTab() {
		if (this.tab) { this.tab.reveal(); return; }
		const tab = vscode.window.createWebviewPanel(EXPLORE_TAB, 'Explore', vscode.ViewColumn.Active);
		this.tab = tab;
		tab.iconPath = vscode.Uri.joinPath(this.media, 'icon.svg');
		this.addPage(tab.webview, 'tab');
		tab.onDidDispose(() => {
			this.pages.delete(tab.webview);
			this.tab = undefined;
		});
	}

	private addPage(page: vscode.Webview, place: 'sidebar' | 'tab') {
		page.options = { enableScripts: true, localResourceRoots: [this.media] };
		page.onDidReceiveMessage((message: FromPage) => this.receive(message));
		this.pages.add(page);
		page.html = this.html(page, place);
	}

	private html(page: vscode.Webview, place: string): string {
		const nonce = randomBytes(16).toString('hex');   // only the script with this number may run
		const values: Record<string, string> = {
			nonce,
			place,
			csp: `default-src 'none'; style-src ${page.cspSource}; script-src 'nonce-${nonce}'`,
			css: page.asWebviewUri(vscode.Uri.joinPath(this.media, 'explore.css')).toString(),
			js: page.asWebviewUri(vscode.Uri.joinPath(this.media, 'explore.js')).toString(),
		};
		const html = fs.readFileSync(vscode.Uri.joinPath(this.media, 'explore.html').fsPath, 'utf8');
		return html.replace(/\{\{(\w+)\}\}/g, (_, key: string) => values[key]);
	}

	private receive(message: FromPage) {
		switch (message.type) {
			case 'ready': this.show(); this.backend.loadModel(); this.refresh(); break;
			case 'toggle': this.backend.toggle(); break;
			case 'ask': this.ask(message.question.trim()); break;
			case 'show':
				if (!this.busy) { this.run = this.history[message.index]; this.show(); }
				break;
			case 'forgetQuestion': this.history = this.history.filter((r) => r.id !== message.id); this.show(); break;
			case 'clearHistory': this.history = []; this.show(); break;
			case 'setModel': this.backend.setModel(message.name); break;
			case 'copy': vscode.env.clipboard.writeText(message.text); break;
			case 'openSettings': vscode.commands.executeCommand('workbench.action.openSettings', 'text2sql.schemaPath'); break;
			case 'useDatabase': this.backend.databases.use(message.id); break;
			case 'openFile': this.backend.databases.openFile(); break;
			case 'connectPostgres': this.backend.databases.connectPostgres(); break;
			case 'renameDatabase': this.backend.databases.rename(message.id); break;
			case 'forgetDatabase': this.backend.databases.forget(message.id); break;
			case 'setup': this.backend.setup(message); break;
		}
	}

	private get busy(): boolean {
		return this.run !== undefined && this.run.phase !== 'done';
	}

	private show() {
		const state = {
			setup: this.setup,
			on: this.backend.isOn(),
			database: this.database,
			databases: this.backend.databases.menu(),
			problem: this.problem,
			model: this.model,
			models: this.models.map((name) => ({
				name,
				recommended: name === this.backend.recommendedModel(),
				download: this.backend.needsDownload(name),
			})),
			run: this.run,
			history: this.history.map((r) => ({
				id: r.id,
				question: r.question,
				current: r === this.run,
				outcome: r.result?.blocked ? 'blocked' : r.error || r.result?.error ? 'failed' : 'ok',
				rows: r.result && !r.result.error ? r.result.rows.length : undefined,
				more: r.result?.more,
			})),
		};
		for (const page of this.pages) { page.postMessage(state); }
	}

	// Read the database and the model again: the page just opened, or the settings changed.
	async refresh(restarted = false) {
		if (!this.pages.size) { return; }
		if (restarted) {
			this.database = undefined;   // the page says "Starting…" until we know
			this.problem = '';
			this.show();
		}
		this.updateModel();
		this.backend.databases.find().then(() => this.show());
		this.backend.modelNames().then((names) => { this.models = names; this.show(); }, () => { /* Choose Model reports this */ });
		try {
			this.database = await this.backend.request<DatabaseInfo>(DATABASE, {});
			this.problem = '';
		} catch (e) {
			this.database = undefined;
			this.problem = messageOf(e);
		}
		this.show();
	}

	async updateModel() {
		if (!this.pages.size) { return; }
		this.model = await this.backend.modelStatus();
		this.show();
	}

	private async ask(question: string) {
		if (!question || this.busy) { return; }
		const run: Run = { id: this.nextId++, question, phase: 'asking' };
		this.run = run;
		this.show();
		try {
			const start = performance.now();
			const answer = await this.backend.request<Answer>(ASK, { question, id: run.id });
			run.answer = { ...answer, seconds: (performance.now() - start) / 1000, model: this.model?.loaded || this.model?.name || '' };
			// A query that's cut off could still run, and quietly answer a different question.
			if (answer.sql && !answer.cutOff && this.database?.name) {
				run.phase = 'running';
				this.show();
				run.result = await this.backend.request<Result>(RUN, { sql: answer.sql });
			}
		} catch (e) {
			run.error = messageOf(e);
			this.updateModel();   // it may have stopped
		}
		run.phase = 'done';
		if (!run.answer?.sql && !run.error) { run.error = run.answer?.problem; }
		this.history = [run, ...this.history].slice(0, MAX_HISTORY);
		this.show();
	}

	// The model wrote a bit more. Only the query is sent, not the whole state: this comes about 100
	// times a second.
	progress({ id, sql }: { id: number; sql: string }) {
		if (this.run?.id !== id || this.run.phase !== 'asking') { return; }
		this.run.partial = sql;
		for (const page of this.pages) { page.postMessage({ partial: sql }); }
	}

	// Show the setup page, or Explore again when there's no setup.
	showSetup(setup: SetupPage | undefined) {
		this.setup = setup;
		this.show();
	}

	// The button at the top of the page. The history stays.
	clear() {
		if (this.busy) { return; }
		this.run = undefined;
		this.show();
		for (const page of this.pages) { page.postMessage({ clear: true }); }
	}

	dispose() {
		clearInterval(this.timer);
		this.tab?.dispose();
	}
}

function messageOf(e: unknown): string {
	return e instanceof Error ? e.message : String(e);
}
