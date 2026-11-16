import { WEBUI_API_BASE_URL } from '$lib/constants';
import type { PdfViewState } from '$lib/utils/pdfReader';
import { v4 as uuidv4 } from 'uuid';

export type LibraryPaper = {
	id: string; document_id: string; title: string; filename: string; size: number;
	page_count: number | null; status: string; parse_version: string | null;
	tags: string[]; favorite: boolean; folder_id?: string | null;
	read_progress: Partial<PdfViewState> & { page?: number; page_count?: number; progress?: number };
	metadata: Record<string, unknown>; created_at: number; updated_at: number;
};
export type LibraryFolder = {
	id: string; parent_id: string | null; name: string; is_default: boolean;
	workspace_root: string; paper_count: number;
};
export type LibrarySettings = {
	translation_model_id: string | null; index_model_id: string | null;
	recognition_model_id?: string | null; auto_recognize?: boolean;
	target_language: string; glossary: Record<string, string>; enabled?: boolean; folder_id?: string | null;
};
export type LibraryJob = {
	id: string; paper_id: string; kind: string; status: string; model_id: string | null;
	result: Record<string, unknown> | null; error: string | null; created_at: number;
};
export type LibraryNote = {
	id: string; paper_id: string; title: string; content: string; revision: number;
};
export type LibraryAnnotation = {
	id: string; page_index: number; content: string; color: string; revision: number; kind?: 'highlight' | 'note';
	anchor: { quote: string; rects?: Array<{ page: number; x: number; y: number; width: number; height: number }> };
};
export type LibraryBlock = {
	id: string; paper_id: string; source_id: string; page_index: number; page: number; text: string;
	bbox?: [number, number, number, number];
};
export type LibraryArtifact = {
	id: string; kind: string; model_id: string | null; created_at: number;
	data: { block_id?: string; page_index?: number; source?: string; translation?: string; target_language?: string; revision?: number; manually_edited?: boolean; updated_at?: number; [key: string]: unknown };
};
export type LibrarySearchHit = {
	paper_id: string; title: string; source_id: string; page: number; text: string; score?: number;
};
export type LibraryCitation = LibrarySearchHit & { label: string; viewer_url: string };
export type LibraryResearchResult = {
	title?: string; summary?: string; stage?: string; completed?: number; total?: number;
	sections?: Array<{ title: string; content: string; source_ids: string[] }>;
	comparisons?: Array<{ dimension: string; paper_id: string; content: string; source_ids: string[]; status?: 'supported' | 'not_reported' }>;
	citations?: LibraryCitation[]; gaps?: string[];
	coverage?: Array<{ paper_id: string; title: string; selected_blocks: number; total_blocks: number }>;
	bibliography?: Array<{ paper_id: string; title?: string; authors: string[]; year?: number; source_ids: string[]; certainty: 'extracted' | 'unknown' }>;
	timeline?: Array<{ year: number; paper_id: string; title: string; source_ids: string[] }>;
	next_questions?: string[];
	graph?: {
		entities: Array<{ id: string; label: string; type: string; paper_id: string; source_ids: string[] }>;
		relations: Array<{ id: string; source: string; target: string; predicate: string; evidence: Array<{ source_id: string; paper_id: string; page: number; quote: string; viewer_url: string }> }>;
	};
};
export type LibraryResearch = Omit<LibraryJob, 'result'> & {
	paper_ids: string[]; question: string; result: LibraryResearchResult | null;
};
type Items<T> = { items: T[]; total?: number; offset?: number; limit?: number };

const endpoint = `${WEBUI_API_BASE_URL}/library`;
const id = encodeURIComponent;
async function request<T>(token: string, path: string, init: RequestInit = {}): Promise<T> {
	const response = await fetch(`${endpoint}${path}`, {
		...init,
		headers: {
			Accept: 'application/json', Authorization: `Bearer ${token}`,
			...(init.body && !(init.body instanceof FormData) ? { 'Content-Type': 'application/json' } : {}),
			...init.headers
		}
	});
	if (!response.ok) {
		const body = await response.json().catch(() => ({}));
		throw new Error(typeof body.detail === 'string' ? body.detail : `Request failed (${response.status})`);
	}
	return response.status === 204 ? undefined as T : response.json();
}
export function listPapers(token: string, query = '', page = 1, signal?: AbortSignal, folderId?: string | null) {
	return request<Items<LibraryPaper> & { total: number; page: number; page_size: number }>(token,
		`/papers?${new URLSearchParams({ query, page: String(page), page_size: '30', ...(folderId ? { folder_id: folderId } : {}) })}`, { signal });
}
export function uploadPaper(token: string, file: File, folderId?: string | null) {
	const body = new FormData(); body.append('file', file);
	return request<LibraryPaper>(token, `/papers${folderId ? `?folder_id=${id(folderId)}` : ''}`, { method: 'POST', body });
}
export const listLibraryFolders = (token: string, signal?: AbortSignal) =>
	request<{ root_id: string; items: LibraryFolder[] }>(token, '/folders', { signal });
export const createLibraryFolder = (token: string, name: string, parentId: string) =>
	request<LibraryFolder>(token, '/folders', { method: 'POST', body: JSON.stringify({ name, parent_id: parentId }) });
export const updateLibraryFolder = (token: string, folderId: string, patch: { name?: string; parent_id?: string | null }) =>
	request<LibraryFolder>(token, `/folders/${id(folderId)}`, { method: 'PATCH', body: JSON.stringify(patch) });
export const deleteLibraryFolder = (token: string, folderId: string) =>
	request<void>(token, `/folders/${id(folderId)}`, { method: 'DELETE' });
export const getPaper = (token: string, paperId: string, signal?: AbortSignal) =>
	request<LibraryPaper>(token, `/papers/${id(paperId)}`, { signal });
export const updatePaper = (token: string, paperId: string, patch: Partial<LibraryPaper>, options: Pick<RequestInit, 'keepalive'> = {}) =>
	request<LibraryPaper>(token, `/papers/${id(paperId)}`, { ...options, method: 'PATCH', body: JSON.stringify(patch) });
export const paperContentUrl = (paperId: string) => `${endpoint}/papers/${id(paperId)}/content`;
export const listBlocks = (token: string, paperId: string, pageIndex: number, signal?: AbortSignal) =>
	request<Items<LibraryBlock>>(token, `/papers/${id(paperId)}/blocks?page_index=${pageIndex}&limit=500`, { signal });
export const getLibrarySettings = (token: string) => request<LibrarySettings>(token, '/settings');
export const saveLibrarySettings = (token: string, settings: Partial<LibrarySettings>) =>
	request<LibrarySettings>(token, '/settings', { method: 'PUT', body: JSON.stringify(settings) });
export const listNotes = (token: string, paperId: string) => request<Items<LibraryNote>>(token, `/papers/${id(paperId)}/notes`);
export const saveNote = (token: string, paperId: string, note: Partial<LibraryNote>) => note.id
	? request<LibraryNote>(token, `/notes/${id(note.id)}`, { method: 'PATCH', body: JSON.stringify({ title: note.title, content: note.content, revision: note.revision }) })
	: request<LibraryNote>(token, `/papers/${id(paperId)}/notes`, { method: 'POST', body: JSON.stringify({ title: note.title, content: note.content }) });
export const listAnnotations = (token: string, paperId: string) => request<Items<LibraryAnnotation>>(token, `/papers/${id(paperId)}/annotations`);
export const addAnnotation = (token: string, paperId: string, annotation: Partial<LibraryAnnotation>) =>
	request<LibraryAnnotation>(token, `/papers/${id(paperId)}/annotations`, { method: 'POST', body: JSON.stringify(annotation) });
export const listArtifacts = (token: string, paperId: string, kind = 'translation', pageIndex?: number, signal?: AbortSignal, offset = 0) =>
		request<Items<LibraryArtifact>>(token, `/papers/${id(paperId)}/artifacts?${new URLSearchParams({ kind, limit: '500', offset: String(offset), ...(['translation', 'pdf_export'].includes(kind) ? { current_translation: 'true' } : {}), ...(pageIndex !== undefined ? { page_index: String(pageIndex) } : {}) })}`, { signal });
export async function listSavedTranslations(token: string, paperId: string, signal?: AbortSignal) {
	const items: LibraryArtifact[] = [];
	for (let offset = 0; ; offset += 500) {
		const page = await listArtifacts(token, paperId, 'translation', undefined, signal, offset);
		items.push(...page.items);
		if (page.items.length < 500 || items.length >= (page.total ?? Infinity)) return items;
	}
}
export const artifactPdfUrl = (paperId: string, artifactId: string, mode: 'mono' | 'dual') =>
	`${endpoint}/papers/${id(paperId)}/artifacts/${id(artifactId)}/pdf?mode=${mode}`;
export const updateTranslationArtifact = (token: string, paperId: string, artifact: LibraryArtifact, translation: string) =>
	request<LibraryArtifact>(token, `/papers/${id(paperId)}/artifacts/${id(artifact.id)}`, {
		method: 'PATCH', body: JSON.stringify({ translation, revision: artifact.data.revision ?? 1 })
	});
export const openPaperConversation = (token: string, paperId: string) =>
	request<{ chat_id: string; model_id: string; folder_id?: string | null }>(token, `/papers/${id(paperId)}/conversation`, { method: 'POST', body: '{}' });
export const deletePaper = (token: string, paperId: string) =>
	request<void>(token, `/papers/${id(paperId)}`, { method: 'DELETE' });
export const deleteAnnotation = (token: string, annotationId: string) =>
	request<void>(token, `/annotations/${id(annotationId)}`, { method: 'DELETE' });
export const updateAnnotation = (token: string, annotation: LibraryAnnotation, patch: { content?: string; color?: string }) =>
	request<LibraryAnnotation>(token, `/annotations/${id(annotation.id)}`, { method: 'PATCH', body: JSON.stringify({ ...patch, revision: annotation.revision }) });
export const deleteNote = (token: string, noteId: string) =>
	request<void>(token, `/notes/${id(noteId)}`, { method: 'DELETE' });
export const importLibraryFile = (token: string, fileId: string) =>
	request<LibraryPaper>(token, '/papers/import-file', { method: 'POST', body: JSON.stringify({ file_id: fileId }) });
export const importLibraryWorkspaceFile = (token: string, chatId: string, path: string) =>
	request<LibraryPaper>(token, '/papers/import-workspace', { method: 'POST', body: JSON.stringify({ chat_id: chatId, path }) });
export const listJobs = (token: string, paperId: string) => request<Items<LibraryJob>>(token, `/papers/${id(paperId)}/jobs`);
export const createLibraryJob = (token: string, paperId: string, kind: string, modelId: string | null, options = {}) =>
	request<LibraryJob>(token, `/papers/${id(paperId)}/jobs`, {
		method: 'POST', body: JSON.stringify({ kind, model_id: modelId, options, idempotency_key: uuidv4() })
	});
export const cancelLibraryJob = (token: string, jobId: string) =>
	request<LibraryJob>(token, `/jobs/${id(jobId)}/cancel`, { method: 'POST' });
export const searchLibrary = (token: string, query: string, paperIds: string[] = [], signal?: AbortSignal) =>
	request<{ items: LibrarySearchHit[]; status?: string }>(token, '/search', {
		method: 'POST', body: JSON.stringify({ query, paper_ids: paperIds, limit: 12 }), signal
	});
export const listLibraryResearch = (token: string, paperId?: string, signal?: AbortSignal) =>
	request<Items<LibraryResearch>>(token, `/research?${new URLSearchParams({ limit: '20', ...(paperId ? { paper_id: paperId } : {}) })}`, { signal });
export const getLibraryResearch = (token: string, researchId: string, signal?: AbortSignal) =>
	request<LibraryResearch>(token, `/research/${id(researchId)}`, { signal });
export const createLibraryResearch = (token: string, input: { paper_ids: string[]; question: string; kind: 'report' | 'compare'; model_id?: string | null }) =>
	request<LibraryResearch>(token, '/research', { method: 'POST', body: JSON.stringify({ ...input, idempotency_key: uuidv4() }) });
