// Draws Explore's page from the state explore.ts sends, and tells it what the user does.
// @ts-check
(() => {
	// @ts-ignore: VS Code adds this function to the page
	const vscode = acquireVsCodeApi();
	const $ = (/** @type {string} */ id) => /** @type {HTMLElement} */ (document.getElementById(id));
	const question = /** @type {HTMLTextAreaElement} */ ($('question'));
	const runButton = /** @type {HTMLButtonElement} */ ($('run'));

	const KEYWORDS = new Set(('SELECT FROM WHERE JOIN LEFT RIGHT INNER OUTER FULL CROSS NATURAL ON USING GROUP BY ORDER LIMIT '
		+ 'OFFSET AS AND OR NOT IN IS NULL DISTINCT HAVING DESC ASC CASE WHEN THEN ELSE END INTERVAL WITH RECURSIVE UNION ALL '
		+ 'INTERSECT EXCEPT EXISTS BETWEEN LIKE ILIKE GLOB OVER PARTITION ROWS PRECEDING FOLLOWING CURRENT ROW UNBOUNDED NULLS '
		+ 'FIRST LAST FILTER INSERT INTO VALUES UPDATE SET DELETE CREATE TABLE DROP ALTER RETURNING TRUE FALSE').split(' '));

	/** @type {any} */
	let state;                 // the latest from explore.ts
	let open = '';             // the id of the menu that's open: 'database', 'models' or ''
	let drawnAnswer = '';      // what #answer shows now
	let drawnSetup = '';       // what #setup shows now
	/** @type {HTMLElement | undefined} */
	let stepList;              // the rows of the install, while it runs
	/** @type {Record<string, boolean>} */
	const ticks = {};          // the models the user ticked or unticked in setup

	// The sidebar hides the query, to leave room for the rows. The tab has room for both.
	const inTab = document.body.dataset.place === 'tab';
	// What this page remembers itself. VS Code gives it back if the page is closed and reopened.
	const saved = { question: '', showQuery: false, showHistory: true, lastAsked: '', ...vscode.getState() };
	const save = (/** @type {object} */ changes) => vscode.setState(Object.assign(saved, changes));
	const showsQuery = () => inTab || saved.showQuery;

	/** An element with a class, holding text and other elements. Text is never read as HTML.
	 * @param {string} tag @param {string} cls @param {...(Node | string | false | undefined)} children */
	function el(tag, cls, ...children) {
		const e = document.createElement(tag);
		if (cls) { e.className = cls; }
		for (const child of children) { if (child) { e.append(child); } }
		return e;
	}
	/** @param {string} cls @param {() => void} onClick @param {...(Node | string | false | undefined)} children */
	function button(cls, onClick, ...children) {
		const b = /** @type {HTMLButtonElement} */ (el('button', cls, ...children));
		b.addEventListener('click', onClick);
		return b;
	}
	const downArrow = () => icon('M3.5 6L8 10.5 12.5 6');
	const pencil = () => icon('M3 13l.7-3L10.5 3.2l2.3 2.3L6 12.3z');
	/** @param {string} shape */
	function icon(shape) {
		const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
		svg.setAttribute('viewBox', '0 0 16 16');
		svg.setAttribute('class', 'icon');
		svg.setAttribute('aria-hidden', 'true');
		const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
		path.setAttribute('d', shape);
		svg.append(path);
		return svg;
	}

	const busy = () => state?.run && state.run.phase !== 'done';
	const canAsk = () => state?.database && state.model?.status !== 'loading' && !busy();

	function ask() {
		const text = question.value.trim();
		if (text && canAsk()) { vscode.postMessage({ type: 'ask', question: text }); }
	}
	/** @param {string} text */
	function setQuestion(text) {
		question.value = text;
		save({ question: text });
		drawRunButton();
	}
	function drawRunButton() {
		runButton.disabled = !question.value.trim() || !canAsk();
	}

	function draw() {
		$('setup').hidden = !state.setup;
		$('explore').hidden = !!state.setup;
		if (state.setup) { drawSetup(state.setup); return; }
		drawnSetup = '';
		stepList = undefined;
		const { database, model, models, run, history } = state;
		drawDatabases(state.databases);
		$('readonly').hidden = !database?.name;
		if (model) { drawModels(model, models); }
		// A new question, maybe asked on the other page or picked from the history.
		if (run && run.question !== saved.lastAsked) {
			save({ lastAsked: run.question });
			setQuestion(run.question);
		}
		drawRunButton();
		drawQuery(run);
		drawAnswer();
		drawHistory(history);
	}

	const setupMessage = (/** @type {object} */ message) => vscode.postMessage({ type: 'setup', ...message });

	/** @param {any} setup */
	function drawSetup(setup) {
		// Only when it changed: drawing it again would take the focus away.
		const now = JSON.stringify(setup);
		if (now === drawnSetup) { return; }
		drawnSetup = now;
		if (setup.error) {
			stepList = undefined;
			$('setup').replaceChildren(el('h1', '', 'Install failed'), el('p', 'error message', setup.error),
				el('div', 'setup-buttons', button('setup-button', () => setupMessage({ action: 'install', models: setup.chosen }), 'Try again'), closeButton(setup)));
			return;
		}
		if (setup.steps) {
			if (!stepList) {   // once, so a click on Cancel isn't lost when the numbers change
				stepList = el('div', '');
				$('setup').replaceChildren(el('h1', '', 'Installing'), el('p', '', 'Keep VS Code open until this finishes.'), stepList,
					button('link', () => setupMessage({ action: 'cancel' }), 'Cancel'));
			}
			stepList.replaceChildren(...setup.steps.map(drawStep));
			return;
		}
		stepList = undefined;
		const start = button('setup-button', () => {
			start.disabled = true;
			setupMessage({ action: 'install', models: setup.models.filter(isTicked).map((/** @type {any} */ m) => m.name) });
		}, 'Install');
		const update = () => { start.disabled = !setup.models.some(isTicked); };
		$('setup').replaceChildren(
			el('h1', '', 'Setup'),
			el('p', '', setup.adding ? 'This model isn\'t installed yet.' : 'Select the models to install. Python and llama.cpp will be installed with them.'),
			...setup.models.map((/** @type {any} */ m) => drawChoice(m, update)),
			...(setup.llama ? [drawLlama(setup.llama)] : []),
			el('div', 'setup-buttons', start, closeButton(setup)));
		update();
	}
	/** Back to Explore if that already works, or from an error to the choices. @param {any} setup */
	function closeButton(setup) {
		return (setup.adding || setup.error) && button('link', () => setupMessage({ action: 'close' }), 'Back');
	}
	/** What the user ticked, or else what we suggest. Their own file counts as a tick. @param {any} m */
	function isTicked(m) {
		return ticks[m.name] ?? (m.ticked || !!m.file);
	}
	/** @param {any} m @param {() => void} update */
	function drawChoice(m, update) {
		const box = /** @type {HTMLInputElement} */ (el('input', ''));
		box.type = 'checkbox';
		box.checked = isTicked(m);
		box.addEventListener('change', () => { ticks[m.name] = box.checked; update(); });
		return el('div', 'item',
			el('label', 'choice', box, el('span', '', m.title), el('span', 'right muted', m.file ? 'Your file' : `${gigabytes(m.bytes)} GB download`),
				el('span', 'note muted', m.note), el('span', 'right muted', `~${gigabytes(m.vramBytes)} GB VRAM`)),
			drawOwnFile(m.name, m.file, () => { delete ticks[m.name]; }));
	}
	/** @param {{file?: string}} llama */
	function drawLlama({ file }) {
		return el('div', 'item',
			el('div', 'choice', el('span', 'no-box'), el('span', '', 'llama.cpp'), el('span', 'right muted', file ? 'Your file' : '40 MB download'),
				el('span', 'note muted', 'Runs the models')),
			drawOwnFile('llama', file, () => { }));
	}
	/** The line to use a file they already have. @param {string} item @param {string | undefined} file @param {() => void} onPick */
	function drawOwnFile(item, file, onPick) {
		if (!file) { return el('div', 'own', button('link', () => { onPick(); setupMessage({ action: 'pick', item }); }, 'I already have it…')); }
		const name = el('span', 'muted', file.split(/[\\/]/).pop());
		name.title = file;
		return el('div', 'own', name, button('link', () => setupMessage({ action: 'unpick', item }), 'Download instead'));
	}
	/** @param {any} step */
	function drawStep({ name, status, note: doing, bytes, totalBytes }) {
		const working = status === 'working';
		const note = status === 'done' ? 'Done' : !working ? '' : doing || (totalBytes ? `${gigabytes(bytes)} of ${gigabytes(totalBytes)} GB` : 'Installing');
		const row = el('div', 'step', el('div', status === 'waiting' ? 'muted' : '', el('span', '', name), el('span', 'muted', note)));
		if (working && totalBytes && !doing) {
			const bar = /** @type {HTMLProgressElement} */ (el('progress', ''));
			bar.max = totalBytes;
			bar.value = bytes;
			bar.setAttribute('aria-label', name);
			row.append(bar);
		}
		return row;
	}
	const gigabytes = (/** @type {number} */ bytes) => (bytes / 1e9).toFixed(1);

	function drawAnswer() {
		const { database, model, run } = state;
		// Only when it changed: drawing it again would scroll the rows back to the top.
		const answer = JSON.stringify([run, database, state.problem, model?.status, state.databases, state.on]);
		if (answer === drawnAnswer) { return; }
		drawnAnswer = answer;
		$('answer').replaceChildren(...(run?.error ? [] : drawModelProblem(model)), ...(run && !state.problem ? drawRun(run) : drawStart(database)));
	}

	/** A name that opens a menu. Picking an item sends its message; its pencil and ×, if it has them,
	 * send rename and remove.
	 * @param {string} id @param {string} name @param {string} title
	 * @param {{text: string, note?: string, message: object, rename?: object, remove?: object}[]} items */
	function drawPicker(id, name, title, items) {
		const toggle = button('picked', () => { open = open === id ? '' : id; draw(); }, el('span', '', name), downArrow());
		toggle.title = title;
		toggle.setAttribute('aria-expanded', String(open === id));
		$(id).replaceChildren(toggle, ...(open === id ? [el('div', 'menu', ...items.map((item) =>
			el('div', '', button('', () => { open = ''; vscode.postMessage(item.message); draw(); },
				el('span', '', item.text), el('span', 'muted', item.note)), item.rename && renameButton(item.text, item.rename),
				item.remove && removeButton(item.text, item.remove))))] : []));
	}
	/** @param {string} name @param {object} message */
	function renameButton(name, message) {
		const b = button('remove', () => { open = ''; vscode.postMessage(message); draw(); }, pencil());
		b.title = `Rename ${name}`;
		b.setAttribute('aria-label', b.title);
		return b;
	}
	/** @param {string} name @param {object} message */
	function removeButton(name, message) {
		const b = button('remove', () => vscode.postMessage(message), '×');
		b.title = `Remove ${name} from this list`;
		b.setAttribute('aria-label', b.title);
		return b;
	}

	/** @param {any} model @param {{name: string, recommended: boolean, download: boolean}[]} models */
	function drawModels(model, models) {
		drawPicker('models', model.name, model.loaded ? `Loaded: ${model.loaded}` : 'Switch model', [...models.map((m) => ({
			text: m.name,
			note: m.name === model.name ? 'current' : m.download ? 'download' : m.recommended ? 'recommended' : '',
			message: { type: 'setModel', name: m.name },
		})), { text: state.on ? 'Turn off' : 'Turn on', message: { type: 'toggle' } }]);
	}

	/** @typedef {{id: string, name: string, where: string, kind: string, saved: boolean}} Database */
	/** @param {{current: string, all: Database[]}} databases */
	function drawDatabases({ current, all }) {
		drawPicker('database', all.find((d) => d.id === current)?.name ?? 'No database', 'Switch database', [
			...all.map((d) => ({
				text: d.name,
				// Two called "shop": say where each one is.
				note: d.id === current ? 'current' : all.some((other) => other !== d && other.name === d.name) ? d.where : '',
				message: { type: 'useDatabase', id: d.id },
				rename: d.kind === 'postgres' ? { type: 'renameDatabase', id: d.id } : undefined,
				remove: d.saved ? { type: 'forgetDatabase', id: d.id } : undefined,
			})),
			{ text: 'Open SQLite file…', message: { type: 'openFile' } },
			{ text: 'Connect to Postgres…', message: { type: 'connectPostgres' } },
		]);
	}

	/** No database yet: the ones we found, and how to add one. @param {Database[]} all */
	function drawChooseDatabase(all) {
		return [
			el('div', 'muted', all.length ? 'Choose a database to ask about.' : 'Connect a database to ask questions about it.'),
			...(all.length ? [el('div', '', ...all.map((d) => button('row', () => vscode.postMessage({ type: 'useDatabase', id: d.id }),
				el('span', '', d.name), el('span', 'muted', d.where))))] : []),
			el('div', 'links', openFile(), button('link', () => vscode.postMessage({ type: 'connectPostgres' }), 'Connect to Postgres…')),
		];
	}
	const openFile = () => button('link', () => vscode.postMessage({ type: 'openFile' }), 'Open SQLite file…');

	/** Nothing while it's running: that's how it should be. @param {any} model */
	function drawModelProblem(model) {
		if (!state.on) { return []; }
		if (model?.status === 'loading') { return [el('div', 'muted', `Loading ${model.name}…`)]; }
		if (model?.status === 'off') { return [el('div', 'warning', 'The model isn\'t running. To start it, pick it again from its menu above.')]; }
		return [];
	}

	/** Before the first question. @param {any} database */
	function drawStart(database) {
		if (!state.on) {
			return [message('muted', 'text2sql is off.', button('link', () => vscode.postMessage({ type: 'toggle' }), 'Turn on'))];
		}
		const { current: id, all } = state.databases;
		if (!id && state.problem) { return drawChooseDatabase(all); }
		if (state.problem) {
			return [message('error', state.problem, id === 'file' ? button('link', () => vscode.postMessage({ type: 'openSettings' }), 'Open setting')
				: button('link', () => vscode.postMessage({ type: 'useDatabase', id }), 'Try again'))];
		}
		if (!database) { return [el('div', 'muted', 'Starting…')]; }
		const parts = [];
		if (!database.name) {
			parts.push(message('muted', 'This is only a schema, so there are no rows to show.', openFile()));
		}
		if (database.examples.length) {
			parts.push(el('div', '', el('h2', '', 'Examples'), ...database.examples.map((/** @type {string} */ text) =>
				button('row', () => { setQuestion(text); ask(); }, el('span', '', text)))));
		}
		return parts;
	}

	/** @param {any} run */
	function drawRun(run) {
		const { answer, result } = run;
		const parts = [];
		if (run.phase === 'asking' && !(run.partial && showsQuery())) { parts.push(el('div', 'muted', 'Writing the query…')); }
		if (run.phase === 'running') { parts.push(el('div', 'muted', 'Running…')); }
		if (run.phase !== 'done') { return parts; }

		const retry = () => button('link', () => { setQuestion(run.question); ask(); }, 'Try again');
		if (run.error) {
			parts.push(message('error', run.error, retry()));
		} else if (result?.blocked) {
			parts.push(message('warning', 'Not run: Explore only reads data, and this query would change it.'));
		} else if (result?.error) {
			parts.push(message('error', result.error, retry()));
		} else if (result) {
			parts.push(drawRows(result));
		} else if (answer.problem) {
			parts.push(message('error', answer.problem, retry()));
		} else {
			parts.push(message('muted', 'Not run: there\'s no database to run it on.'));
		}
		return parts;
	}

	/** @param {string} cls @param {string} text @param {Node} [action] */
	function message(cls, text, action) {
		return el('div', 'message', el('div', cls, text), action);
	}

	/** @param {any} run */
	function drawQuery(run) {
		const answer = run?.answer;
		if (!answer && run?.partial && showsQuery()) {   // the model is still writing it
			$('query').replaceChildren(el('div', 'bar', 'Writing the query…'), el('pre', 'sql', ...colored(run.partial)));
			return;
		}
		if (!answer?.sql) { $('query').replaceChildren(); return; }
		// When something went wrong, the query is what you want to look at.
		const failed = run.phase === 'done' && (run.error || run.result?.error || (!run.result && answer.problem));
		const visible = showsQuery() || failed;
		const toggle = !inTab && !failed && button('', () => { save({ showQuery: !saved.showQuery }); drawQuery(run); },
			saved.showQuery ? 'Hide query' : 'Show query');
		const copy = button('', () => {
			vscode.postMessage({ type: 'copy', text: answer.sql });
			copy.textContent = 'Copied';
			setTimeout(() => { copy.textContent = 'Copy'; }, 1500);
		}, 'Copy');
		// The same numbers as in Explain's box.
		const stats = el('span', '', `${answer.seconds.toFixed(1)} s · ${answer.tokens} tok · ${Math.round(answer.tokPerSec)} tok/s`);
		stats.title = answer.model;
		$('query').replaceChildren(el('div', 'bar', stats, el('span', '', toggle, copy)));
		if (visible) { $('query').append(el('pre', 'sql', ...colored(answer.sql))); }
	}

	const TOKEN = /(--.*)|('(?:[^']|'')*'?)|("[^"]*"?|`[^`]*`?)|(\b\d+(?:\.\d+)?\b)|([A-Za-z_]\w*)(?=(\s*\()?)|\s+|./g;
	/** @param {string} sql */
	function colored(sql) {
		return [...sql.matchAll(TOKEN)].map(([text, comment, string, , number, word, call]) => {
			const cls = comment ? 'cm' : string ? 'st' : number ? 'nu'
				: word && KEYWORDS.has(word.toUpperCase()) ? 'kw' : word && call ? 'fn' : '';
			return cls ? el('span', cls, text) : text;
		});
	}

	/** @param {any} result */
	function drawRows(result) {
		const { columns, rows, more } = result;
		const count = more ? `First ${rows.length} rows` : countRows(rows.length);
		const ms = result.seconds * 1000;
		const isNumber = columns.map((/** @type {string} */ _, /** @type {number} */ i) =>
			rows.some((/** @type {any[]} */ r) => r[i] !== null) && rows.every((/** @type {any[]} */ r) => r[i] === null || typeof r[i] === 'number'));
		const side = (/** @type {number} */ i) => isNumber[i] ? 'right' : '';
		const table = el('table', '',
			el('thead', '', el('tr', '', ...columns.map((/** @type {string} */ name, /** @type {number} */ i) => el('th', side(i), name)))),
			el('tbody', '', ...rows.map((/** @type {any[]} */ row) => el('tr', '', ...row.map((value, i) =>
				el('td', side(i), value === null ? el('span', 'null', 'NULL') : cell(value)))))));
		const scroller = el('div', 'rows', table);
		scroller.tabIndex = 0;   // so the keyboard can scroll it
		return el('div', 'result', el('div', 'bar', el('span', '', count), el('span', '', `${ms < 100 ? ms.toFixed(1) : Math.round(ms)} ms`)), scroller);
	}

	/** Sums of prices come out as 12.299999999999999; show 12.3. @param {string | number} value */
	function cell(value) {
		return typeof value === 'number' && !Number.isInteger(value) ? String(Number(value.toPrecision(Math.abs(value) < 1e9 ? 12 : 15))) : String(value);
	}

	/** @param {number} n */
	function countRows(n) {
		return n === 1 ? '1 row' : `${n} rows`;
	}

	/** The heading folds the list. @param {any[]} history */
	function drawHistory(history) {
		if (!history.length) { $('history').replaceChildren(); return; }
		const fold = button(saved.showHistory ? 'fold' : 'fold closed', () => { save({ showHistory: !saved.showHistory }); drawHistory(state.history); },
			downArrow(), el('span', '', 'History'));
		fold.setAttribute('aria-expanded', String(saved.showHistory));
		$('history').replaceChildren(
			el('div', 'bar', el('h2', '', fold), saved.showHistory && button('', () => vscode.postMessage({ type: 'clearHistory' }), 'Clear')),
			...(saved.showHistory ? history.map(drawHistoryItem) : []));
	}
	/** @param {any} item @param {number} index */
	function drawHistoryItem(item, index) {
		const note = item.outcome !== 'ok' ? item.outcome
			: item.rows === undefined ? 'not run' : item.more ? `${item.rows}+ rows` : countRows(item.rows);
		const b = button(item.current ? 'row current' : 'row', () => {
			if (busy()) { return; }
			save({ lastAsked: '' });   // so its question goes in the box, even if it was the last one asked
			vscode.postMessage({ type: 'show', index });
		}, el('span', '', item.question), el('span', 'muted', note));
		b.title = item.question;
		return el('div', 'past', b, removeButton(item.question, { type: 'forgetQuestion', id: item.id }));
	}

	runButton.addEventListener('click', ask);
	question.value = saved.question;
	drawRunButton();
	question.addEventListener('input', () => setQuestion(question.value));
	question.addEventListener('keydown', (e) => {
		// Shift+Enter is a new line. isComposing: Enter is picking a word in a Japanese, Chinese... keyboard.
		if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); ask(); }
	});
	document.addEventListener('click', (e) => {
		// composedPath, because the click may have redrawn the button it was on.
		if (open && !e.composedPath().includes($(open))) { open = ''; draw(); }
	});
	document.addEventListener('keydown', (e) => {
		if (open && e.key === 'Escape') { open = ''; draw(); }
	});
	window.addEventListener('message', (e) => {
		if (e.data.clear) { setQuestion(''); question.focus(); return; }
		if (e.data.partial !== undefined) {
			if (busy()) {
				state.run.partial = e.data.partial;
				if (showsQuery()) { drawQuery(state.run); drawAnswer(); }
			}
			return;
		}
		state = e.data;
		draw();
	});
	vscode.postMessage({ type: 'ready' });
})();
