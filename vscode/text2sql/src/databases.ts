// Which database we work on: the schema file from the settings, a SQLite file in the open folder, a
// SQLite file from elsewhere, or a Postgres database. Explore's menu lists them. Autocomplete and
// Explain use the same one. The choice is remembered for each folder.

import { execFile } from 'child_process';
import * as fs from 'fs';
import * as path from 'path';
import * as vscode from 'vscode';

const POSTGRES_URL = 'TEXT2SQL_POSTGRES_URL';   // same name in postgres.py

const SQLITE_FILES = '**/*.{db,db3,sqlite,sqlite3}';
const NOT_IN = '**/{node_modules,.venv,venv,site-packages,.git}/**';
const MAX_FOUND = 20;   // my pick

export interface Database {
	id: string;       // 'file' for the one in the settings, a path, or "me@localhost:5432/shop"
	name: string;     // "shop.db", "shop", or what the user called it
	where: string;    // its folder or server, to tell two with the same name apart
	kind: 'file' | 'sqlite' | 'postgres';
	saved: boolean;   // the user added it, so they can take it off the list
}

// What Explore shows.
export interface DatabaseMenu {
	current: string;   // an id, '' if there's none
	all: Database[];
}

interface Host {
	settings(): { schemaPath: string; dialect: string; pythonPath: string; pythonEnv: Record<string, string> };
	changed(): void;    // another one is in use now, or the same one should be read again
	listed(): void;     // only the list changed
}

export class Databases {
	private found: Database[] = [];

	constructor(private context: vscode.ExtensionContext, private host: Host) { }

	menu(): DatabaseMenu {
		const { schemaPath } = this.host.settings();
		const all: Database[] = [];
		if (schemaPath) {
			all.push({ id: 'file', name: path.basename(schemaPath), where: path.dirname(schemaPath), kind: 'file', saved: false });
		}
		for (const d of [...this.found, ...this.saved]) {
			const same = d.kind === 'sqlite' && (isSamePath(d.id, schemaPath) || all.some((a) => isSamePath(a.id, d.id)));
			if (!same) { all.push(d); }
		}
		const chosen = this.context.workspaceState.get<string>('database');
		const current = all.find((d) => d.id === chosen) ?? all.find((d) => d.id === 'file');
		return { current: current?.id ?? '', all };
	}

	private get saved(): Database[] {
		return this.context.workspaceState.get<Database[]>('databases', []).filter((d) => d.kind !== 'sqlite' || fs.existsSync(d.id));
	}

	// Look for SQLite files in the open folder, however deep.
	async find() {
		const files = await vscode.workspace.findFiles(SQLITE_FILES, NOT_IN, MAX_FOUND);
		this.found = files.map((f) => f.fsPath).filter((f) => sqliteSchemaVersion(f) !== undefined)
			.sort((a, b) => a.split(path.sep).length - b.split(path.sep).length || a.localeCompare(b))
			.map((f) => sqlite(f, false));
	}

	// What to start the Python server with, or why that's not possible.
	async serverOptions(): Promise<{ args: string[]; env: Record<string, string> } | { problem: string }> {
		await this.find();
		let { current } = this.menu();
		if (!current && this.found.length === 1) {   // there's nothing to choose
			current = this.found[0].id;
			await this.context.workspaceState.update('database', current);
		}
		const database = this.menu().all.find((d) => d.id === current);
		if (!database) { return { problem: 'No database yet. Click the text2sql icon in the sidebar to choose one.' }; }
		if (database.kind === 'postgres') {
			const address = await this.context.secrets.get(this.secretKey(database.id));
			return address ? { args: [], env: { [POSTGRES_URL]: address } }
				: { problem: `The address of ${database.name} is gone. Connect to it again.` };
		}
		const { schemaPath, dialect } = this.host.settings();
		const file = database.kind === 'file' ? schemaPath : database.id;
		if (!fs.existsSync(file)) { return { problem: `File not found: ${file}` }; }
		return { args: ['--schema', file, '--dialect', database.kind === 'file' ? dialect : 'sqlite'], env: {} };
	}

	// The file whose changes matter, if it's a file.
	currentFile(): string | undefined {
		const { current, all } = this.menu();
		const database = all.find((d) => d.id === current);
		return database?.kind === 'file' ? this.host.settings().schemaPath : database?.kind === 'sqlite' ? database.id : undefined;
	}

	async use(id: string) {
		await this.context.workspaceState.update('database', id);
		this.host.changed();
	}

	async openFile() {
		const picked = await vscode.window.showOpenDialog({
			title: 'Open a SQLite file',
			filters: { 'SQLite': ['db', 'db3', 'sqlite', 'sqlite3'], 'All files': ['*'] },
		});
		const file = picked?.[0]?.fsPath;
		if (!file) { return; }
		if (sqliteSchemaVersion(file) === undefined) {
			vscode.window.showErrorMessage(`text2sql: ${path.basename(file)} isn't a SQLite database.`);
			return;
		}
		// It may be on the list already.
		const listed = this.menu().all.find((d) => isSamePath(d.id, file));
		if (!listed) { await this.save(sqlite(file, true)); }
		await this.use(listed?.id ?? file);
	}

	async connectPostgres(typed = '') {
		const address = (await vscode.window.showInputBox({
			title: 'Connect to Postgres',
			value: typed,
			placeHolder: 'postgresql://user:password@localhost:5432/shop',
			prompt: 'The address is kept in VS Code\'s secret storage, not in your settings.',
			ignoreFocusOut: true,
			validateInput: (text) => /^\s*postgres(ql)?(\+\w+)?:\/\//.test(text) ? undefined : 'It starts with postgresql://',
		}))?.trim();
		if (!address) { return; }

		const { name, server, error } = await vscode.window.withProgress(
			{ location: vscode.ProgressLocation.Notification, title: 'text2sql: connecting…' }, () => this.tryPostgres(address));
		if (!name || !server) {
			const again = 'Edit address';
			if (await vscode.window.showErrorMessage(`text2sql: ${error}`, again) === again) { await this.connectPostgres(address); }
			return;
		}
		// The same database again, maybe with a new password, takes the old one's place.
		const id = `${server}/${name}`;
		await this.context.secrets.store(this.secretKey(id), address);
		const before = this.saved.find((d) => d.id === id)?.name;
		await this.save({ id, name: await this.askName(before ?? name) ?? before ?? name, where: server, kind: 'postgres', saved: true });
		await this.use(id);
	}

	// Only the name on the list. The database itself keeps its own.
	async rename(id: string) {
		const name = await this.askName(this.saved.find((d) => d.id === id)?.name ?? '');
		if (!name) { return; }
		await this.context.workspaceState.update('databases', this.saved.map((d) => d.id === id ? { ...d, name } : d));
		this.host.listed();
	}

	// undefined if they press Escape or leave it empty.
	private async askName(name: string): Promise<string | undefined> {
		const typed = await vscode.window.showInputBox({
			title: 'Name this database',
			value: name,
			prompt: 'Only changes the name in text2sql\'s list.',
			ignoreFocusOut: true,
		});
		return typed?.trim() || undefined;
	}

	// Ask Python whether the address works (main in postgres.py), before saving it.
	private tryPostgres(address: string): Promise<{ name?: string; server?: string; error?: string }> {
		return new Promise((resolve) => {
			const { pythonPath, pythonEnv } = this.host.settings();
			const options = { timeout: 30_000, env: { ...process.env, ...pythonEnv, [POSTGRES_URL]: address } };
			execFile(pythonPath, ['-m', 'text2sql.postgres'], options, (error, stdout, stderr) => {
				try {
					resolve(JSON.parse(stdout) as object);
				} catch {
					resolve({ error: stderr.trim().split(/\r?\n/).pop() || error?.message || 'no answer' });
				}
			});
		});
	}

	private async save(database: Database) {
		await this.context.workspaceState.update('databases', [...this.saved.filter((d) => d.id !== database.id), database]);
	}

	async forget(id: string) {
		const wasCurrent = this.menu().current === id;
		await this.context.secrets.delete(this.secretKey(id));
		await this.context.workspaceState.update('databases', this.saved.filter((d) => d.id !== id));
		if (wasCurrent) { await this.use(''); } else { this.host.listed(); }
	}

	// An address has a password in it, so it's in VS Code's secret storage, not in the settings.
	private secretKey(id: string): string {
		return `postgres:${vscode.workspace.workspaceFolders?.[0]?.uri.toString() ?? ''}:${id}`;
	}
}

function sqlite(file: string, saved: boolean): Database {
	return { id: file, name: path.basename(file), where: vscode.workspace.asRelativePath(path.dirname(file)), kind: 'sqlite', saved };
}

function isSamePath(a: string, b: string): boolean {
	return !!a && !!b && path.normalize(a).toLowerCase() === path.normalize(b).toLowerCase();
}

// A number SQLite keeps at the start of the file and changes whenever a table does. So we can tell a
// new column from an app just saving rows. undefined if it isn't a SQLite file.
export function sqliteSchemaVersion(file: string): string | undefined {
	const start = Buffer.alloc(44);
	try {
		const fd = fs.openSync(file, 'r');
		try { fs.readSync(fd, start, 0, 44, 0); } finally { fs.closeSync(fd); }
	} catch {
		return undefined;
	}
	return start.toString('latin1', 0, 16) === 'SQLite format 3\0' ? start.toString('hex', 40) : undefined;
}
