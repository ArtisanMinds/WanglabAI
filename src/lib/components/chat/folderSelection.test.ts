import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { parse } from 'svelte/compiler';
import ts from 'typescript';
import { describe, expect, it, vi } from 'vitest';

import { DshDraftWorkspaceSelection, parseDshWorkspaceBinding } from '$lib/utils/dshSurface';
import { resolveNewChatModelSelection, wanghFolderIdFromFolder, wanghProjectIdFromFolder } from '$lib/utils/wangh';

const chat = readFileSync(new URL('./Chat.svelte', import.meta.url), 'utf8');
const recursive = readFileSync(new URL('../layout/Sidebar/RecursiveFolder.svelte', import.meta.url), 'utf8');
const sidebar = readFileSync(new URL('../layout/Sidebar.svelte', import.meta.url), 'utf8');

// Run the real event senders, Chat receiver, draft initializer and binding queue.
// Only the unrelated UI and backend are replaced; no second selection implementation.
function owners(source: string, names: string[]) {
	const script = source.match(/<script\b[^>]*>([\s\S]*?)<\/script>/)![1];
	const ast = ts.createSourceFile('owner.ts', script, ts.ScriptTarget.Latest, true);
	return names.map(name => {
		const node = ast.statements.find(node =>
			(ts.isFunctionDeclaration(node) && node.name?.text === name) ||
			(ts.isVariableStatement(node) && node.declarationList.declarations.some(declaration =>
				ts.isIdentifier(declaration.name) && declaration.name.text === name)));
		if (!node) throw new Error(`Missing owner: ${name}`);
		return node.getText(ast);
	}).join('\n');
}

function folderMenuAction() {
	let action = '';
	function visit(node: any) {
		if (!node || typeof node !== 'object') return;
		if (node.type === 'InlineComponent' && node.name === 'FolderMenu') {
			const expression = node.attributes.find((attribute: any) => attribute.name === 'onNewChat').value[0].expression;
			action = recursive.slice(expression.start, expression.end);
		}
		for (const child of Object.values(node)) {
			if (Array.isArray(child)) child.forEach(visit);
			else if (child && typeof child === 'object') visit(child);
		}
	}
	visit(parse(recursive).html);
	if (!action) throw new Error('Missing FolderMenu new chat action');
	return action;
}

function execute(source: string, context: Record<string, any>) {
	return runInNewContext(ts.transpileModule(`{\n${source}\n}`, {
		compilerOptions: { target: ts.ScriptTarget.ES2022 }
	}).outputText, context);
}

const home = 'http://localhost';
const originalFolder = { id: 'folder-original', name: 'Original', parent_id: null, meta: { workspace_project_id: 1 } };
const chosenFolder = { id: 'folder-selected', name: 'Selected', parent_id: null, meta: { workspace_project_id: 2 } };

function page({ saved = true, resident = true, mobile = false, pathname = saved ? '/c/saved-chat' : '/' } = {}) {
	const window = new EventTarget() as EventTarget & { location: URL };
	window.location = new URL(pathname, home);
	const pending: Promise<void>[] = [];
	const binding = {
		chatId: saved ? 'saved-chat' : 'draft-existing', sessionId: 'session-existing', folderId: originalFolder.id,
		projectId: 1, root: '/original', locked: false, chatPath: '/', folders: []
	};
	const initialTarget = {
		id: saved ? 'saved-chat' : 'draft-existing', modelId: 'chosen-model', isImageModel: false,
		folderId: originalFolder.id, projectId: 1, workspace: binding
	};
	const residentSurface = { hasError: () => false, resetWorkspace: vi.fn() };
	const randomUUID = vi.fn(() => '11111111-2222-4333-8444-555555555555');
	const fetch = vi.fn(async (_url: string, init: RequestInit) => ({
		ok: true,
		json: async () => ({ ...binding, ...JSON.parse(init.body as string), root: '/selected' })
	}));
	const showSidebar = { set: vi.fn() };
	const pageStore = { url: window.location };
	const goto = vi.fn(async (path: string) => {
		window.location = new URL(path, home);
		pageStore.url = window.location;
	});
	const context: Record<string, any> = {
		window, initialTarget, residentSurface, fetch, goto, crypto: { randomUUID },
		AbortController, URLSearchParams, CustomEvent, DshDraftWorkspaceSelection, parseDshWorkspaceBinding,
		resolveNewChatModelSelection, wanghFolderIdFromFolder, wanghProjectIdFromFolder,
		WEBUI_API_BASE_URL: '/api/v1', localStorage: { token: 'test-token' },
		sessionStorage: { getItem: () => null, setItem: vi.fn() }, tick: async () => {},
		$chatId: saved ? initialTarget.id : '', $selectedFolder: originalFolder,
		$folders: [originalFolder, chosenFolder], $page: pageStore, $mobile: mobile, $showSidebar: true,
		$user: { id: 'test-user' }, $settings: { models: ['chosen-model'] }, $config: {},
		$models: [{ id: 'chosen-model', info: { id: 'chosen-model' }, urlIdx: 0 }], $i18n: { t: (value: string) => value },
		chatTitle: { set: vi.fn() }, showArtifacts: { set: vi.fn() }, showControls: { set: vi.fn() },
		showSidebar, toast: { error: vi.fn(), success: vi.fn() },
		folders: Object.fromEntries([originalFolder, chosenFolder].map(folder => [folder.id, folder])),
		folderId: chosenFolder.id,
		deleteFolderById: vi.fn(async () => true), deleteFolderContents: false, onDelete: vi.fn(),
		createNewFolder: vi.fn(async () => chosenFolder), initFolders: vi.fn(async () => {}), showFolders: false
	};
	context.chatId = { set: vi.fn((id: string) => { context.$chatId = id; }) };
	context.selectedFolder = { set: vi.fn((folder: unknown) => { context.$selectedFolder = folder; }) };
	const actions = execute(`
		let target = initialTarget, surface = residentSurface, loading = false, loadError = '';
		let destroyed = false, chatLoad = null, pendingMovedWorkspace = null;
		let restoreHomeDraft = false, draftWork = false, requestedDraftModels = [];
		let navigationId = $chatId, pendingChatNavigation = null, pendingPanel = null;
		${owners(chat, ['workspaceSelection', 'isImageModel', 'selectFolder', 'folderDeleted', 'blankDraft', 'initNewChat'])}
		({ selectFolder, folderDeleted, clearTarget: () => { target = null; }, state: () => ({ target, surface, navigationId, loading, loadError }) });
	`, context);
	if (resident) {
		window.addEventListener('wangh:folder-selected', event => {
			pending.push(actions.selectFolder(event));
		});
		window.addEventListener('wangh:folder-deleted', actions.folderDeleted);
	}
	const senders = execute(`
		${owners(recursive, ['selectFolder', 'deleteHandler'])}
		${owners(sidebar, ['createFolder'])}
		({ selectFolder, deleteHandler, newChat: ${folderMenuAction()}, createFolder });
	`, context);
	return {
		...senders, state: actions.state, folderDeleted: actions.folderDeleted, clearTarget: actions.clearTarget,
		initialTarget, residentSurface, context,
		goto, fetch, randomUUID, showSidebar,
		settled: () => Promise.all(pending)
	};
}

describe('sidebar folder selection ownership', () => {
	it('browses another folder without navigating, rebuilding or moving a saved conversation', async () => {
		const p = page();
		await p.selectFolder();
		await p.settled();
		expect(p.context.$selectedFolder).toEqual(chosenFolder);
		expect(p.state().target).toBe(p.initialTarget);
		expect(p.state().surface).toBe(p.residentSurface);
		expect(p.state().navigationId).toBe('saved-chat');
		expect(p.context.$chatId).toBe('saved-chat');
		expect(p.goto).not.toHaveBeenCalled();
		expect(p.randomUUID).not.toHaveBeenCalled();
		expect(p.fetch).not.toHaveBeenCalled();
		expect(p.context.chatId.set).not.toHaveBeenCalled();
		expect(p.residentSurface.resetWorkspace).not.toHaveBeenCalled();
	});

	it('binds blank draft metadata while keeping its identity, model and resident surface', async () => {
		const p = page({ saved: false });
		await p.selectFolder();
		await p.settled();
		expect(p.state().target).toMatchObject({
			id: 'draft-existing', modelId: 'chosen-model', folderId: chosenFolder.id, projectId: 2
		});
		expect(p.state().surface).toBe(p.residentSurface);
		expect(p.fetch).toHaveBeenCalledOnce();
		expect(p.fetch).toHaveBeenCalledWith(
			'/api/v1/wanglab/dsh/chats/draft-existing/_wangh/workspace?model=chosen-model',
			expect.objectContaining({ method: 'PUT', body: JSON.stringify({ projectId: 2, folderId: chosenFolder.id }) })
		);
		expect(p.randomUUID).not.toHaveBeenCalled();
		expect(p.context.chatId.set).not.toHaveBeenCalled();
		expect(p.goto).not.toHaveBeenCalled();
	});

	it.each([true, false])('creates a fresh draft in the menu folder (saved conversation: %s)', async saved => {
		const p = page({ saved });
		await p.newChat();
		await p.settled();
		expect(p.randomUUID).toHaveBeenCalledOnce();
		expect(p.state().target).toMatchObject({
			id: 'draft-11111111222243338444555555555555', folderId: chosenFolder.id, projectId: 2,
			modelId: 'chosen-model', workspace: null
		});
		expect(p.context.$chatId).toBe('');
		expect(p.fetch).not.toHaveBeenCalled();
		if (saved) expect(p.goto).toHaveBeenCalledOnce();
		else expect(p.goto).not.toHaveBeenCalled();
	});

	it('routes folder selection home when there is no resident Chat', async () => {
		const p = page({ resident: false, pathname: '/workspace/models' });
		await p.selectFolder();
		expect(p.goto).toHaveBeenCalledWith('/');
		expect(p.context.$selectedFolder).toEqual(chosenFolder);
		expect(p.randomUUID).not.toHaveBeenCalled();
	});

	it('closes the mobile sidebar after selection without toggling it open', async () => {
		const p = page({ mobile: true });
		p.context.$showSidebar = false;
		await p.selectFolder();
		await p.settled();
		expect(p.showSidebar.set).toHaveBeenCalledWith(false);
		expect(p.goto).not.toHaveBeenCalled();
	});

	it('selects a newly created folder without rebuilding or moving the saved conversation', async () => {
		const p = page({ mobile: true });
		expect(await p.createFolder({ name: 'New folder', parent_id: null })).toBe(true);
		await p.settled();
		expect(p.context.createNewFolder).toHaveBeenCalledWith('test-token', expect.objectContaining({ name: 'New folder' }));
		expect(p.context.$selectedFolder).toEqual(chosenFolder);
		expect(p.state().target).toBe(p.initialTarget);
		expect(p.goto).not.toHaveBeenCalled();
		expect(p.randomUUID).not.toHaveBeenCalled();
		expect(p.fetch).not.toHaveBeenCalled();
		expect(p.showSidebar.set).toHaveBeenCalledWith(false);
	});

	it('binds a newly created folder to the existing blank draft', async () => {
		const p = page({ saved: false });
		expect(await p.createFolder({ name: 'New folder', parent_id: null })).toBe(true);
		await p.settled();
		expect(p.state().target).toMatchObject({ id: 'draft-existing', folderId: chosenFolder.id, projectId: 2 });
		expect(p.fetch).toHaveBeenCalledOnce();
		expect(p.randomUUID).not.toHaveBeenCalled();
		expect(p.goto).not.toHaveBeenCalled();
	});

	it('returns home after creating a folder on a non-chat page', async () => {
		const p = page({ resident: false, pathname: '/workspace/models' });
		expect(await p.createFolder({ name: 'New folder', parent_id: null })).toBe(true);
		expect(p.goto).toHaveBeenCalledWith('/');
		expect(p.context.$selectedFolder).toEqual(chosenFolder);
	});

	it('ignores deletion of a browsed folder when a different saved conversation is active', async () => {
		const p = page();
		await p.selectFolder();
		await p.settled();
		p.context.selectedFolder.set.mockClear();
		p.folderDeleted(new CustomEvent('wangh:folder-deleted', { detail: { folderId: chosenFolder.id } }));
		expect(p.context.$selectedFolder).toEqual(chosenFolder);
		expect(p.context.selectedFolder.set).not.toHaveBeenCalled();
		expect(p.state().target).toBe(p.initialTarget);
		expect(p.context.$chatId).toBe('saved-chat');
		expect(p.residentSurface.resetWorkspace).not.toHaveBeenCalled();
		expect(p.randomUUID).not.toHaveBeenCalled();
		expect(p.goto).not.toHaveBeenCalled();
	});

	it('lets the folder delete sender clear browsing selection without resetting the active saved conversation', async () => {
		const p = page();
		await p.selectFolder();
		await p.settled();
		p.context.selectedFolder.set.mockClear();
		await p.deleteHandler();
		expect(p.context.$selectedFolder).toBeNull();
		expect(p.context.selectedFolder.set).toHaveBeenCalledOnce();
		expect(p.context.selectedFolder.set).toHaveBeenCalledWith(null);
		expect(p.context.onDelete).toHaveBeenCalledWith(chosenFolder.id);
		expect(p.state().target).toBe(p.initialTarget);
		expect(p.context.$chatId).toBe('saved-chat');
		expect(p.residentSurface.resetWorkspace).not.toHaveBeenCalled();
		expect(p.randomUUID).not.toHaveBeenCalled();
		expect(p.goto).not.toHaveBeenCalled();
	});

	it('resets the active saved conversation when its bound folder is deleted while browsing elsewhere', async () => {
		const p = page();
		await p.selectFolder();
		await p.settled();
		p.context.folderId = originalFolder.id;
		await p.deleteHandler();
		expect(p.context.$selectedFolder).toBeNull();
		expect(p.context.$chatId).toBe('');
		expect(p.residentSurface.resetWorkspace).toHaveBeenCalledOnce();
		expect(p.randomUUID).toHaveBeenCalledOnce();
		expect(p.state().target).toMatchObject({ folderId: null, projectId: null, workspace: null });
		expect(p.state().target.id).not.toBe(p.initialTarget.id);
		expect(p.goto).toHaveBeenCalledOnce();
	});

	it('resets a blank draft when its newly bound folder is deleted', async () => {
		const p = page({ saved: false });
		await p.selectFolder();
		await p.settled();
		expect(p.state().target.folderId).toBe(chosenFolder.id);
		await p.deleteHandler();
		expect(p.context.$selectedFolder).toBeNull();
		expect(p.residentSurface.resetWorkspace).toHaveBeenCalledOnce();
		expect(p.randomUUID).toHaveBeenCalledOnce();
		expect(p.state().target).toMatchObject({ folderId: null, projectId: null, workspace: null });
		expect(p.state().target.id).not.toBe('draft-existing');
		expect(p.goto).not.toHaveBeenCalled();
	});

	it('still handles deletion of the selected folder before a target exists', async () => {
		const p = page({ saved: false });
		p.clearTarget();
		p.context.$selectedFolder = chosenFolder;
		await p.deleteHandler();
		expect(p.context.$selectedFolder).toBeNull();
		expect(p.residentSurface.resetWorkspace).toHaveBeenCalledOnce();
		expect(p.randomUUID).toHaveBeenCalledOnce();
		expect(p.state().target).toMatchObject({ folderId: null, projectId: null, workspace: null });
	});
});
