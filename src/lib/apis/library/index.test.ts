import { afterEach, describe, expect, it, vi } from 'vitest';
import { libraryResponse, getLibraryGraph, getLibraryGraphIndexStatus, getOutputStats, getGroupStats, listGroupMembers, listGroupShares, listPapers, listSavedTranslations, memberIdentities, paperVersionUrl, replacePaperPdf, searchLibrary, userTagGroups } from './index';

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

describe('Saved PDF translations', () => {
	it('uses the reader selection on every page, including saved translations from older settings', async () => {
		const items = Array.from({ length: 501 }, (_, index) => ({ id: `saved-${index}`, model_id: 'previous-model' }));
		const fetchMock = vi.fn().mockImplementation(async (path) => {
			const query = new URL(path, 'http://library.test').searchParams;
			expect(query.get('reading')).toBe('true');
			expect(query.has('current_translation')).toBe(false);
			const offset = Number(query.get('offset'));
			return new Response(JSON.stringify({ items: items.slice(offset, offset + 500), total: items.length }));
		});
		vi.stubGlobal('fetch', fetchMock);
		expect(await listSavedTranslations('token', 'paper')).toEqual(items);
		expect(fetchMock).toHaveBeenCalledTimes(2);
	});
});

describe('Library errors', () => {
 it('preserves the funding explanation and duplicate metadata returned by the server', async () => {
  const detail = { code: 'group_funding_required', message: 'The group PI has insufficient balance to cover the shared guide. No credits were transferred. Contact the PI, then try again.' };
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail }), { status: 402 })));
  await expect(libraryResponse('token', '/groups/lab/shares', { method: 'POST' })).rejects.toMatchObject({
   message: detail.message, status: 402, code: detail.code, detail
  });
 });
});

describe('Library combined scope', () => {
	it('keeps group multi-tag filters intact and sends large selections as JSON', async () => {
		const fetchMock = vi.fn().mockImplementation(async () => new Response(JSON.stringify({ items: [], total: 0 })));
		vi.stubGlobal('fetch', fetchMock);
		await listGroupShares('token', 'synthetic-group', 'scope', undefined, { tags: ['tag, with comma', '研究 标签'], sort: 'oldest', article_type: 'review' });
		const params = new URL(fetchMock.mock.calls[0][0], 'http://synthetic.test').searchParams;
		expect(params.getAll('tags')).toEqual(['tag, with comma', '研究 标签']);
		expect(params.get('sort')).toBe('oldest');
		expect(params.get('article_type')).toBe('review');
		const filters = { tags: Array.from({ length: 120 }, (_, index) => `${index}研究标签`.repeat(10)), days: 30, sort: 'oldest' as const, offset: 200, article_type: 'review' };
		await listGroupShares('token', 'synthetic-group', 'scope', undefined, filters);
		expect(fetchMock.mock.calls[1][0]).toMatch(/\/groups\/synthetic-group\/shares\/search$/);
		expect(fetchMock.mock.calls[1][1].method).toBe('POST');
		expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({ query: 'scope', ...filters, limit: 30 });
	});
	it('sends the same bookshelf, tags and favorite scope to metadata and hybrid search', async () => {
		const fetchMock = vi.fn().mockImplementation(async () => new Response(JSON.stringify({ items: [], total: 0 })));
		vi.stubGlobal('fetch', fetchMock);
		const scope = { folder_id: 'nested-bookshelf', tags: ['研究 tag', 'O\'Reilly "tag"'], favorite: true, article_type: 'report' };
		await listPapers('token', 'query', 1, undefined, undefined, scope);
		const params = new URL(fetchMock.mock.calls[0][0], 'http://synthetic.test').searchParams;
		expect(params.get('folder_id')).toBe(scope.folder_id);
		expect(params.getAll('tags')).toEqual(scope.tags);
		expect(params.get('favorite')).toBe('true');
		expect(params.get('article_type')).toBe('report');
		await searchLibrary('token', 'query', [], undefined, scope);
		expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({ query: 'query', paper_ids: [], limit: 12, ...scope });
	});
	it('sends a large personal tag scope through JSON with the same pagination and timeline', async () => {
		const fetchMock = vi.fn().mockImplementation(async () => new Response(JSON.stringify({ items: [], total: 0 })));
		vi.stubGlobal('fetch', fetchMock);
		const filters = { tags: Array.from({ length: 120 }, (_, index) => `${index}研究标签`.repeat(10)),
			favorite: false, sort: 'added:asc', timeline: true, article_type: 'comment' };
		await listPapers('token', 'query', 3, undefined, 'nested-bookshelf', filters);
		expect(fetchMock.mock.calls[0][0]).toMatch(/\/papers\/search$/);
		expect(fetchMock.mock.calls[0][1].method).toBe('POST');
		expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ query: 'query', page: 3, page_size: 30,
			folder_id: 'nested-bookshelf', ...filters });
	});
});

describe('Paper versions', () => {
	it('uploads a replacement PDF and reports a library duplicate with its code', async () => {
		const fetchMock = vi.fn()
			.mockResolvedValueOnce(new Response(JSON.stringify({ detail: { code: 'library_duplicate', own: true, groups: [] } }), { status: 409 }))
			.mockResolvedValueOnce(new Response(JSON.stringify({ id: 'paper/1', shared_previous_version: true })));
		vi.stubGlobal('fetch', fetchMock);
		const file = new File(['%PDF-1.7'], 'v2.pdf', { type: 'application/pdf' });
		await expect(replacePaperPdf('token', 'paper/1', file, 'confirm')).rejects.toMatchObject({ status: 409, code: 'library_duplicate' });
		expect(fetchMock.mock.calls[0][0]).toMatch(/\/papers\/paper%2F1\/replace\?duplicate_policy=confirm$/);
		expect(fetchMock.mock.calls[0][1].method).toBe('POST');
		expect((fetchMock.mock.calls[0][1].body as FormData).get('file')).toBeInstanceOf(File);
		expect((await replacePaperPdf('token', 'paper/1', file, 'add')).shared_previous_version).toBe(true);
		expect(paperVersionUrl('paper/1', 'doc')).toMatch(/\/papers\/paper%2F1\/versions\/doc\/content$/);
	});
});

describe('Research group membership', () => {
	it('requests the last complete week for both sharing statistics and member contributions', async () => {
		const fetchMock = vi.fn().mockImplementation(async () => new Response('{}'));
		vi.stubGlobal('fetch', fetchMock);
		await getGroupStats('token', 'lab', 'last_week');
		await listGroupMembers('token', 'lab', 'last_week');
		await getGroupStats('token', 'lab');
		expect(fetchMock.mock.calls.map(([url]) => new URL(url, 'http://synthetic.test').searchParams.get('period')))
			.toEqual(['last_week', 'last_week', '1w']);
	});

	it('combines article type with overview dates, positions and pagination', async () => {
		const fetchMock = vi.fn().mockImplementation(async () => new Response('{}'));
		vi.stubGlobal('fetch', fetchMock);
		await getOutputStats('token', 'lab', 2024, {role:'led', position:['first','corresponding'],page:2,article_type:'review'});
		const query = new URL(fetchMock.mock.calls[0][0], 'http://synthetic.test').searchParams;
		expect(query.get('article_type')).toBe('review');
		expect(query.getAll('position')).toEqual(['first','corresponding']);
		expect(query.get('year')).toBe('2024');
		expect(query.get('role')).toBe('led');
		expect(query.get('page')).toBe('2');
		await getGroupStats('token', 'lab', 'custom_weeks', {start:'2026-W40',end:'2026-W44'}, 'report');
		const sharing = new URL(fetchMock.mock.calls[1][0], 'http://synthetic.test').searchParams;
		expect(Object.fromEntries(sharing)).toEqual({period:'custom_weeks',start_week:'2026-W40',end_week:'2026-W44',article_type:'report'});
	});

	it('keeps graph contents and index status in the selected article type', async () => {
		const fetchMock = vi.fn().mockImplementation(async () => new Response('{}'));
		vi.stubGlobal('fetch', fetchMock);
		const scope = {group_id:'lab',collection:'output' as const,article_type:'review' as const,tags:['robotics']};
		await getLibraryGraph('token', [], scope);
		await getLibraryGraphIndexStatus('token', [], scope);
		expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({...scope,paper_ids:[],include_semantic_index:false});
		expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({...scope,paper_ids:[]});
	});

	it('finds groups named in the user overview 分组, ignoring a declined marker', () => {
		const groups = [{ id: 'a', name: 'Human Factors Lab' }, { id: 'b', name: 'Sensors' }, { id: 'c', name: 'A/B Lab' }];
		expect(userTagGroups('Sensors， Human Factors Lab', groups).map((group) => group.id)).toEqual(['a', 'b']);
		expect(userTagGroups('Human Factors Lab - 未接收', groups)).toEqual([]);
		expect(userTagGroups(' A/B Lab ', groups).map((group) => group.id)).toEqual(['c']);
		expect(userTagGroups('', groups)).toEqual([]);
	});

	it('offers the identities with Unassigned for newcomers and no Alumni', () => {
		expect(memberIdentities).toEqual(['PI', 'Faculty', 'Postdoc', 'PhD', 'Master', 'Undergrad', 'RA', 'Visiting', 'Unassigned']);
	});
});
