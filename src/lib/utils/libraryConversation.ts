import type { LibraryJob, LibraryPaper } from '$lib/apis/library';

export type LibraryConversationMaterial = { label: string; page?: number; kind?: string };
export type LibraryPassage = {
	paperId: string; filename: string; page: number; endPage: number; label: string;
	text: string; translated: boolean;
	regionId?: string; documentId?: string;
};
export type LibraryReadinessState = 'ready' | 'partial' | 'pending' | 'queued' | 'running' | 'failed' | 'unavailable';
type ReadinessPaper = Pick<LibraryPaper, 'id' | 'status' | 'parse_version' | 'page_count' | 'metadata'> & {
	source_version?: string; semantic_index?: unknown;
};
export type LibraryConversationReadiness = {
	kind: 'recognition' | 'embedding' | 'graph' | 'materials' | 'references' | 'translations' | 'metadata'; label: string; state: LibraryReadinessState;
	statusLabel: string; completed?: number; total?: number;
};

const record = (value: unknown): Record<string, unknown> =>
	typeof value === 'object' && value !== null && !Array.isArray(value) ? value as Record<string, unknown> : {};
const count = (value: unknown): number | undefined =>
	typeof value === 'number' && Number.isInteger(value) && value >= 0 ? value : undefined;
const text = (value: unknown): string => typeof value === 'string' ? value : '';
const states = new Set<LibraryReadinessState>(['ready', 'partial', 'pending', 'queued', 'running', 'failed', 'unavailable']);
const stateOf = (value: unknown): LibraryReadinessState =>
	typeof value === 'string' && states.has(value as LibraryReadinessState) ? value as LibraryReadinessState : 'pending';

/** Current-source readiness only; a completed task by itself does not prove usable data. */
export function libraryConversationReadiness(paper: ReadinessPaper | null, jobs: LibraryJob[] = []): LibraryConversationReadiness[] {
	const metadata = record(paper?.metadata);
	const guide = record(metadata.guide);
	const parseVersion = paper?.parse_version;
	const guideSource = text(guide.source_version);
	const declaredSource = text(paper?.source_version) || text(metadata.source_version);
	const source = declaredSource || (parseVersion && guide.parse_version === parseVersion && text(guide.source_revision)
		&& guideSource === `${guide.source_revision}:${parseVersion}` ? guideSource : '');
	const guideCurrent = Boolean(parseVersion && source && guideSource === source && guide.parse_version === parseVersion);
	const pipeline = guideCurrent ? record(guide.pipeline) : {};
	const stage = (kind: string) => {
		const value = record(pipeline[kind]);
		return source && value.source_version === source ? value : {};
	};
	const active = (kinds: string[]) => jobs.find(job => job.paper_id === paper?.id && kinds.includes(job.kind)
		&& (job.status === 'queued' || job.status === 'running'));
	const busyState = (state: LibraryReadinessState, kinds: string[]): LibraryReadinessState => {
		if (state === 'ready' || state === 'unavailable') return state;
		const job = active(kinds);
		return job?.status === 'running' ? 'running' : job?.status === 'queued' ? 'queued' : state;
	};
	const statusLabel = (state: LibraryReadinessState, kind: string) => ({
		ready: 'Available', partial: 'Partially ready', pending: kind === 'embedding' ? 'Awaiting indexing' : 'Not ready',
		queued: 'Queued', running: 'Processing', failed: 'Failed', unavailable: 'Unavailable'
	})[state];
	const item = (kind: LibraryConversationReadiness['kind'], label: string, state: LibraryReadinessState,
		completed?: number, total?: number): LibraryConversationReadiness =>
		({ kind, label, state, statusLabel: statusLabel(state, kind), ...(completed === undefined ? {} : { completed }), ...(total === undefined ? {} : { total }) });

	const recognition = stage('recognition');
	const totalPages = count(paper?.page_count) ?? count(recognition.total_pages);
	const validPage = (page: unknown): page is number => typeof page === 'number' && count(page) !== undefined
		&& totalPages !== undefined && page < totalPages;
	const donePages = new Set((Array.isArray(recognition.done_pages) ? recognition.done_pages : [])
		.filter(validPage));
	let recognized = donePages.size;
	let recognitionState = stateOf(recognition.status);
	if (!recognition.status && parseVersion) {
		// Document page metadata is emitted with the current parsed document, including text-layer pages.
		const pages = Array.isArray(metadata.pages) ? metadata.pages.map(record) : [];
		recognized = new Set(pages.filter(page => ['text_layer', 'vision', 'recognized'].includes(text(page.extraction)))
			.map(page => page.page_index).filter(validPage)).size;
		recognitionState = paper?.status === 'ready' && metadata.complete === true && totalPages && recognized === totalPages ? 'ready'
			: recognized > 0 || paper?.status === 'partial' ? 'partial' : paper?.status === 'failed' ? 'failed' : 'pending';
	}
	if (recognitionState === 'ready' && (!totalPages || recognized < totalPages)) recognitionState = recognized ? 'partial' : 'pending';
	const fullyRecognized = recognitionState === 'ready';
	recognitionState = busyState(recognitionState, ['parse', 'recognize', 'guide']);

	const embedding = stage('embedding');
	const semantic = record(paper?.semantic_index ?? metadata.semantic_index);
	const embeddingData = source && semantic.source_version === source ? semantic : embedding;
	const indexed = count(embeddingData.indexed_blocks);
	const totalBlocks = count(embeddingData.total_blocks);
	let embeddingState = stateOf(embeddingData.status);
	if (embeddingState === 'ready' && (!fullyRecognized || !totalBlocks || indexed === undefined || indexed < totalBlocks)) {
		embeddingState = indexed ? 'partial' : 'pending';
	}
	embeddingState = busyState(embeddingState, ['embed']);

	const graph = stage('graph');
	let graphState = stateOf(graph.status);
	if (graphState === 'ready' && (!fullyRecognized || count(graph.entities) === undefined)) graphState = 'partial';
	graphState = busyState(graphState, ['index']);
	const result = [
		item('recognition', 'Text recognition', recognitionState, totalPages ? recognized : undefined, totalPages || undefined),
		item('embedding', 'Semantic index', embeddingState, indexed, totalBlocks),
		item('graph', 'Knowledge graph', graphState)
	];
	const materials = stage('materials');
	const totalMaterials = count(materials.items);
	const unlocated = count(materials.unlocated);
	if (materials.status) result.push(item('materials', 'Materials', stateOf(materials.status),
		totalMaterials !== undefined && unlocated !== undefined ? Math.max(0, totalMaterials - unlocated) : undefined,
		unlocated === undefined || !totalMaterials ? undefined : totalMaterials));
	const references = stage('references');
	if (references.status) result.push(item('references', 'References', stateOf(references.status)));
	const translations = stage('translations');
	if (translations.status) result.push(item('translations', 'Translation', stateOf(translations.status),
		count(translations.translated_blocks), count(translations.total_blocks) || undefined));
	const metadataStage = stage('metadata');
	if (metadataStage.status && count(metadataStage.sections) !== undefined)
		result.push(item('metadata', 'AI guide', stateOf(metadataStage.status)));
	return result;
}
