import { readFileSync } from 'node:fs';
import ts from 'typescript';
import { afterEach, describe, expect, it, vi } from 'vitest';

// Exercise the research group's real async actions with synthetic records, without a browser or API.
const source = readFileSync(new URL('./LibraryGroup.svelte', import.meta.url), 'utf8');
const script = source.match(/<script lang="ts">([\s\S]*?)<\/script>/)![1];
const instance = ts.transpileModule(script, {
	compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext },
	transformers: {
		before: [(context) => (root) => ts.visitEachChild(root, (node) => {
			if (ts.isImportDeclaration(node) || ts.isLabeledStatement(node)) return undefined;
			if (ts.isFunctionDeclaration(node)) return context.factory.updateFunctionDeclaration(node, node.modifiers?.filter((modifier) => modifier.kind !== ts.SyntaxKind.ExportKeyword),
				node.asteriskToken, node.name, node.typeParameters, node.parameters, node.type, node.body);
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
const { getContext, onDestroy, toast, getResearchGroup, listGroupShares, listGroupMembers, listTermProposals, openGroupShare, goto, $i18n } = dependencies;
const { listPapers, submitShareRequest, decideShareRequest, listShareRequests, updateShareVersion, updateGroupShare, GraphIcon, ChatBubbles, HistoryIcon, Pencil, ArrowPath, Trash, LibraryIcon, Clip } = dependencies;
const { listJoinRequests, decideJoinRequest, Download, shareContentUrl, saveDownload } = dependencies;
${instance}
return {
 load, openTab, open, filterTag, toggleShareSort, filter, markPaperNotificationsRead,
 changeGroup(id) { groupId = id; return load(id); },
 search(value) { query = value; return searchShares(); },
 filterPeople(nextAuthor, nextSharers) { author = nextAuthor; sharers = nextSharers; return searchShares(); },
 currentTab() { return tab; },
 act(share, action) { shareAction(share, action); },
 graph() { return { showGraph, graphShare, graphTags, graphAuthor, graphSharers, graphQuery, graphDays }; },
 loadMore() { return searchShares(true); },
 seek(day, offset) { shareView = 'timeline'; return seekShareDay(day, offset); },
 setupRole(role) { manager = role === 'manager'; },
 actions(inLibrary = false) { return shareActions(manager, inLibrary).map(item => item.id); },
 menu() { return shareActions(manager).map(({id, label, notice}) => ({id, label, notice})); },
 editTime(share, next) { shareAction(share, 'edit'); const initial = editShareTime; editShareTime = next; return {initial, save: saveShare}; },
 submitDetails(share, note) { shareAction(share, 'edit'); editNote = note; return saveShare(); },
 chooseVersion, loadVersionPapers,
 submitVersion(id) { versionPaperId = id; return updateVersion(); },
 reviewShareRequest, decideJoin,
 reply(id, text) { replies[id] = text; },
 setGroup(value) { group = value; },
 approvalState() { return { shareRequests, ownPapers, joinRequests }; },
 state() { return { group, shares, members, busy, selectedTags, shareSort, shareDayCounts, shareTotal, author, sharers, authorOptions, sharerOptions }; }
};
`);
const deferred = <T>() => {
 let resolve!: (value: T) => void;
 const promise = new Promise<T>((done) => { resolve = done; });
 return { promise, resolve };
};
function group() {
 vi.stubGlobal('localStorage', { token: 'synthetic-token' });
 const dependencies = {
  getContext: vi.fn(), onDestroy: vi.fn(), toast: {error: vi.fn(), success: vi.fn()}, $i18n: { t: (key) => key },
  getResearchGroup: vi.fn(async (token, id): Promise<Record<string, unknown>> => ({ id, name: id, role: 'member', settings: { glossary: {}, categories: [] }})),
  listGroupShares: vi.fn(async (): Promise<Record<string, unknown>> => ({ items: [] })), listGroupMembers: vi.fn(async () => ({items: []})),
  listTermProposals: vi.fn(async () => ({items: []})),
  openGroupShare: vi.fn(async () => ({id: 'paper-1'})), goto: vi.fn(async () => {}),
  shareContentUrl: (id: string) => '/groups/shares/' + id + '/content', saveDownload: vi.fn(),
  listPapers: vi.fn(), submitShareRequest: vi.fn(), decideShareRequest: vi.fn(),
  listShareRequests: vi.fn(), updateShareVersion: vi.fn(), updateGroupShare: vi.fn(),
  listJoinRequests: vi.fn(async () => ({items: []})), decideJoinRequest: vi.fn()
 };
 const onPaperOpened = vi.fn();
 return { view: createInstance(dependencies, {groupId: 'group-a', groups: [], currentUserId: 'member', onChanged: vi.fn(), onPaperOpened, initialTab:'papers', tab: 'papers', sidebar: true, selectedTags: [], sharers: [], tagOptions: [], sharerOptions: []}), dependencies, onPaperOpened };
}
afterEach(() => { vi.unstubAllGlobals(); });
describe('Shared paper approvals', () => {
 it('submits changes as a member, including a replacement on the second page', async () => {
  const {view, dependencies} = group();
  view.setupRole('member');
  const share = {id: 'share', library_paper_id: 'old', tags: ['Methods'], note: 'Before', user_id: 'another-member', created_at: 1735752000};
  expect(view.actions()).toEqual(['save', 'download', 'graph', 'discussion', 'supplements', 'history', 'edit', 'version']);
  expect(view.actions(true)).toEqual(['download', 'graph', 'discussion', 'supplements', 'history', 'edit', 'version']);
  await view.submitDetails(share, 'After');
  expect(dependencies.submitShareRequest).toHaveBeenCalledWith('synthetic-token', 'share', {
   kind: 'metadata', changes: {note: 'After'}
  });
  dependencies.listPapers.mockResolvedValueOnce({items:[{id:'old', title:'Current'}], page_size:30, total:31});
  dependencies.listPapers.mockResolvedValueOnce({items:[{id:'paper-31', title:'Replacement'}], page_size:30, total:31});
  await view.chooseVersion(share);
  await view.loadVersionPapers(true);
  expect(dependencies.listPapers).toHaveBeenLastCalledWith('synthetic-token', '', 2, expect.any(AbortSignal));
  expect(view.approvalState().ownPapers).toEqual([{value:'paper-31', label:'Replacement'}]);
  await view.submitVersion('paper-31');
  expect(dependencies.submitShareRequest).toHaveBeenLastCalledWith('synthetic-token', 'share', {kind:'version', paper_id:'paper-31'});
  expect(dependencies.updateGroupShare).not.toHaveBeenCalled();
  expect(dependencies.updateShareVersion).not.toHaveBeenCalled();
 });
 it('restricts request decisions to PI and displays the returned status', async () => {
  const {view, dependencies} = group();
  const proposal = {id:'request-1', status:'pending', kind:'metadata'};
  dependencies.listShareRequests.mockResolvedValue({items:[proposal]});
  await view.openTab('requests', 'group-a');
  view.setupRole('member');
  await view.reviewShareRequest(proposal, true);
  expect(dependencies.decideShareRequest).not.toHaveBeenCalled();
  view.setupRole('manager');
  expect(view.actions()).toContain('delete');
  dependencies.decideShareRequest.mockResolvedValue({...proposal, status:'stale'});
  view.reply('request-1', 'Use the journal version');
  await view.reviewShareRequest(proposal, 'approve');
  expect(dependencies.decideShareRequest).toHaveBeenCalledWith('synthetic-token', 'group-a', 'request-1', 'approve', 'Use the journal version');
  expect(view.approvalState().shareRequests[0].status).toBe('stale');
 });
 it('keeps menu labels consistent and limits approval notices to member edits and versions', () => {
  const {view} = group();
  view.setupRole('member');
  const member = view.menu();
  expect(member.map(item => item.label)).toEqual(['Add to my bookshelf', 'Download original', 'Graph', 'Discussion', 'Supplementary materials', 'History', 'Edit details', 'Update version']);
  expect(member.filter(item => item.notice).map(item => item.id)).toEqual(['edit', 'version']);
  view.setupRole('manager');
  expect(view.menu().filter(item => item.notice)).toEqual([]);
 });
 it('downloads the group revision without opening a reading copy', async () => {
  const {view, dependencies} = group();
  const pdf = new Response('pdf');
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(pdf));
  view.act({id: 'share', filename: '原文.pdf', library_paper_id: 'personal'}, 'download');
  await vi.waitFor(() => expect(dependencies.saveDownload).toHaveBeenCalledWith(pdf, '原文.pdf'));
  expect(fetch).toHaveBeenCalledWith('/groups/shares/share/content', {headers: {Authorization: 'Bearer synthetic-token'}});
  expect(dependencies.openGroupShare).not.toHaveBeenCalled();
  expect(dependencies.goto).not.toHaveBeenCalled();
 });
 it('edits the share time in Beijing time without depending on the browser time zone', async () => {
  const {view, dependencies} = group();
  view.setupRole('manager');
  const share = {id: 'share', tags: [], note: '', created_at: Date.parse('2025-01-01T17:39:07Z') / 1000};
  const form = view.editTime(share, '2025-01-03T01:42:09');
  expect(form.initial).toBe('2025-01-02T01:39:07');
  await form.save();
  expect(dependencies.updateGroupShare).toHaveBeenCalledWith('synthetic-token', 'share', {
   created_at: Date.parse('2025-01-02T17:42:09Z') / 1000
  });
  expect(dependencies.submitShareRequest).not.toHaveBeenCalled();
 });
 it('lets members request a new share time, sent only when it changed', async () => {
  const {view, dependencies} = group();
  view.setupRole('member');
  const share = {id: 'share', tags: [], note: 'Same', created_at: Date.parse('2025-01-01T17:39:07Z') / 1000};
  const form = view.editTime(share, '2025-01-03T01:42:09');
  await form.save();
  expect(dependencies.submitShareRequest).toHaveBeenCalledWith('synthetic-token', 'share', {
   kind: 'metadata', changes: {created_at: Date.parse('2025-01-02T17:42:09Z') / 1000}
  });
  await view.submitDetails(share, 'Changed');
  expect(dependencies.submitShareRequest).toHaveBeenLastCalledWith('synthetic-token', 'share', {kind: 'metadata', changes: {note: 'Changed'}});
  expect(dependencies.updateGroupShare).not.toHaveBeenCalled();
 });
});
describe('Research group navigation and loading', () => {
 it('loads papers first and loads each tab only when opened', async () => {
  const {view, dependencies} = group();
  await view.load('group-a');
  expect(dependencies.listGroupMembers).not.toHaveBeenCalled();
  expect(dependencies.listTermProposals).not.toHaveBeenCalled();
  await view.openTab('members','group-a');
  await view.openTab('members','group-a');
  expect(dependencies.listGroupMembers).toHaveBeenCalledTimes(1);
  // The terms tab loads its own suggestions.
  await view.openTab('terms','group-a');
  expect(dependencies.listTermProposals).not.toHaveBeenCalled();
 });
 it('ignores old group responses after navigation', async () => {
  const {view, dependencies} = group(); const old=deferred<Record<string, unknown>>();
  dependencies.getResearchGroup.mockReturnValueOnce(old.promise);
  const pending=view.load('group-a');
  await view.changeGroup('group-b');
  old.resolve({id:'group-a',name:'Old group',settings:{}}); await pending;
  expect(view.state().group.id).toBe('group-b'); expect(view.state().busy).toBe(false);
 });
 it('keeps the newest search results when earlier requests finish late', async () => {
  const {view, dependencies}=group(); await view.load('group-a'); const old=deferred<Record<string, unknown>>();
  dependencies.listGroupShares.mockReturnValueOnce(old.promise);
  const pending=view.search('old'); dependencies.listGroupShares.mockResolvedValueOnce({items:[{id:'new'}]});
  await view.search('new'); old.resolve({items:[{id:'old'}]}); await pending;
  expect(view.state().shares).toEqual([{id:'new'}]);
 });
 it('keeps full filtered day counts as additional pages load', async () => {
  const {view, dependencies} = group();
  const dayCounts = {'2026-06-23': 3, '2026-06-22': 1};
  dependencies.listGroupShares.mockResolvedValueOnce({
   items: [{id: 'new-1', shared_day: '2026-06-23'}], day_counts: dayCounts, total: 4
  });
  await view.load('group-a');
  dependencies.listGroupShares.mockResolvedValueOnce({
   items: [{id: 'new-2', shared_day: '2026-06-23'}], day_counts: dayCounts, total: 4
  });
  await view.loadMore();
  expect(dependencies.listGroupShares).toHaveBeenLastCalledWith(
   'synthetic-token', 'group-a', '', expect.any(AbortSignal), {tags: [], days: null, sort: 'newest', offset: 1}
  );
  expect(view.state().shares).toHaveLength(2);
  expect(view.state().shareDayCounts).toEqual(dayCounts);
  expect(view.state().shareTotal).toBe(4);
 });
 it('fetches a day start outside the current window even if some shares from that day are already loaded', async () => {
  const {view, dependencies} = group();
  const day = '2026-06-24';
  const nextDay = '2026-06-25';
  const result = (id, shared_day) => ({items: [{id, shared_day}], day_counts: {[day]: 4, [nextDay]: 10}, total: 14});
  dependencies.listGroupShares.mockResolvedValueOnce(result('latest', nextDay));
  await view.load('group-a');
  dependencies.listGroupShares.mockResolvedValueOnce(result('middle', day));
  await view.seek(day, 12);
  dependencies.listGroupShares.mockResolvedValueOnce(result('first', day));
  await view.seek(day, 10);
  expect(dependencies.listGroupShares).toHaveBeenLastCalledWith(
   'synthetic-token', 'group-a', '', expect.any(AbortSignal), {tags: [], days: null, sort: 'newest', offset: 10}
  );
  expect(view.state().shares[0].id).toBe('first');
  await view.seek(day, 10);
  expect(dependencies.listGroupShares).toHaveBeenCalledTimes(3);
 });
 it('refreshes shared evidence before opening and retains group context', async () => {
  const {view, dependencies}=group();
  await view.open({id:'share-1',library_paper_id:'existing-copy'},'discussion');
  expect(dependencies.openGroupShare).toHaveBeenCalledWith('synthetic-token','share-1');
  expect(dependencies.goto).toHaveBeenCalledWith('/library/papers/paper-1?group=group-a&share=share-1&panel=discussion');
 });
 it('opens a supplementary search hit at its page in the shared paper reader', async () => {
  const {view, dependencies} = group();
  await view.open({id:'share-1'}, '', {id:'attachment-1', page:4});
  expect(dependencies.goto).toHaveBeenCalledWith('/library/papers/paper-1?group=group-a&share=share-1&supplement=attachment-1&supplementPage=4');
 });
 it('combines tag filters and changes sharing date order without leaving the group', async () => {
  const {view, dependencies}=group(); await view.load('group-a');
  view.filterTag('Methods'); view.filterTag('Review'); view.toggleShareSort();
  expect(dependencies.listGroupShares).toHaveBeenLastCalledWith('synthetic-token', 'group-a', '', expect.any(AbortSignal), {tags:['Methods','Review'],days:null,sort:'oldest'});
  view.filterTag('Methods');
  expect(view.state().selectedTags).toEqual(['Review']);
 });
 it('filters by author and sharer, uses the list scope for the graph and resets on group change', async () => {
  const {view, dependencies}=group();
  dependencies.listGroupShares.mockResolvedValue({items: [], authors: [{name: 'Ada Lovelace', count: 2}], sharers: [{user_id: 'u1', name: 'Bo', count: 1}]});
  await view.load('group-a');
  expect(view.state().authorOptions).toEqual([{name: 'Ada Lovelace', count: 2}]);
  await view.filterPeople('Ada Lovelace', ['u1', 'u2']);
  expect(dependencies.listGroupShares).toHaveBeenLastCalledWith('synthetic-token', 'group-a', '', expect.any(AbortSignal),
   {tags: [], days: null, author: 'Ada Lovelace', sharer: ['u1', 'u2'], sort: 'newest'});
  view.act({id: 'share-1', title: 'Paper'}, 'graph');
  expect(view.graph()).toMatchObject({showGraph: true, graphShare: {id: 'share-1'}, graphAuthor: 'Ada Lovelace', graphSharers: ['u1', 'u2']});
  expect(dependencies.goto).not.toHaveBeenCalled();
  await view.changeGroup('group-b');
  expect(view.state()).toMatchObject({author: '', sharers: []});
 });
 it('applies sidebar tag and sharer filters on the papers section', async () => {
  const {view, dependencies}=group(); await view.load('group-a');
  await view.openTab('members', 'group-a');
  view.filter({sharers: ['u1']});
  expect(view.currentTab()).toBe('papers');
  view.filter({tags: ['Methods']});
  expect(dependencies.listGroupShares).toHaveBeenLastCalledWith('synthetic-token', 'group-a', '', expect.any(AbortSignal),
   {tags: ['Methods'], days: null, sharer: ['u1'], sort: 'newest'});
  view.filter({sharers: []});
  expect(dependencies.listGroupShares).toHaveBeenLastCalledWith('synthetic-token', 'group-a', '', expect.any(AbortSignal),
   {tags: ['Methods'], days: null, sort: 'newest'});
 });
 it('lets a manager approve a pending member once and refreshes the roster', async () => {
  const {view, dependencies} = group();
  view.setGroup({id: 'group-a', role: 'manager'});
  const pending = {id: 'join-1', user_id: 'newcomer', name: 'New', status: 'pending', created_at: 1};
  const approved = {...pending, status: 'approved', decided_by_name: 'PI'};
  dependencies.listJoinRequests.mockResolvedValueOnce({items: [pending]}).mockResolvedValueOnce({items: [approved]});
  await view.openTab('members', 'group-a');
  expect(view.approvalState().joinRequests).toEqual([pending]);
  dependencies.decideJoinRequest.mockResolvedValue(approved);
  await view.decideJoin(pending, true);
  expect(dependencies.decideJoinRequest).toHaveBeenCalledWith('synthetic-token', 'group-a', 'join-1', true);
  expect(dependencies.listGroupMembers).toHaveBeenCalledTimes(2);
  expect(view.approvalState().joinRequests.map((item) => item.status)).toEqual(['approved']);
 });
 it('clears the new-share dot once the share is opened', async () => {
  const {view, dependencies, onPaperOpened}=group();
  dependencies.listGroupShares.mockResolvedValueOnce({items: [{id: 'share-1', is_new: true}]});
  await view.load('group-a');
  await view.open(view.state().shares[0]);
  expect(view.state().shares[0].is_new).toBe(false);
  expect(onPaperOpened).toHaveBeenCalledWith('share-1');
  expect(dependencies.goto).toHaveBeenCalledWith('/library/papers/paper-1?group=group-a&share=share-1');
 });
 it('keeps read papers cleared when an older catalog response finishes', async () => {
  const {view, dependencies} = group();
  const items = [{id: 'share-1', is_new: true}, {id: 'share-2', is_new: true}];
  dependencies.listGroupShares.mockResolvedValueOnce({items});
  await view.load('group-a');
  for (const [read, expected] of [['share-1', [false, true]], [undefined, [false, false]]] as const) {
   const stale = deferred<{items: typeof items}>();
   dependencies.listGroupShares.mockReturnValueOnce(stale.promise);
   const loading = view.search('new search');
   view.markPaperNotificationsRead(read);
   expect(view.state().shares.map((item) => item.is_new)).toEqual(expected);
   stale.resolve({items});
   await loading;
   expect(view.state().shares.map((item) => item.is_new)).toEqual(expected);
  }
  dependencies.listGroupShares.mockResolvedValueOnce({items});
  await view.search('fresh search');
  expect(view.state().shares.map((item) => item.is_new)).toEqual([true, true]);
 });
});
