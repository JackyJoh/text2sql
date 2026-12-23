// Setup: what a new user sees instead of Explore, until the extension has all it needs. The page is
// drawn by media/explore.js; the downloading is in install.ts.

import * as fs from 'fs';
import * as path from 'path';
import * as vscode from 'vscode';
import {
	allowInstall, cancelInstall, downloadModel, hasAnyInstall, installedLlama, installedModel, installedPython, installLlama, installPython, ModelDownload,
} from './install';

export interface SetupModel extends ModelDownload {
	name: string;    // must match models.json in the Python package
	title: string;
	note: string;
	vramBytes: number;   // GPU memory it takes while running, roughly
	recommended: boolean;
}

interface Step {
	name: string;
	status: 'waiting' | 'working' | 'done';
	note?: string;        // what it's doing now, like "Downloading Python"
	bytes?: number;       // downloaded so far, for a model
	totalBytes?: number;
}

// What the page shows.
export interface SetupPage {
	models: { name: string; title: string; note: string; bytes: number; vramBytes: number; ticked: boolean; file?: string }[];   // file: the user's own
	llama?: { file?: string };   // none if there's already one
	adding: boolean;       // just one more model: everything else is there
	steps?: Step[];        // none yet: the user is still choosing
	chosen?: string[];     // the models they picked
	error?: string;        // why the install stopped
}

export type SetupMessage =
	| { type: 'setup'; action: 'install'; models: string[] }
	| { type: 'setup'; action: 'cancel' | 'close' }
	| { type: 'setup'; action: 'pick' | 'unpick'; item: string };   // a model's name, or 'llama': use the user's own file, or don't

const HUGGING_FACE = 'https://huggingface.co/JackyJoh';

// Here and not read from models.json, because Python isn't installed yet when this shows.
const MODELS: SetupModel[] = [
	{
		name: 'qwen2.5-coder-3b-sql', title: 'Qwen 3B', note: 'Most accurate', vramBytes: 3.7e9, recommended: true,
		url: `${HUGGING_FACE}/Qwen2.5-Coder-3B-SQL/resolve/eff730381c68491bf3041046d2a528f0fc53b351/Qwen2.5-Coder-3B-SQL-Q8_0.gguf`,
		file: 'Qwen2.5-Coder-3B-SQL-Q8_0.gguf',
		bytes: 3285475648,
		sha256: '91a53ebea3d8b03b506f37b5d556702fcfda3435de0879dc093c296d2ca79990',
	},
	{
		name: 'cecil-400m-sql', title: 'Custom 400M', note: 'Faster, for simple queries', vramBytes: 1.5e9, recommended: false,
		url: `${HUGGING_FACE}/Cecil-400M-SQL/resolve/6ad43e7206399fd1be79afe06cb6c285a16b21e7/Cecil-400M-SQL-BF16.gguf`,
		file: 'Cecil-400M-SQL-BF16.gguf',
		bytes: 804229312,
		sha256: '948c7a813566cd3bede3054af4be3eaa3369e25a8f10ea0e32c1b000b8770647',
	},
];

// What Setup needs from the rest of the extension.
interface Host {
	python: string;   // our python/ folder
	log(line: string): void;
	settings(): { ownPython: boolean; ownLlama: string; modelsFile: string; model: string };
	show(page: SetupPage | undefined): void;   // undefined: back to Explore
	saveModel(name: string): Promise<void>;
	finished(): void;
}

export class Setup {
	private home: string;
	private adding?: string;   // the one model being added, if that's all
	private busy = false;

	constructor(private context: vscode.ExtensionContext, private host: Host) {
		this.home = context.globalStorageUri.fsPath;
	}

	get python() { return installedPython(this.home, this.host.python); }
	get llama() { return installedLlama(this.home); }

	// The file for one of our models: the user's own, or the one we downloaded.
	modelFile(name: string): string | undefined {
		const model = MODELS.find((m) => m.name === name);
		return model && (this.ownFile(name) ?? installedModel(this.home, model));
	}

	private ownFile(name: string): string | undefined {
		const file = this.context.globalState.get<string>(`modelFile:${name}`);
		return file && fs.existsSync(file) ? file : undefined;
	}

	// Someone who set their own Python did all this by hand, and may start llama-server themselves.
	get needed(): boolean {
		const s = this.host.settings();
		if (s.ownPython) { return false; }
		return !this.python || !(s.ownLlama || this.llama) || !(s.modelsFile || MODELS.some((m) => this.modelFile(m.name)));
	}

	// Called once, when the extension starts.
	start() {
		if (!this.needed) { return; }
		const s = this.host.settings();
		const has = hasAnyInstall(this.home);
		const hasModel = s.modelsFile || MODELS.some((m) => this.modelFile(m.name));
		// Set up before, and an update of the extension needs a newer Python or llama.cpp: just get it.
		if (has.python && (s.ownLlama || has.llama) && hasModel) { this.install([]); } else { this.open(); }
	}

	// Whether picking this model means downloading it first.
	missing(name: string): boolean {
		const s = this.host.settings();
		return !s.ownPython && !s.modelsFile && MODELS.some((m) => m.name === name) && !this.modelFile(name);
	}

	// Show the page: for everything, or for one more model.
	open(adding?: string) {
		if (this.busy) { return; }
		this.adding = adding;
		this.host.show(this.page());
	}

	private page(): SetupPage {
		const s = this.host.settings();
		return {
			models: MODELS.filter((m) => !this.adding || m.name === this.adding).map((m) => ({
				name: m.name, title: m.title, note: m.note, bytes: m.bytes, vramBytes: m.vramBytes,
				ticked: m.recommended || m.name === this.adding, file: this.ownFile(m.name),
			})),
			llama: this.adding || this.llama ? undefined : { file: s.ownLlama || undefined },
			adding: !!this.adding,
		};
	}

	receive(message: SetupMessage) {
		switch (message.action) {
			case 'install': this.install(message.models); break;
			case 'cancel': cancelInstall(); break;
			case 'close': this.back(); break;
			case 'pick': this.pick(message.item); break;
			case 'unpick': this.save(message.item, undefined); break;
		}
	}

	// To Explore if that already works, or else to choosing what to install.
	private back() {
		if (this.busy) { return; }
		if (this.adding) { this.host.show(undefined); } else { this.open(); }
	}

	private async pick(item: string) {
		const isLlama = item === 'llama';
		const picked = await vscode.window.showOpenDialog({
			title: isLlama ? 'Choose llama-server.exe' : 'Choose the model\'s .gguf file',
			filters: isLlama ? { 'llama-server': ['exe'] } : { 'GGUF model': ['gguf'] },
		});
		const file = picked?.[0]?.fsPath;
		if (!file) { return; }
		if (isLlama && !/^llama-server\.exe$/i.test(path.basename(file))) {
			vscode.window.showErrorMessage(`text2sql: ${path.basename(file)} isn't llama-server.exe. It's in the folder where you unzipped llama.cpp.`);
			return;
		}
		if (!isLlama && !isGguf(file)) {
			vscode.window.showErrorMessage(`text2sql: ${path.basename(file)} isn't a GGUF model.`);
			return;
		}
		await this.save(item, file);
	}

	// llama-server has a setting already. A model's file is remembered here.
	private async save(item: string, file: string | undefined) {
		if (item === 'llama') {
			await vscode.workspace.getConfiguration('text2sql').update('llamaServerPath', file, vscode.ConfigurationTarget.Global);
		} else {
			await this.context.globalState.update(`modelFile:${item}`, file);
		}
		if (!this.busy) { this.host.show(this.page()); }
	}

	// Install what isn't there yet. After a failure this carries on where it stopped.
	private async install(names: string[]) {
		if (this.busy) { return; }
		this.busy = true;
		allowInstall();
		const s = this.host.settings();
		const models = MODELS.filter((m) => names.includes(m.name));
		const steps: Step[] = [];
		const show = (error?: string) => this.host.show({ ...this.page(), steps, chosen: names, error });
		const work: (() => Promise<void>)[] = [];
		const add = (step: Step, run: (report: (note: string) => void) => Promise<void>) => {
			steps.push(step);
			work.push(() => run((note) => { step.note = note; show(); }));
		};
		if (!s.ownPython && !this.python) {
			add({ name: 'Python', status: 'waiting' }, (report) => installPython(this.home, this.host.python, this.host.log, report));
		}
		if (!s.ownLlama && !this.llama) {
			add({ name: 'llama.cpp', status: 'waiting' }, (report) => installLlama(this.home, this.host.log, report));
		}
		for (const m of models.filter((m) => !this.modelFile(m.name))) {
			const step: Step = { name: m.title, status: 'waiting', bytes: 0, totalBytes: m.bytes };
			add(step, (report) => downloadModel(this.home, m, this.host.log, (bytes) => { step.bytes = bytes; show(); }, report));
		}

		let cancelled = false;
		try {
			for (const [i, step] of steps.entries()) {
				step.status = 'working';
				show();
				await work[i]();
				step.status = 'done';
				show();
			}
		} catch (e) {
			const message = e instanceof Error ? e.message : String(e);
			this.host.log(message);
			cancelled = message === 'Cancelled.';
			if (!cancelled) { show(message); return; }
		} finally {
			this.busy = false;
		}
		if (cancelled) {
			this.back();
			return;
		}
		// Use a model they have, not the default one they didn't pick.
		const use = this.adding ?? (names.includes(s.model) || s.modelsFile ? undefined : models[0]?.name);   // none after an update
		if (use) { await this.host.saveModel(use); }
		this.adding = undefined;
		this.host.show(undefined);
		this.host.finished();
	}
}

// Every GGUF file starts with those four letters.
function isGguf(file: string): boolean {
	const start = Buffer.alloc(4);
	const fd = fs.openSync(file, 'r');
	try { fs.readSync(fd, start, 0, 4, 0); } finally { fs.closeSync(fd); }
	return start.toString('latin1') === 'GGUF';
}
