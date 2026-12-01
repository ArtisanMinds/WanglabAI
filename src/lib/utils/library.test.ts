import { describe, expect, it } from 'vitest';
import { authorAffiliations, cleanLibraryDoi, libraryAuthorEmail, libraryAuthorOrcid, libraryAuthorRoleKeys, libraryAuthorMarks, libraryColumnPreferences, libraryColumnWidths, libraryJobMilestones, libraryJobNote, libraryKeywords, libraryMetadataUrl, libraryPaperTags, libraryTaskError, nextSort, sortDirection } from './library';

it('explains provider filtering of unfinished pages without misclassifying other failures', () => {
	const job = { kind: 'guide', status: 'failed', error: 'recognition_incomplete' };
	expect(libraryJobNote({ ...job, result: { errors: { 1: 'model_content_filtered' } } }))
		.toBe(libraryTaskError('model_content_filtered'));
	expect(libraryJobNote({ ...job, result: { errors: { 1: 'model_content_filtered', 2: 'recognition_failed' } } }))
		.toBe(libraryTaskError('recognition_incomplete'));
	expect(libraryJobNote(job)).toBe(libraryTaskError('recognition_incomplete'));
});

describe('Library task notes', () => {
	it('explains superseded search preparation without asking for a restart', () => {
		const superseded = libraryJobNote({ kind: 'embed', status: 'cancelled', error: 'document_parser_changed' });
		expect(superseded).toBe('Replaced by search preparation for the newer recognized text.');
		expect(superseded).not.toBe(libraryTaskError('document_parser_changed'));
		expect(libraryJobNote({ kind: 'translate', status: 'failed', error: 'document_parser_changed' })).toBe(libraryTaskError('document_parser_changed'));
		expect(libraryJobNote({ kind: 'embed', status: 'cancelled', error: null })).toBeNull();
	});
	it('reads the paper record again only when a task reaches a new status, stage or saved source', () => {
		const guide = { id: 'guide', status: 'running', result: { stage: 'pages', done: [0], total: 9 } };
		const base = libraryJobMilestones([guide]);
		expect(libraryJobMilestones([{ ...guide, result: { stage: 'pages', done: [0, 1, 2], total: 9 } }])).toBe(base);
		expect(libraryJobMilestones([{ ...guide, result: { stage: 'graph', graph_batches_done: 1 } }])).not.toBe(base);
		expect(libraryJobMilestones([{ ...guide, result: { stage: 'pages', source_version: 'sha:vision-1' } }])).not.toBe(base);
		expect(libraryJobMilestones([{ ...guide, status: 'completed' }])).not.toBe(base);
		expect(libraryJobMilestones([guide, { id: 'embed', status: 'queued', result: null }])).not.toBe(base);
	});
	it('names the pipeline failures reported by parsing and search preparation', () => {
		const fallback = libraryTaskError('unknown_code');
		for (const code of ['embedding_model_mismatch', 'semantic_unavailable', 'password_required', 'invalid_pdf'])
			expect(libraryJobNote({ kind: 'embed', status: 'failed', error: code })).not.toBe(fallback);
	});
});

describe('Library metadata', () => {
	it('keeps header sorts on the selected column while reversing the actual API direction', () => {
		for (const [column, natural] of Object.entries({title:'asc',year:'desc',journal:'asc',impact:'desc',added:'desc'})) {
			const first = nextSort('updated',column), second = nextSort(first,column), third = nextSort(second,column);
			expect(first).toBe(column);
			expect(sortDirection(first,column)).toBe(natural);
			expect(sortDirection(second,column)).toBe(natural==='asc'?'desc':'asc');
			expect(third).toBe(column);
			expect(sortDirection(first,'other')).toBeNull();
		}
	});
	it('bounds persisted widths and ignores obsolete or invalid column dimensions', () => {
		expect(libraryColumnWidths({authors:200.4,year:-20,journal:999,impact:NaN,tags:'120',removed:80},['authors','year','journal','impact','tags'])).toEqual({authors:200,year:48,journal:480});
		expect(libraryColumnWidths(null,['authors'])).toEqual({});
	});
	it('uses plus and star marks without turning author details into role prose', () => {
		expect(libraryAuthorMarks({name:'First', corresponding:true},0)).toEqual(['+', '*']);
		expect(libraryAuthorMarks({name:'Equal', co_first:true},1)).toEqual(['+']);
		expect(libraryAuthorMarks({name:'Other'},2)).toEqual([]);
	});
	it('migrates the combined impact column and preserves explicit new preferences and order', () => {
		const keys=['authors','impact','quartile','added'];
		expect(libraryColumnPreferences({visible:['impact']},keys,[]).filter(c=>c.visible).map(c=>c.id)).toEqual(['impact','quartile']);
		expect(libraryColumnPreferences({version:2,visible:['impact'],order:['added','impact']},keys,[])).toEqual([{id:'added',visible:false},{id:'impact',visible:true},{id:'authors',visible:false},{id:'quartile',visible:false}]);
	});
	it('keeps reader tags and legacy categories in one tag vocabulary', () => {
		expect(libraryPaperTags({ tags: ['手工标签', 'shared'], metadata: { bib: { categories: ['shared', '旧分类'] } } })).toEqual(['手工标签', 'shared', '旧分类']);
		expect(libraryPaperTags({ tags: ['手工标签'], metadata: { bib: { categories: [] } } })).toEqual(['手工标签']);
	});
	it('defaults only the first author and gives co-first priority while keeping corresponding', () => {
		expect(libraryAuthorRoleKeys({ name: 'Ada' }, 0)).toEqual(['First author badge']);
		expect(libraryAuthorRoleKeys({ name: 'Ada', co_first: true, corresponding: true }, 0)).toEqual(['Co-first author badge', 'Corresponding author badge']);
		expect(libraryAuthorRoleKeys({ name: 'Bo', corresponding: true }, 1)).toEqual(['Corresponding author badge']);
		expect(libraryAuthorRoleKeys({ name: 'Cy' }, 2)).toEqual([]);
	});

	it('keeps explicit empty Chinese keywords and recovers legacy language lists', () => {
		expect(libraryKeywords({ language: 'en', keywords: ['robotics'], keywords_translation: ['机器人'] })).toEqual({ en: ['robotics'], zh: ['机器人'] });
		expect(libraryKeywords({ keywords_zh: [], keywords_en: ['robotics'], keywords_translation: ['机器人'] })).toEqual({ en: ['robotics'], zh: [] });
		expect(libraryKeywords({ language: 'fr', keywords: ['apprentissage'], keywords_translation: ['机器学习'] })).toEqual({ en: [], zh: ['机器学习'] });
		expect(libraryKeywords({ keywords: ['ロボット', '로봇'] })).toEqual({ en: [], zh: [] });
	});

	it('resolves each author institution by its own identity references', () => {
		const affiliations = [{ id: 'lab-a', name: 'Lab A' }, { id: 'lab-b', name: 'Lab B' }];
		expect(authorAffiliations({ id: 'author-a', name: 'Ada', affiliation_ids: ['lab-b'], affiliation: ['Lab B'] }, affiliations)).toEqual(['Lab B']);
		expect(authorAffiliations({ name: 'Ada', affiliation_ids: ['lab-b'], affiliation: ['lab-b', 'Lab B'] }, affiliations)).toEqual(['Lab B']);
		expect(authorAffiliations({ name: 'Ada', affiliation: ['lab-a'] }, affiliations)).toEqual(['Lab A']);
		expect(authorAffiliations({ name: 'Ada', affiliation_ids: ['aff-9'], affiliation: ['aff-9', '3M'] }, affiliations)).toEqual(['3M']);
	});

	it('shows only safe author contact links and removes DOI presentation artifacts', () => {
		expect(libraryMetadataUrl('javascript:alert(1)')).toBeNull();
		expect(libraryMetadataUrl('https://user:pass@example.edu')).toBeNull();
		expect(libraryMetadataUrl('https://example.edu/ada')).toBe('https://example.edu/ada');
		expect(libraryAuthorEmail('ada@example.edu?subject=bad')).toBeNull();
		expect(libraryAuthorEmail('ada@example.edu')).toBe('ada@example.edu');
		expect(libraryAuthorOrcid('javascript:0000-0002-1825-0097')).toBeNull();
		expect(libraryAuthorOrcid('https://orcid.org/0000-0002-1825-0097')).toBe('0000-0002-1825-0097');
		expect(cleanLibraryDoi(String.raw`\url{https://doi.org/10.1000/ABC}`)).toBe('10.1000/abc');
		expect(cleanLibraryDoi(String.raw`$10.1000/ABC$\text{artifact}`)).toBe('10.1000/abc');
	});
});
