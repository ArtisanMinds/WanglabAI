import { readFileSync } from 'node:fs';
import { parse, preprocess } from 'svelte/compiler';
import ts from 'typescript';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DEFAULT_CAPABILITIES as modelDefaults } from '$lib/constants';

// Run the editor's actual access callback and submit logic without a DOM editor.
const source = readFileSync(new URL('./ModelEditor.svelte', import.meta.url), 'utf8');
const script = source.match(/<script lang="ts">([\s\S]*?)<\/script>/)![1];
const instance = ts.transpileModule(script, {
	compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext },
	transformers: { before: [(context) => (root) => ts.visitEachChild(root, (node) => {
		if (ts.isImportDeclaration(node) || ts.isLabeledStatement(node)) return undefined;
		if (ts.isVariableStatement(node)) return context.factory.updateVariableStatement(node, undefined, node.declarationList);
		return node;
	}, context)] }
}).outputText.replace(/export\s*\{\s*\};?\s*$/, '');
const markup = (await preprocess(source, {
	script: ({ content }) => ({ code: ts.transpileModule(content, {
		compilerOptions: { target: ts.ScriptTarget.ES2022 }
	}).outputText })
})).code;
const accessModal: any = parse(markup).html.children.find(
	(node: any) => node.type === 'IfBlock'
)?.children.find((node: any) => node.name === 'AccessControlModal');
const onChange = accessModal.attributes.find((attribute: any) => attribute.name === 'onChange').value[0].expression;
const accessChanged = markup.slice(onChange.start, onChange.end);
const createInstance = new Function('dependencies', `
const { getContext, onMount, tick, DEFAULT_CAPABILITIES, LEGACY_REASONING_FIELDS,
 modelGroupName, normalizeModelGroup, updateModelAccessGrants, toast, $i18n, $models } = dependencies;
${instance}
return {
 async load(value, existing, submit) { model = value; edit = true; persisted = existing; onSubmit = submit; await dependencies.mount(); },
 setGrants(value) { accessGrants = value; }, accessChanged: ${accessChanged}, submit: submitHandler
};
`);

afterEach(() => {
	vi.unstubAllGlobals();
});

function editor() {
	vi.stubGlobal('localStorage', { token: 'admin-token' });
	vi.stubGlobal('document', { getElementById: () => null });
	const deps = {
		getContext: vi.fn(), onMount: (callback: any) => { deps.mount = callback; },
		mount: async () => {}, tick: async () => {}, DEFAULT_CAPABILITIES: { ...modelDefaults, text: true, vision: false },
		LEGACY_REASONING_FIELDS: [], modelGroupName: () => 'Default', normalizeModelGroup: (value: string) => value,
		updateModelAccessGrants: vi.fn(async () => {}), toast: { success: vi.fn(), error: vi.fn() },
		$i18n: { t: (value: string) => value }, $models: []
	};
	return { instance: createInstance(deps), deps };
}

describe('connection model registration', () => {
	const catalogModel = { id: 'glm-5.3-flash', name: 'GLM 5.3 Flash', meta: {}, params: {} };
	const grants = [{ principal_type: 'user', principal_id: '*', permission: 'read' }];

	it('keeps access local until a connection directory entry is first saved', async () => {
		const { instance, deps } = editor();
		const submit = vi.fn(async () => {});
		await instance.load(catalogModel, false, submit);
		instance.setGrants(grants);
		await instance.accessChanged();
		expect(deps.updateModelAccessGrants).not.toHaveBeenCalled();
		await instance.submit();
		expect(submit).toHaveBeenCalledWith(expect.objectContaining({ id: catalogModel.id, access_grants: grants }));
	});

	it('updates existing model access immediately and preserves it on the model save', async () => {
		const { instance, deps } = editor();
		const submit = vi.fn(async () => {});
		await instance.load(catalogModel, true, submit);
		instance.setGrants(grants);
		await instance.accessChanged();
		expect(deps.updateModelAccessGrants).toHaveBeenCalledWith('admin-token', catalogModel.id, catalogModel.name, grants);
		await instance.submit();
		expect(submit).toHaveBeenCalledWith(expect.objectContaining({ access_grants: null }));
	});

	it.each([{}, { web_fetch: false }, { web_search: false }, { web_fetch: true, web_search: false }])(
		'saves models without adding web-tool settings (%o)',
		async (webCapabilities: Record<string, boolean>) => {
			const { instance } = editor();
			const submit = vi.fn(async (_model: { meta: { capabilities: Record<string, boolean> } }) => {});
			await instance.load({
				...catalogModel,
				meta: { capabilities: webCapabilities }
			}, true, submit);
			await instance.submit();
			expect(submit).toHaveBeenCalledOnce();
			const saved = submit.mock.calls[0][0].meta.capabilities;
			for (const key of ['web_fetch', 'web_search']) {
				if (key in webCapabilities) expect(saved[key]).toBe(webCapabilities[key]);
				else expect(saved).not.toHaveProperty(key);
			}
		}
	);
});
