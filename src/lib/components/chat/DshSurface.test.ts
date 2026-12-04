import { readFileSync } from 'node:fs';
import ts from 'typescript';
import { afterEach, describe, expect, it, vi } from 'vitest';

// Exercise the resident frame's actual async actions and teardown, with lazy UI loading controlled.
const source = readFileSync(new URL('./DshSurface.svelte', import.meta.url), 'utf8');
const script = source.match(/<script lang="ts">([\s\S]*?)<\/script>/)![1];
const instance = ts.transpileModule(script, {
	compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext },
	transformers: { before: [(context) => {
		const visit = (node: ts.Node): ts.VisitResult<ts.Node> => {
			if (ts.isImportDeclaration(node) || ts.isLabeledStatement(node)) return undefined;
			if (ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword)
				return context.factory.updateCallExpression(node, context.factory.createIdentifier('loadComponent'), node.typeArguments, node.arguments);
			if (ts.isVariableStatement(node)) return context.factory.updateVariableStatement(node, undefined,
				ts.visitEachChild(node.declarationList, visit, context));
			if (ts.isFunctionDeclaration(node)) return context.factory.updateFunctionDeclaration(node, undefined,
				node.asteriskToken, node.name, node.typeParameters, node.parameters, node.type, node.body);
			return ts.visitEachChild(node, visit, context);
		};
		return (root) => ts.visitNode(root, visit) as ts.SourceFile;
	}] }
}).outputText.replace(/export\s*\{\s*\};?\s*$/, '');

const createInstance = new Function('dependencies', `
const { getContext, onMount, onDestroy, toast, createDshOfficePreviewBridge, loadComponent, $i18n } = dependencies;
let transitioning = false;
${instance}
return {
 previewFile, previewImage,
 setSession(id) { frameSessionId = id; },
 replaceDocument() { generation += 1; clearPreviews(); },
 state() { return { showFilePreview, showImagePreview, previewFileItem }; }
};
`);

function fixture() {
	vi.stubGlobal('window', { removeEventListener: vi.fn() });
	vi.stubGlobal('document', { removeEventListener: vi.fn() });
	let destroy = () => {};
	let resolve!: (value: unknown) => void;
	let reject!: (reason: Error) => void;
	const loaded = new Promise((done, fail) => { resolve = done; reject = fail; });
	const toast = { error: vi.fn() };
	const surface = createInstance({
		getContext: vi.fn(), onMount: vi.fn(), onDestroy: (callback) => { destroy = callback; },
		toast, createDshOfficePreviewBridge: () => ({ clear: vi.fn() }),
		loadComponent: () => loaded, $i18n: { t: (value: string) => value }
	});
	surface.setSession('session-a');
	return { surface, toast, destroy: () => destroy(), load: () => resolve({ default: {} }), reject };
}

afterEach(() => { vi.unstubAllGlobals(); });

describe('DshSurface preview lifecycle', () => {
	it.each(['file', 'image'])('opens the current %s preview after its UI loads', async (kind) => {
		const { surface, load } = fixture();
		const pending = kind === 'file' ? surface.previewFile('original') : surface.previewImage('/api/v1/files/original/content', 'Figure');
		load(); await pending;
		expect(surface.state()[kind === 'file' ? 'showFilePreview' : 'showImagePreview']).toBe(true);
	});

	it.each(['file', 'image'])('discards a %s preview whose component loads after leaving the page', async (kind) => {
		const { surface, destroy, load, toast } = fixture();
		const pending = kind === 'file' ? surface.previewFile('original') : surface.previewImage('/api/v1/files/original/content', 'Figure');
		destroy(); load(); await pending;
		expect(surface.state()).toMatchObject({ showFilePreview: false, showImagePreview: false, previewFileItem: null });
		expect(toast.error).not.toHaveBeenCalled();
	});

	it.each(['file', 'image'])('discards a %s preview when the workspace session changes within the same chat', async (kind) => {
		const { surface, load } = fixture();
		const pending = kind === 'file' ? surface.previewFile('old-original') : surface.previewImage('/api/v1/files/old-original/content', 'Old figure');
		surface.setSession('session-b'); load(); await pending;
		expect(surface.state()).toMatchObject({ showFilePreview: false, showImagePreview: false, previewFileItem: null });
	});

	it.each(['file', 'image'])('discards a %s preview after its iframe document is replaced for the same session', async (kind) => {
		const { surface, load } = fixture();
		const pending = kind === 'file' ? surface.previewFile('old-original') : surface.previewImage('/api/v1/files/old-original/content', 'Old figure');
		surface.replaceDocument(); load(); await pending;
		expect(surface.state()).toMatchObject({ showFilePreview: false, showImagePreview: false, previewFileItem: null });
	});

	it('reports a current component load failure and retires a failure after teardown', async () => {
		const current = fixture();
		const opening = current.surface.previewFile('original');
		current.reject(new Error('Chunk load failed')); await opening;
		expect(current.toast.error).toHaveBeenCalledWith('Failed to load file');
		const stale = fixture();
		const abandoned = stale.surface.previewFile('original');
		stale.destroy(); stale.reject(new Error('Chunk load failed')); await abandoned;
		expect(stale.toast.error).not.toHaveBeenCalled();
	});
});
