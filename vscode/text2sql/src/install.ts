// Downloads and installs what the extension needs: Python, llama.cpp and the models. Everything goes
// in the extension's own folder, so it doesn't touch a Python the user already has. setup.ts decides
// what to install. No vscode in here, so it can be run with plain node.

import { ChildProcess, spawn } from 'child_process';
import { createHash } from 'crypto';
import * as fs from 'fs';
import * as path from 'path';
import * as readline from 'readline';

// uv installs Python and packages. It's one small program that needs no Python itself.
const UV = {
	url: 'https://github.com/astral-sh/uv/releases/download/0.14.0/uv-x86_64-pc-windows-msvc.zip',
	sha256: '4599e5fcab7f4eb1c1524c2ead0a95f825971b5d32015cdc22477193b4b7e27f',
};
const PYTHON_VERSION = '3.12';

// The Vulkan build: one small download that works on NVIDIA, AMD and Intel, and falls back to the
// CPU. The CUDA one is about 700 MB and hardly faster on recent cards. Try a newer version before
// moving to it: some after this one are reported to be much slower on older NVIDIA cards
// (llama.cpp issue 34640).
const LLAMA = {
	version: 'b12966',
	url: 'https://github.com/ggml-org/llama.cpp/releases/download/b12966/llama-b12966-bin-win-vulkan-x64.zip',
	sha256: '5803fbd79b68de51b2ad75fa86002807c1d2112c43bba9fe3d4460a0afcbe5ff',
};

export interface ModelDownload {
	url: string;
	file: string;
	bytes: number;
	sha256: string;
}

type Log = (text: string) => void;

const children = new Set<ChildProcess>();
let cancelled = false;

// Stop what's being installed: its promise rejects. Call allowInstall before the next one.
export function cancelInstall() {
	cancelled = true;
	for (const child of children) { child.kill(); }
}

export function allowInstall() {
	cancelled = false;
}

// Python and llama.cpp each go in a folder named after what's in it, like "llama.cpp-b12966". When an
// extension update needs something newer, that gets a new folder, and the old one can stay in use
// in another window until it's cleaned up. The "done" file is written last, so an install that was
// cut off doesn't count.
const PYTHON = 'python-env-';
const LLAMA_CPP = 'llama.cpp-';

function isDone(folder: string): boolean {
	return fs.existsSync(path.join(folder, 'done'));
}

function finish(home: string, prefix: string, folder: string) {
	fs.writeFileSync(path.join(folder, 'done'), '');
	for (const name of fs.readdirSync(home)) {
		const old = path.join(home, name);
		if (name.startsWith(prefix) && old !== folder) {
			try { fs.rmSync(old, { recursive: true, force: true }); } catch { /* in use: it goes next time */ }
		}
	}
}

// Whether there's an older Python and llama.cpp, or a current one: this is an update, not a first install.
export function hasAnyInstall(home: string): { python: boolean; llama: boolean } {
	const names = fs.existsSync(home) ? fs.readdirSync(home) : [];
	const any = (prefix: string) => names.some((name) => name.startsWith(prefix) && isDone(path.join(home, name)));
	return { python: any(PYTHON), llama: any(LLAMA_CPP) };
}

// A folder for exactly these packages.
function pythonFolder(home: string, source: string): string {
	const packages = fs.readFileSync(path.join(source, 'requirements.txt'), 'utf8').replace(/\r/g, '');
	return path.join(home, PYTHON + createHash('sha256').update(PYTHON_VERSION + packages).digest('hex').slice(0, 8));
}

// Where the installed Python is, or undefined if there isn't one with the packages we need now.
export function installedPython(home: string, source: string): string | undefined {
	const folder = pythonFolder(home, source);
	return isDone(folder) ? pythonIn(folder) : undefined;
}

function pythonIn(folder: string): string {
	return path.join(folder, 'Scripts', 'python.exe');
}

// Our Python code isn't copied: it stays in the extension, and this tells Python where. So
// updating the extension updates it too.
export function pythonEnv(source: string): Record<string, string> {
	return { PYTHONPATH: path.join(source, 'src') };
}

// Install Python and the packages our code needs. source is our python/ folder. report gets what
// it's doing now, for the page; log gets every line, for the Output panel.
export async function installPython(home: string, source: string, log: Log, report: Log) {
	if (process.platform !== 'win32' || process.arch !== 'x64') {
		throw new Error('Setup only works on 64-bit Windows for now.');
	}
	const folder = pythonFolder(home, source);
	const temp = path.join(home, 'temp');
	fs.rmSync(temp, { recursive: true, force: true });
	fs.mkdirSync(temp, { recursive: true });
	try {
		report('Downloading installer');
		const zip = path.join(temp, 'uv.zip');
		await download(UV.url, zip, UV.sha256, log);
		await run(system('tar.exe'), ['-xf', zip, '-C', temp], {}, log);

		const uv = path.join(temp, 'uv.exe');
		const env = {
			UV_CACHE_DIR: path.join(temp, 'cache'),
			UV_PYTHON_INSTALL_DIR: path.join(home, 'python-base'),
			UV_PYTHON_INSTALL_REGISTRY: '0',   // don't list it as one of the user's Pythons
			UV_PYTHON_INSTALL_BIN: '0',        // or put it on their PATH
			UV_NO_CONFIG: '1',
			UV_NO_PROGRESS: '1',
		};
		report('Downloading Python');
		await run(uv, ['venv', folder, '--python', PYTHON_VERSION, '--managed-python', '--clear'], env, log);
		report('Downloading packages');
		let started = 0, finished = 0;   // uv only mentions the big ones, and downloads them all at once
		await run(uv, ['pip', 'install', '--python', pythonIn(folder), '--require-hashes', '-r', path.join(source, 'requirements.txt')], env, (line) => {
			log(line);
			if (/^\s*Downloading /.test(line)) { started++; }
			if (/^\s*Downloaded /.test(line)) { finished++; report(`Downloading packages (${finished} of ${started})`); }
			if (/^\s*Prepared /.test(line)) { report('Installing packages'); }
		});
		report('Checking');
		await run(pythonIn(folder), ['-c', 'import text2sql.lsp'], pythonEnv(source), log);   // does it work?
		finish(home, PYTHON, folder);
	} finally {
		// A virus scanner can hold on to a file for a moment. Leftovers go on the next install.
		try { fs.rmSync(temp, { recursive: true, force: true, maxRetries: 5 }); } catch { /* see above */ }
	}
}

// The same for llama-server.
export function installedLlama(home: string): string | undefined {
	const folder = path.join(home, LLAMA_CPP + LLAMA.version);
	return isDone(folder) ? path.join(folder, 'llama-server.exe') : undefined;
}

export async function installLlama(home: string, log: Log, report: Log) {
	// It needs Microsoft's C++ runtime. Most computers have it; without it, it just won't start.
	if (!['msvcp140.dll', 'vcruntime140.dll', 'vcruntime140_1.dll'].every((dll) => fs.existsSync(system(dll)))) {
		throw new Error('llama.cpp needs the Microsoft Visual C++ Redistributable. '
			+ 'Install it from https://aka.ms/vs/17/release/vc_redist.x64.exe, then try again.');
	}
	const folder = path.join(home, LLAMA_CPP + LLAMA.version);
	fs.rmSync(folder, { recursive: true, force: true });
	fs.mkdirSync(folder, { recursive: true });
	const zip = path.join(folder, 'llama.zip');
	report('Downloading');
	await download(LLAMA.url, zip, LLAMA.sha256, log);
	report('Unzipping');
	await run(system('tar.exe'), ['-xf', zip, '-C', folder], {}, log);
	fs.rmSync(zip, { force: true, maxRetries: 5 });
	finish(home, LLAMA_CPP, folder);
}

// Where a model is, or undefined if it hasn't been downloaded.
export function installedModel(home: string, model: ModelDownload): string | undefined {
	const file = path.join(home, 'models', model.file);
	return fs.existsSync(file) ? file : undefined;
}

// It has its real name only once it's complete and checked. Until then it's a .part file, which the
// next try carries on from.
export async function downloadModel(home: string, model: ModelDownload, log: Log, onBytes: (bytes: number) => void, report: Log) {
	const folder = path.join(home, 'models');
	const file = path.join(folder, model.file);
	const part = `${file}.part`;
	fs.mkdirSync(folder, { recursive: true });
	const { bavail, bsize } = fs.statfsSync(folder);
	if (bavail * bsize < model.bytes - sizeOf(part)) {
		throw new Error(`Not enough disk space: this needs ${((model.bytes - sizeOf(part)) / 1e9).toFixed(1)} GB.`);
	}
	const timer = setInterval(() => onBytes(sizeOf(part)), 500);
	try {
		await download(model.url, part, model.sha256, log, model.bytes, () => { clearInterval(timer); report('Checking'); });
	} finally {
		clearInterval(timer);
	}
	fs.renameSync(part, file);
}

function sizeOf(file: string): number {
	return fs.statSync(file, { throwIfNoEntry: false })?.size ?? 0;
}

// Download to a file, and check it's exactly the one we expect. If part of it is there already, only
// the rest is downloaded. With curl, which comes with Windows: Node's https hung in the F5 window,
// like fetch did (see httpGet in extension.ts). We never found out why; in a VS Code window opened
// without F5 it worked.
async function download(url: string, file: string, sha256: string, log: Log, bytes?: number, onChecking?: () => void) {
	const host = new URL(url).hostname;
	for (let left = 2; bytes === undefined || sizeOf(file) < bytes; left--) {
		try {
			await run(system('curl.exe'), ['--fail', '--location', '--silent', '--show-error', '--connect-timeout', '20',
				'--speed-limit', '1', '--speed-time', '60',   // give up after a minute of nothing
				'--continue-at', '-', '--output', file, url], {}, log);
			break;
		} catch (e) {
			if (cancelled) { throw e; }
			if (!left) {
				throw new Error(`Couldn't download from ${host}. Check your internet connection.\n${e instanceof Error ? e.message : e}`);
			}
		}
	}
	onChecking?.();
	const hash = createHash('sha256');
	for await (const chunk of fs.createReadStream(file)) { hash.update(chunk as Buffer); }
	if (hash.digest('hex') !== sha256) {
		fs.rmSync(file, { force: true });   // or the next try would carry on from it
		throw new Error(`The download from ${host} isn't the file we expected.`);
	}
}

// A program that comes with Windows. Not just its name: another one on the PATH may work differently.
function system(program: string): string {
	return path.join(process.env.SystemRoot ?? 'C:\\Windows', 'System32', program);
}

function run(program: string, args: string[], env: Record<string, string>, log: Log): Promise<void> {
	log(`${path.basename(program)} ${args.join(' ')}`);
	return new Promise((resolve, reject) => {
		if (cancelled) { reject(new Error('Cancelled.')); return; }
		const child = spawn(program, args, { env: { ...process.env, ...env }, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
		children.add(child);
		const errors: string[] = [];
		readline.createInterface({ input: child.stdout }).on('line', log);
		readline.createInterface({ input: child.stderr }).on('line', (line) => { log(line); errors.push(line); });
		child.on('error', reject);
		child.on('close', (code) => {
			children.delete(child);
			if (code === 0) { resolve(); return; }
			if (cancelled) { reject(new Error('Cancelled.')); return; }
			// uv's progress lines come before the error; the end is what went wrong.
			reject(new Error(errors.slice(-8).join('\n').trim() || `${path.basename(program)} stopped (code ${code}).`));
		});
	});
}
