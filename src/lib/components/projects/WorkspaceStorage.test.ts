import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { parse, preprocess } from 'svelte/compiler';
import ts from 'typescript';
import { describe, expect, it, vi } from 'vitest';

const source = readFileSync(new URL('./WorkspaceStorage.svelte', import.meta.url), 'utf8');
const script = source.match(/<script\b[^>]*>([\s\S]*?)<\/script>/)![1];
const ast = ts.createSourceFile('workspace.ts', script, ts.ScriptTarget.Latest, true);
const functions = ['canSelect', 'toggleSelection', 'fileAction', 'confirmDelete'].map(name => {
	const owner = ast.statements.find(node => ts.isFunctionDeclaration(node) && node.name?.text === name);
	if (!owner) throw new Error(`Missing workspace action: ${name}`);
	return owner.getText(ast);
}).join('\n');

const markup = (await preprocess(source, {
	script: ({ content }) => ({ code: ts.transpileModule(content, {
		compilerOptions: { target: ts.ScriptTarget.ES2022 }
	}).outputText })
})).code;
let selectAll = '';
function visit(node: any) {
	if (!node || typeof node !== 'object') return;
	if (node.type === 'InlineComponent' && node.name === 'Checkbox' && node.attributes.some(
		(attribute: any) => attribute.name === 'ariaLabel' && markup.slice(attribute.start, attribute.end).includes('Select all')
	)) {
		const action = node.attributes.find((attribute: any) => attribute.type === 'EventHandler' && attribute.name === 'change').expression;
		selectAll = markup.slice(action.start, action.end);
	}
	for (const value of Object.values(node)) {
		if (Array.isArray(value)) value.forEach(visit);
		else if (value && typeof value === 'object') visit(value);
	}
}
visit(parse(markup).html);
if (!selectAll) throw new Error('Missing workspace Select all action');

const files = [
	{ path: 'first.md', name: 'first.md', scope: {}, type: 'workspace_file' },
	{ path: 'locked', name: 'locked', scope: {}, type: 'directory', read_only: true },
	{ path: 'locked/report.md', name: 'report.md', scope: {}, type: 'workspace_file', read_only: true },
	{ path: 'last.md', name: 'last.md', scope: {}, type: 'workspace_file' }
];

function workspace() {
	const recycle = vi.fn(async (_token: string, _scope: unknown, _path: string) => {});
	const context = {
		files, recycleWorkspaceEntry: recycle, emptyWorkspaceTrash: vi.fn(), deleteFileById: vi.fn(),
		load: vi.fn(async () => {}), dispatch: vi.fn(), edit: vi.fn(), restore: vi.fn(), open: vi.fn(),
		localStorage: { token: 'token' }, toast: { error: vi.fn() }, errorMessage: String
	};
	const actions = runInNewContext(ts.transpileModule(`
		let selected = new Set(), selectionAnchor = '', visible = files, pendingDelete = null;
		let busy = false, viewKey = 'files', purgeEntries = [], showConfirm = false;
		const entryKey = entry => entry.path;
		${functions}
		const selectAllAction = ${selectAll};
		({
			selectAll(checked) {
				const selectable = visible.filter(canSelect);
				globalThis.selectableVisible = selectable;
				selectAllAction({ detail: checked ? 'checked' : 'unchecked' });
			},
			toggleSelection, fileAction, confirmDelete,
			selected: () => [...selected],
			injectDelete: entries => { pendingDelete = entries; },
			injectEmptyTrash: entries => { purgeEntries = entries; }
		});
	`, { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText, context);
	return { ...actions, recycle, context };
}

describe('workspace read-only entry protection', () => {
	it('Select all and range selection skip read-only entries', () => {
		const view = workspace();
		view.selectAll(true);
		expect(view.selected()).toEqual(['first.md', 'last.md']);
		view.selectAll(false);
		view.toggleSelection(files[0]);
		view.toggleSelection(files[3], true);
		expect(view.selected()).toEqual(['first.md', 'last.md']);
		view.toggleSelection(files[1]);
		expect(view.selected()).toEqual(['first.md', 'last.md']);
	});

	it('rejects read-only menu actions and filters stale deletion selections', async () => {
		const view = workspace();
		view.fileAction('delete', files[1]);
		view.fileAction('move', files[2]);
		expect(view.context.edit).not.toHaveBeenCalled();
		view.injectDelete(files);
		await view.confirmDelete();
		expect(view.recycle.mock.calls.map(call => call[2])).toEqual(['first.md', 'last.md']);
	});

	it('empties only confirmed IDs and keeps legacy conversation trash in its own scope', async () => {
		const view = workspace();
		const work = { projectId: null, folderId: 'work', chatId: null };
		const nested = { projectId: null, folderId: 'nested', chatId: null };
		const confirmed = [
			{ name: 'same.md', scope: work, trash_id: 'work-id' },
			{ name: 'extra.md', scope: work, trash_id: 'extra-id' },
			{ name: 'same.md', scope: nested, trash_id: 'nested-id' },
			{ name: 'same.md', scope: work, trash_id: 'old-id', source_chat_id: 'conversation' }
		];
		view.injectEmptyTrash(confirmed);
		await view.confirmDelete();
		expect(view.context.emptyWorkspaceTrash.mock.calls).toEqual([
			['token', work, ['work-id', 'extra-id'], undefined],
			['token', nested, ['nested-id'], undefined],
			['token', work, ['old-id'], 'conversation']
		]);
	});
});
