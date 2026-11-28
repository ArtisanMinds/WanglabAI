import { readFileSync } from 'node:fs';
import ts from 'typescript';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// Exercise the existing dialog's async instance logic without loading Office
// renderers or a DOM editor. Editor changes enter through its onChange callback.
const source = readFileSync(new URL('./FileItemModal.svelte', import.meta.url), 'utf8');
const script = source.match(/<script lang="ts">([\s\S]*?)<\/script>/)![1];
const reactive: string[] = [];
const instance = ts.transpileModule(script, {
	compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext },
	transformers: { before: [(context) => (root) => ts.visitEachChild(root, (node) => {
		if (ts.isImportDeclaration(node)) return undefined;
		if (ts.isLabeledStatement(node)) {
			if (ts.isExpressionStatement(node.statement) && ts.isBinaryExpression(node.statement.expression)) {
				const expression = node.statement.expression;
				if (ts.isIdentifier(expression.left)) reactive.push(expression.getText(root));
			}
			return undefined;
		}
		if (ts.isVariableStatement(node)) return context.factory.updateVariableStatement(node, undefined, node.declarationList);
		return node;
	}, context)] }
}).outputText.replace(/export\s*\{\s*\};?\s*$/, '');
const assignments = reactive.filter((line) => !line.startsWith('previewKey ='));
const declared = new Set([...script.matchAll(/\b(?:let|const)\s+(\w+)/g)].map(match => match[1]));
const names = reactive.map((line) => line.split('=')[0].trim()).filter(name => !declared.has(name));
const createInstance = new Function('dependencies', `
const { getContext, onDestroy, WEBUI_API_BASE_URL, getFileById, copyToClipboard, $i18n, $config } = dependencies;
let ${names.join(',')};
const tick = async () => { update(); };
${instance}
function update() { ${assignments.filter(line => !line.startsWith('canEdit =')).join(';')}; ${assignments.find(line => line.startsWith('canEdit ='))}; }
return {
 open(next, save) { item = next; saveContent = save; show = true; previewKey = next.type + ':' + (next.url ?? next.id); update(); openPreview(previewKey); },
 change(text) { draft = text; },
 begin() { update(); beginEdit(); }, cancel: cancelEdit,
 save() { update(); return saveSource(); },
 state() { update(); return { item, editing, saving, draft, saveError, canEdit, sourceLoaded }; }
};
`);
const flush = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };
let modal;
let bytes = '';
const item = (name = 'notes.md', url = '/workspace/owned/notes.md') => ({ type: 'workspace_file', name, url });
beforeEach(() => {
	vi.stubGlobal('localStorage', { token: 'owner-token' });
	vi.stubGlobal('location', new URL('https://webui.example.test/'));
	vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, arrayBuffer: async () => new TextEncoder().encode(bytes).buffer })));
	modal = createInstance({ getContext: vi.fn(), onDestroy: vi.fn(), WEBUI_API_BASE_URL: '/api',
		getFileById: vi.fn(async () => ({ filename: 'notes.md', meta: {}, data: {} })),
		copyToClipboard: vi.fn(), $i18n: { t: (value: string) => value }, $config: {} });
});
afterEach(() => { vi.unstubAllGlobals(); });

describe('workspace original source editing', () => {
	it('preserves BOM, CRLF, frontmatter, whitespace and final newlines on save', async () => {
		bytes = '\ufeff---\r\ntitle: original\r\n---\r\n\r\n# heading\r\n\r\n';
		const save = vi.fn(async (_text: string, _signal: AbortSignal) => {});
		modal.open(item(), save); await flush();
		expect(modal.state().canEdit).toBe(true);
		modal.begin();
		modal.change(bytes.replace(/\r\n/g, '\n').replace('original', 'edited'));
		await modal.save();
		expect(save.mock.calls[0][0]).toBe(bytes.replace('original', 'edited'));
		expect(modal.state().item.file.data.content).toBe(bytes.replace('original', 'edited'));
		expect(modal.state().editing).toBe(false);
	});
	it('cancels without saving and preserves exact unchanged bytes', async () => {
		bytes = ' \r\n\r\n';
		const save = vi.fn(async (_text: string, _signal: AbortSignal) => {});
		modal.open(item('notes.txt'), save); await flush();
		modal.begin(); modal.change('discard me'); modal.cancel();
		expect(save).not.toHaveBeenCalled();
		expect(modal.state().item.file.data.content).toBe(bytes);
		modal.begin(); modal.change(bytes.replace(/\r\n/g, '\n')); await modal.save();
		expect(save.mock.calls[0][0]).toBe(bytes);
	});
	it('retains draft on save failure and retries the same scoped writer', async () => {
		bytes = '# original\n';
		const save = vi.fn().mockRejectedValueOnce(new Error('File no longer exists')).mockResolvedValueOnce(undefined);
		modal.open(item(), save); await flush(); modal.begin(); modal.change('# draft\n');
		await modal.save();
		expect(modal.state()).toMatchObject({ editing: true, saving: false, draft: '# draft\n', saveError: 'File no longer exists' });
		expect(modal.state().item.file.data.content).toBe(bytes);
		await modal.save(); expect(save).toHaveBeenCalledTimes(2);
	});
	it('abandons a stale save completion when the preview changes', async () => {
		bytes = '# first\n';
		let complete!: () => void;
		const save = vi.fn((_text: string, _signal: AbortSignal) => new Promise<void>(resolve => { complete = resolve; }));
		modal.open(item(), save); await flush(); modal.begin(); modal.change('# old draft\n');
		const pending = modal.save();
		bytes = '# second\n'; modal.open(item('second.md', '/workspace/other/second.md'), vi.fn()); await flush();
		expect(save.mock.calls[0][1].aborted).toBe(true);
		complete(); await pending;
		expect(modal.state().item.file.data.content).toBe('# second\n');
		expect(modal.state().editing).toBe(false);
	});
	it('allows empty and suffixless validated text but keeps attachments and binary content readonly', async () => {
		bytes = ''; modal.open(item('README'), vi.fn()); await flush();
		expect(modal.state().canEdit).toBe(true);
		modal.open({ type: 'file', name: 'notes.md', id: 'attachment' }, vi.fn()); await flush();
		expect(modal.state().canEdit).toBe(false);
		bytes = 'binary\0data'; modal.open(item('data.txt'), vi.fn()); await flush();
		expect(modal.state().canEdit).toBe(false);
	});

	it('sends the preview credential only to the WebUI', async () => {
		bytes = 'Read-only attachment';
		modal.open(item('notes.txt', '/api/v1/chats/share/snapshot/assets/notes'));
		await flush();
		expect(fetch).toHaveBeenLastCalledWith('/api/v1/chats/share/snapshot/assets/notes', expect.objectContaining({
			headers: { Authorization: 'Bearer owner-token' }
		}));

		modal.open(item('notes.txt', 'https://files.example.test/notes.txt'));
		await flush();
		expect(fetch).toHaveBeenLastCalledWith('https://files.example.test/notes.txt', expect.objectContaining({ headers: undefined }));
	});
});
