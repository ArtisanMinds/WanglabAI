import { readFileSync } from 'node:fs';
import ts from 'typescript';
import { afterEach, describe, expect, it, vi } from 'vitest';

// Exercise the dialog's real async actions with synthetic records, without a browser or API.
const source = readFileSync(new URL('./LibraryShareDialog.svelte', import.meta.url), 'utf8');
const script = source.match(/<script lang="ts">([\s\S]*?)<\/script>/)![1];
const instance = ts.transpileModule(script, {
	compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext },
	transformers: {
		before: [(context) => (root) => ts.visitEachChild(root, (node) => {
			if (ts.isImportDeclaration(node) || ts.isLabeledStatement(node)) return undefined;
			if (!ts.isVariableStatement(node)) return node;
			const exported = node.modifiers?.some((modifier) => modifier.kind === ts.SyntaxKind.ExportKeyword);
			return context.factory.updateVariableStatement(node, undefined,
				context.factory.updateVariableDeclarationList(node.declarationList, node.declarationList.declarations.map((declaration) =>
					exported && ts.isIdentifier(declaration.name)
						? context.factory.updateVariableDeclaration(declaration, declaration.name, undefined, declaration.type,
							context.factory.createElementAccessExpression(context.factory.createIdentifier('props'), context.factory.createStringLiteral(declaration.name.text)))
						: declaration)));
		}, context)]
	}
}).outputText.replace(/export\s*\{\s*\};?\s*$/, '');

const createInstance = new Function('dependencies', 'props', `
const { getContext, onMount, onDestroy, toast, getPaper, getSuggestedGroupTags, isLibraryDuplicate, listGroupTags, listPapers, shareToGroup, uploadToGroup, uploadSupplement, libraryPaperTags, $i18n } = dependencies;
const isMediaFile = file => file.type.startsWith('audio/') || file.type.startsWith('video/');
${instance}
return {
 initialize() {},
 changeGroup(id) { groupId = id; resetDuplicateShare(paperId, groupId); return loadTagOptions(id); },
 previewTags(id) { groupId = id; return prefillGroupTags(selectedTagPaper, id); },
 editTags,
 articleType(value) { articleType = value; },
 selectPaper(id) { paperId = id; resetDuplicateShare(paperId, groupId); return prefill(id); },
 editNote(value) { note = value; },
 search(query, event) { paperSearch = query; return searchPaperKey(event); },
 options(translations, annotations) { includeTranslations = translations; includeAnnotations = annotations; },
 supplements(ids, busy = false) { supplementIds = ids; uploading = busy; },
 upload(pdf, files = [], output = null) {
  if (source !== 'upload') { chooseSource('upload'); void prefill(''); void prefillGroupTags(null, groupId); }
  choosePdf(pdf); queueSupplements(files); if (output) { asOutput = true; outputReady = true; role = output; }
 },
 articles(files) { queueSupplements(files, 'wechat'); },
 loadPapers, submit,
 state() { return { groupId, tags, tagOptions, paperId, papers, paperPage, paperTotal, papersLoading, note, saving, duplicateShare, supplementIds, error }; }
};
`);

type Result = Record<string, unknown>;
const deferred = <T = Result>() => {
	let resolve!: (value: T) => void;
	let reject!: (reason: unknown) => void;
	const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail; });
	return { promise, resolve, reject };
};

function dialog(overrides = {}) {
	vi.stubGlobal('localStorage', { token: 'synthetic-token' });
	let destroy = () => {};
	const dependencies = {
		getContext: vi.fn(), onMount: vi.fn(), onDestroy: (callback) => { destroy = callback; },
		toast: { success: vi.fn(), error: vi.fn() }, $i18n: { t: (key) => key },
		getPaper: vi.fn(async (): Promise<Result> => ({ metadata: {} })),
		getSuggestedGroupTags: vi.fn(async (): Promise<Result> => ({ items: [] })),
		listGroupTags: vi.fn(async (): Promise<Result> => ({ items: [] })),
		isLibraryDuplicate: (reason, group) => group && reason?.code === 'library_group_duplicate',
		libraryPaperTags: (paper) => paper.tags ?? [],
		listPapers: vi.fn(async (_token: string, _query: string, _page: number, _signal: AbortSignal): Promise<Result> => ({ items: [], total: 0, page: 1, page_size: 30 })),
		shareToGroup: vi.fn(async (_token: string, _groupId: string, _input: Result): Promise<Result> => ({ id: 'synthetic-share' })),
		uploadToGroup: vi.fn(async (_token: string, _groupId: string, _file: File, _input: Result): Promise<Result> => ({ id: 'uploaded-share', guide: 'started' })),
		uploadSupplement: vi.fn(async (_token: string, _owner: Result, _file: File, _progress?: unknown, _signal?: unknown, _processing?: string, _category?: string): Promise<Result> => ({ id: 'supplement' })),
	};
	const props = {
		groups: [{ id: 'group-a', name: 'Group A' }, { id: 'group-b', name: 'Group B' }],
		paper: { id: 'paper-a', title: 'Synthetic paper' }, groupId: 'group-a',
		onClose: vi.fn(), onShared: vi.fn(), ...overrides
	};
	return { view: createInstance(dependencies, props), dependencies, props, destroy: () => destroy() };
}

afterEach(() => { vi.unstubAllGlobals(); });

describe('Library sharing', () => {
 it('keeps the failed share and user edits open, then clears the error on a successful retry', async () => {
  const { view, dependencies, props } = dialog();
  view.editNote('Keep my summary');
  const message = 'The group PI has insufficient balance to cover the shared guide. No credits were transferred. Contact the PI, then try again.';
  dependencies.shareToGroup.mockRejectedValueOnce(Object.assign(new Error(message), { status: 402, code: 'group_funding_required' }));
  await view.submit();
  expect(view.state()).toMatchObject({ note: 'Keep my summary', saving: false, error: message });
  expect(props.onClose).not.toHaveBeenCalled();
  expect(props.onShared).not.toHaveBeenCalled();
  await view.submit();
  expect(view.state().error).toBe('');
  expect(props.onShared).toHaveBeenCalledOnce();
  expect(props.onClose).toHaveBeenCalledOnce();
 });

	it('uploads a PDF straight to the group as a group paper, then its supplementary files with their classes', async () => {
		const { view, dependencies, props } = dialog({ paper: null });
		const pdf = new File(['%PDF'], 'paper.pdf');
		const appendix = new File(['%PDF'], 'Appendix S1.pdf');
		const certificate = new File(['%PDF'], 'Biosafety certificate.pdf');
		view.upload(pdf, [appendix, certificate], 'led');
		view.articles([new File(['%PDF'], 'a.pdf'), new File(['%PDF'], 'b.pdf'), new File(['x'], 'notes.txt')]);
		view.editNote('Our study');
		view.articleType('research');
		await view.submit();
		expect(dependencies.uploadToGroup).toHaveBeenCalledWith('synthetic-token', 'group-a', pdf, expect.objectContaining({
			collection: 'output', article_type: 'research', role: 'led', note: 'Our study', auto_guide: true, duplicate_policy: 'confirm' }), expect.any(Function));
		expect(dependencies.uploadToGroup.mock.calls[0][3]).not.toHaveProperty('sharer_id');
		expect(dependencies.uploadSupplement.mock.calls.map((call) => [call[1], call[2].name, call[5], call[6]])).toEqual([
			[{ shareId: 'uploaded-share' }, 'Appendix S1.pdf', 'archive', undefined],
			[{ shareId: 'uploaded-share' }, 'Biosafety certificate.pdf', 'archive', undefined],
			[{ shareId: 'uploaded-share' }, 'a.pdf', 'index', 'wechat'], [{ shareId: 'uploaded-share' }, 'b.pdf', 'index', 'wechat']]);
		expect(dependencies.shareToGroup).not.toHaveBeenCalled();
		expect(dependencies.toast.success).toHaveBeenCalledWith('Added. AI guide requested.');
		expect(props.onClose).toHaveBeenCalledTimes(1);
	});

	it('shares multiple tags and supports removing a selected tag', async () => {
		const { view, dependencies } = dialog();
		view.editTags(['Methods', 'Review']);
		view.editTags(['Methods', 'Dynamics']);
		await view.submit();
		expect(dependencies.shareToGroup).toHaveBeenCalledWith('synthetic-token', 'group-a', expect.objectContaining({ tags: ['Methods', 'Dynamics'] }));
	});

	it('prefills paper tags but preserves changes while metadata loads', async () => {
		const { view, dependencies } = dialog();
		dependencies.getPaper.mockResolvedValueOnce({ tags: ['Original'], metadata: {} });
		await view.selectPaper('paper-a');
		expect(view.state().tags).toEqual(['Original']);
		const pending=deferred(); dependencies.getPaper.mockReturnValueOnce(pending.promise);
		const loading=view.selectPaper('paper-b'); view.editTags(['Manual']);
		pending.resolve({ tags: ['Other'], metadata: {} }); await loading;
		expect(view.state().tags).toEqual(['Manual']);
	});

	it('uses the destination group’s suggestions when an earlier response arrives late', async () => {
		const { view, dependencies } = dialog();
		const pending = deferred();
		dependencies.listGroupTags.mockReturnValueOnce(pending.promise);
		const first = view.changeGroup('group-a');
		dependencies.listGroupTags.mockResolvedValueOnce({ items: [{ name: 'Current group', count: 3 }] });
		await view.changeGroup('group-b');
		pending.resolve({ items: [{ name: 'Previous group', count: 1 }] });
		await first;
		expect(view.state().tagOptions).toEqual([{ name: 'Current group', count: 3 }]);
	});

	it('previews the destination defaults without submitting them as manual edits', async () => {
		const { view, dependencies } = dialog();
		dependencies.getPaper.mockResolvedValueOnce({ id: 'paper-a', tags: ['Original'], metadata: {} });
		await view.selectPaper('paper-a');
		dependencies.getSuggestedGroupTags.mockResolvedValueOnce({ items: ['磁驱动'] });
		await view.previewTags('group-b');
		expect(view.state().tags).toEqual(['磁驱动']);
		await view.submit();
		expect(dependencies.shareToGroup.mock.calls[0][2].tags).toBeUndefined();
		view.editTags([]);
		await view.submit();
		expect(dependencies.shareToGroup.mock.calls[1][2].tags).toEqual([]);
	});

	it('isolates upload tags from a pending bookshelf suggestion or metadata response', async () => {
		const { view, dependencies } = dialog();
		dependencies.getPaper.mockResolvedValueOnce({ id: 'paper-a', tags: ['Original'], metadata: {} });
		await view.selectPaper('paper-a');
		const suggestion = deferred();
		dependencies.getSuggestedGroupTags.mockReturnValueOnce(suggestion.promise);
		const suggested = view.previewTags('group-a');
		const details = deferred();
		dependencies.getPaper.mockReturnValueOnce(details.promise);
		const loading = view.selectPaper('paper-b');
		const pdf = new File(['%PDF'], 'upload.pdf');
		view.upload(pdf);
		suggestion.resolve({ items: ['Old suggestion'] });
		details.resolve({ id: 'paper-b', tags: ['Old details'], metadata: {} });
		await Promise.all([suggested, loading]);
		expect(view.state().tags).toEqual([]);
		view.editTags(['Upload tag']);
		view.editTags([]);
		await view.submit();
		expect(dependencies.uploadToGroup).toHaveBeenCalledWith('synthetic-token', 'group-a', pdf, expect.objectContaining({ tags: [] }), expect.any(Function));
	});

	it('sends one snapshot of the selected group, summary and sharing switches', async () => {
		const { view, dependencies, props } = dialog();
		await view.initialize();
		view.editTags(['Methods']);
		view.editNote('A synthetic summary');
		view.options(false, true);
		const pending = deferred();
		dependencies.shareToGroup.mockReturnValueOnce(pending.promise);
		const sharing = view.submit();
		await view.submit();
		await view.changeGroup('group-b');
		pending.resolve({ id: 'synthetic-share' });
		await sharing;
		expect(dependencies.shareToGroup).toHaveBeenCalledTimes(1);
		expect(dependencies.shareToGroup).toHaveBeenCalledWith('synthetic-token', 'group-a', {
			paper_id: 'paper-a', note: 'A synthetic summary', include_translations: false, include_annotations: true, tags: ['Methods'],
			duplicate_policy: 'confirm'
		});
		expect(props.onShared).toHaveBeenCalledWith('group-a');
		expect(props.onClose).toHaveBeenCalledTimes(1);
	});

	it('publishes the chosen supplementary materials once uploads finish, and resets them with the paper', async () => {
		const { view, dependencies } = dialog();
		view.supplements(['video', 'uploaded-data'], true);
		await view.submit();
		expect(dependencies.shareToGroup).not.toHaveBeenCalled();
		view.supplements(['video', 'uploaded-data'], false);
		await view.submit();
		expect(dependencies.shareToGroup).toHaveBeenCalledWith('synthetic-token', 'group-a', expect.objectContaining({ supplement_ids: ['video', 'uploaded-data'] }));
		view.supplements([]);
		await view.submit();
		expect(dependencies.shareToGroup).toHaveBeenLastCalledWith('synthetic-token', 'group-a', expect.objectContaining({ supplement_ids: [] }));
		await view.selectPaper('paper-b');
		expect(view.state().supplementIds).toBeNull();
		await view.submit();
		expect(dependencies.shareToGroup).toHaveBeenLastCalledWith('synthetic-token', 'group-a', expect.not.objectContaining({ supplement_ids: expect.anything() }));
	});

	it('keeps the dialog and draft available after a sharing failure', async () => {
		const { view, dependencies, props } = dialog();
		await view.initialize();
		view.editNote('Keep this synthetic draft');
		dependencies.shareToGroup.mockRejectedValueOnce(new Error('Synthetic share failure'));
		await view.submit();
		expect(view.state()).toMatchObject({ saving: false, note: 'Keep this synthetic draft', error: 'Synthetic share failure' });
		expect(props.onClose).not.toHaveBeenCalled();
		expect(dependencies.toast.error).not.toHaveBeenCalled();
	});

	it('keeps the draft through duplicate confirmation and discards the warning when the group changes', async () => {
		const { view, dependencies, props } = dialog();
		view.editNote('Keep this group summary');
		view.editTags(['Methods']);
		const duplicate = { code: 'library_group_duplicate' };
		dependencies.shareToGroup.mockRejectedValueOnce(duplicate);
		await view.submit();
		expect(view.state()).toMatchObject({ duplicateShare: true, note: 'Keep this group summary' });
		expect(props.onClose).not.toHaveBeenCalled();
		expect(dependencies.toast.error).not.toHaveBeenCalled();
		view.changeGroup('group-b');
		expect(view.state().duplicateShare).toBe(false);
		dependencies.shareToGroup.mockRejectedValueOnce(duplicate);
		await view.submit();
		await view.submit('add');
		expect(dependencies.shareToGroup).toHaveBeenLastCalledWith('synthetic-token', 'group-b', expect.objectContaining({
			note: 'Keep this group summary', tags: ['Methods'], duplicate_policy: 'add'
		}));
		expect(props.onClose).toHaveBeenCalledTimes(1);
	});

	it('prefills the current paper and preserves edits made while its summary loads', async () => {
		const { view, dependencies } = dialog();
		const old = deferred();
		const current = deferred();
		dependencies.getPaper.mockReturnValueOnce(old.promise).mockReturnValueOnce(current.promise);
		const first = view.selectPaper('paper-old');
		const second = view.selectPaper('paper-current');
		old.resolve({ metadata: { bib: { summary: 'Old synthetic summary' } } });
		await first;
		expect(view.state().note).toBe('');
		current.resolve({ metadata: { bib: { summary: 'Current synthetic summary' } } });
		await second;
		expect(view.state().note).toBe('Current synthetic summary');
		const next = deferred();
		dependencies.getPaper.mockReturnValueOnce(next.promise);
		const third = view.selectPaper('paper-next');
		view.editNote('A manual synthetic note');
		next.resolve({ metadata: { bib: { summary: 'Next synthetic summary' } } });
		await third;
		expect(view.state().note).toBe('A manual synthetic note');
	});

	it('loads older paper pages and searches the server across the whole library', async () => {
		const { view, dependencies } = dialog({ paper: null });
		const recent = Array.from({ length: 30 }, (_, index) => ({ id: `paper-${index}`, title: `Synthetic paper ${index}` }));
		const older = { id: 'paper-older', title: 'Older synthetic paper' };
		dependencies.listPapers.mockResolvedValueOnce({ items: recent, page: 1, page_size: 30, total: 31 });
		await view.loadPapers('', 1);
		dependencies.listPapers.mockResolvedValueOnce({ items: [older], page: 2, page_size: 30, total: 31 });
		await view.loadPapers('', 2);
		expect(view.state().papers).toHaveLength(31);
		expect(view.state().papers.at(-1)).toEqual({ value: older.id, label: older.title });
		dependencies.listPapers.mockResolvedValueOnce({ items: [older], page: 1, page_size: 30, total: 1 });
		await view.loadPapers('Older synthetic', 1);
		expect(dependencies.listPapers).toHaveBeenLastCalledWith('synthetic-token', 'Older synthetic', 1, expect.any(AbortSignal));
		expect(view.state().papers).toEqual([{ value: older.id, label: older.title }]);
	});

	it('uses Enter in the paper search for searching without submitting the share form', async () => {
		const { view, dependencies } = dialog({ paper: null });
		const preventDefault = vi.fn();
		await view.search('  Older synthetic  ', { key: 'Enter', preventDefault });
		expect(preventDefault).toHaveBeenCalledTimes(1);
		expect(dependencies.listPapers).toHaveBeenCalledWith('synthetic-token', 'Older synthetic', 1, expect.any(AbortSignal));
		expect(dependencies.shareToGroup).not.toHaveBeenCalled();
	});

	it('discards stale search results and aborts pending work when the dialog closes', async () => {
		const { view, dependencies, destroy } = dialog({ paper: null });
		const old = deferred();
		dependencies.listPapers.mockReturnValueOnce(old.promise);
		const first = view.loadPapers('Old', 1);
		const oldSignal = dependencies.listPapers.mock.calls[0][3];
		dependencies.listPapers.mockResolvedValueOnce({ items: [{ id: 'current', title: 'Current synthetic paper' }], page: 1, total: 1, page_size: 30 });
		await view.loadPapers('Current', 1);
		expect(oldSignal.aborted).toBe(true);
		old.resolve({ items: [{ id: 'old', title: 'Old synthetic paper' }], page: 1, total: 1 });
		await first;
		expect(view.state().papers[0].value).toBe('current');
		const pending = deferred();
		dependencies.listPapers.mockReturnValueOnce(pending.promise);
		const closing = view.loadPapers('Closing', 1);
		destroy();
		expect(dependencies.listPapers.mock.calls[2][3].aborted).toBe(true);
		pending.reject(new Error('Synthetic aborted request'));
		await closing;
		expect(dependencies.toast.error).not.toHaveBeenCalled();
	});
});
