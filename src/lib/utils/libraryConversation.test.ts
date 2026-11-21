import { describe, expect, it } from 'vitest';
import type { LibraryJob } from '$lib/apis/library';
import { libraryConversationReadiness } from './libraryConversation';

const source = 'synthetic-sha:parse-2';
const current = () => ({
	id: 'synthetic-paper', status: 'ready', parse_version: 'parse-2', page_count: 2,
	metadata: { source_version: source, guide: {
		source_revision: 'synthetic-sha', parse_version: 'parse-2', source_version: source, complete: true,
		pipeline: {
			recognition: { status: 'ready', source_version: source, done_pages: [0, 1], total_pages: 2 },
			embedding: { status: 'ready', source_version: source, indexed_blocks: 12, total_blocks: 12 },
			graph: { status: 'ready', source_version: source, entities: 3, relations: 2 }
		}
	} }
});
const states = (paper: Parameters<typeof libraryConversationReadiness>[0] = current(), jobs: LibraryJob[] = []) =>
	libraryConversationReadiness(paper, jobs).map(stage => stage.state);
const job = (kind: string, status: string, paperId = 'synthetic-paper'): LibraryJob =>
	({ id: `synthetic-${kind}`, paper_id: paperId, kind, status, result: {}, model_id: null, error: null, created_at: 1 });

describe('Library conversation readiness', () => {
	it('shows stored quality results for this source, including an analyzed empty graph', () => {
		const paper = current();
		const pipeline = paper.metadata.guide.pipeline;
		pipeline.graph = { ...pipeline.graph, entities: 0, relations: 0 };
		Object.assign(pipeline, {
			materials: { source_version: source, status: 'partial', items: 3, unlocated: 1 },
			references: { source_version: source, status: 'ready', items: 7, missing_abstracts: 6 },
			translations: { source_version: source, status: 'partial', translated_blocks: 9, total_blocks: 9, citation_issues: 1 }
		});
		expect(states(paper)).toEqual(['ready', 'ready', 'ready', 'partial', 'ready', 'partial']);
		expect(libraryConversationReadiness(paper)[3]).toMatchObject({ completed: 2, total: 3 });
	});
	it('reports current-source complete recognition, vectors and graph independently', () => {
		expect(states()).toEqual(['ready', 'ready', 'ready']);
		expect(libraryConversationReadiness(current())).toEqual(expect.arrayContaining([
			expect.objectContaining({ kind: 'recognition', completed: 2, total: 2 }),
			expect.objectContaining({ kind: 'embedding', completed: 12, total: 12 })
		]));
	});

	it('keeps completed tasks from advertising readiness without matching stored data', () => {
		expect(states({ ...current(), metadata: {} }, [job('guide', 'completed'), job('embed', 'completed'), job('index', 'completed')]))
			.toEqual(['pending', 'pending', 'pending']);
		expect(libraryConversationReadiness(null).map(stage => stage.state)).toEqual(['pending', 'pending', 'pending']);
	});

	it('rejects old parser and different document source results', () => {
		expect(states({ ...current(), parse_version: 'parse-3' })).toEqual(['pending', 'pending', 'pending']);
		const paper = current();
		paper.metadata.source_version = 'other-sha:parse-2';
		expect(states(paper)).toEqual(['pending', 'pending', 'pending']);
	});

	it('never promotes indexed partial text or a partial graph to whole-paper readiness', () => {
		const paper = { ...current(), status: 'partial' };
		paper.metadata.guide.complete = false;
		paper.metadata.guide.pipeline.recognition = { status: 'partial', source_version: source, done_pages: [0], total_pages: 2 };
		expect(states(paper)).toEqual(['partial', 'partial', 'partial']);
	});

	it('requires every distinct page and every current text block for ready', () => {
		const paper = current();
		paper.metadata.guide.pipeline.recognition.done_pages = [0, 0, -1, 2];
		expect(states(paper)).toEqual(['partial', 'partial', 'partial']);
		const incompleteVectors = current();
		incompleteVectors.metadata.guide.pipeline.embedding.indexed_blocks = 8;
		expect(states(incompleteVectors)).toEqual(['ready', 'partial', 'ready']);
	});

	it('uses current parsed text-layer page metadata without pretending vectors exist', () => {
		const paper = { ...current(), metadata: { complete: true, pages: [
			{ page_index: 0, extraction: 'text_layer' }, { page_index: 1, extraction: 'vision' }
		] } };
		expect(states(paper)).toEqual(['ready', 'pending', 'pending']);
	});

	it('shows work in progress for this paper while leaving other papers and completed tasks alone', () => {
		const paper = { ...current(), metadata: {} };
		expect(states(paper, [job('guide', 'running'), job('embed', 'queued'), job('index', 'running', 'other-paper')]))
			.toEqual(['running', 'queued', 'pending']);
	});

	it('rejects stale stage data and prefers current semantic readiness over an old pipeline claim', () => {
		const paper = current();
		paper.metadata.guide.pipeline.graph.source_version = 'synthetic-sha:old';
		expect(states(paper)).toEqual(['ready', 'ready', 'pending']);
		const actualSemantic = { ...current(), semantic_index: { status: 'partial', source_version: source, indexed_blocks: 7, total_blocks: 12 } };
		expect(states(actualSemantic)).toEqual(['ready', 'partial', 'ready']);
		expect(libraryConversationReadiness({ ...current(), semantic_index: { status: 'unavailable', source_version: source } })[1].state)
			.toBe('unavailable');
	});
});
