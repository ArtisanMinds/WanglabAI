import type { LibraryAuthor, LibraryBib, LibraryJob, LibraryPaper } from '$lib/apis/library';

export function libraryTaskError(code: string | null | undefined): string {
	const messages: Record<string, string> = {
		interrupted: 'The task was interrupted. Saved results are available.',
		insufficient_credit: 'Insufficient balance. Contact the administrator or use a reset card in Settings → Subscription.',
		group_funding_required: 'This group request cannot start. Contact the group PI.',
		library_provider_insufficient_quota: 'The model provider has insufficient quota. Contact the site administrator, then retry. Saved results are available.',
		no_source_blocks: 'Recognize the text in this PDF first',
		select_saved_translations: 'Translate a page before exporting',
		document_revision_changed: 'The document changed. Start the task again.',
		document_parser_changed: 'The document changed. Start the task again.',
		research_sources_changed: 'The document changed. Start the task again.',
		no_research_evidence: 'No usable evidence was found. Recognize scanned pages or select other papers.',
		research_citations_invalid: 'The report could not be matched to its sources. Try again.',
		vision_model_required: 'Choose a model that can read images, then try again.',
		text_model_required: 'Choose an available text model, then try again.',
		recognition_incomplete: 'Some pages could not be recognized. Retry them or choose another model.',
		recognition_page_unreadable: 'This page could not be read. Try another model or a clearer PDF.',
		recognition_request_failed: 'The model did not respond. Try again or choose another model.',
		model_request_failed: 'The model did not respond. Try again or choose another model.',
		model_output_truncated: 'The model response was incomplete. Try another model.',
		model_content_filtered: 'The model provider declined this content. Completed pages are saved.',
		invalid_translation_table: 'The translated table could not preserve its structure. Try another model.',
		translation_table_changed: 'The translated table could not preserve its structure. Try another model.',
		translation_table_values_changed: 'The translated table changed a value. Saved translations are available.',
		translation_incomplete: 'Some passages could not be translated. Retry to complete them; saved translations will be reused.',
		translation_formula_changed: 'The translation changed a formula. Try another model.',
		translation_citations_changed: 'The translation changed a citation. Try another model.',
		invalid_translation: 'The model returned an unusable translation. Try again or choose another model.',
		invalid_model_result: 'The model response could not be read. Try again or choose another model.',
		translation_settings_mismatch: 'Translate a page using the current settings before exporting.',
		group_payer_unavailable: 'No PI is available to fund this group request. Contact the site administrator.',
		guide_summary_timeout: 'The paper summary timed out. Completed pages are saved.',
		guide_page_timeout: 'Page reading timed out. Completed pages are saved.',
		guide_page_disconnected: 'The model connection was interrupted. Completed pages are saved.',
		guide_translation_missing: 'The model omitted a translation on a page. Completed pages are saved.',
		guide_page_unavailable: 'The model was temporarily unavailable. Completed pages are saved.',
		embedding_model_mismatch: 'The search service is running a different embedding model. Contact the site administrator.',
		semantic_unavailable: 'The search service did not respond. Saved search data is kept. Try again later.',
		password_required: 'This PDF is password-protected. Upload a copy without a password.',
		invalid_pdf: 'This file could not be read as a PDF. Check the file or upload another copy.'
	};
	return messages[code ?? ''] ?? 'The task could not finish. Saved results are available.';
}

/** The note under a task: its failure, or why search preparation for an older recognized text stopped. */
export function libraryJobNote(job: Pick<LibraryJob, 'kind' | 'status' | 'error'> & Partial<Pick<LibraryJob, 'result'>>): string | null {
	if (job.kind === 'embed' && job.error === 'document_parser_changed') return 'Replaced by search preparation for the newer recognized text.';
	const pageErrors = Object.values(job.result?.errors ?? {});
	if (job.status === 'failed' && job.error === 'recognition_incomplete' && pageErrors.length
		&& pageErrors.every((error) => error === 'model_content_filtered')) return libraryTaskError('model_content_filtered');
	return job.status === 'failed' && job.error ? libraryTaskError(job.error) : null;
}


/** Page and batch counts come from the task list. A new status or stage, or a newly saved source,
 * is when a paper record changes and needs reading again. */
export const libraryJobMilestones = (jobs: Pick<LibraryJob, 'id' | 'status' | 'result'>[]): string =>
	JSON.stringify(jobs.map((job) => [job.id, job.status, job.result?.stage ?? null, job.result?.source_version ?? null]));

export const paperBib = (paper: Pick<LibraryPaper, 'metadata'>): LibraryBib => (paper.metadata?.bib ?? {}) as LibraryBib;

/** Legacy categories and reader tags use one vocabulary without dropping either list. */
export const libraryPaperTags = (paper: Pick<LibraryPaper, 'metadata' | 'tags'>): string[] =>
	[...new Set([...(paper.tags ?? []), ...(paperBib(paper).categories ?? [])].map((tag) => tag.trim()).filter(Boolean))];

export function authorName(author: LibraryAuthor): string {
	if (author.name) return author.name;
	const cjk = /[㐀-鿿]/.test(`${author.family ?? ''}${author.given ?? ''}`);
	return cjk ? `${author.family ?? ''}${author.given ?? ''}` : [author.given, author.family].filter(Boolean).join(' ');
}

/** First-listed is a display default; an explicit co-first role replaces it. */
export function libraryAuthorRoleKeys(author: LibraryAuthor, index: number): string[] {
	return [
		...(author.co_first ? ['Co-first author badge'] : index === 0 ? ['First author badge'] : []),
		...(author.corresponding ? ['Corresponding author badge'] : [])
	];
}

export const libraryAuthorMarks = (author: LibraryAuthor, index: number): string[] => [
	...(index === 0 || author.co_first ? ['+'] : []), ...(author.corresponding ? ['*'] : [])
];

/** Old impact columns also contained quartiles. Keep them visible when splitting that column. */
export function libraryColumnPreferences(saved: { version?: number; visible?: string[]; order?: string[] } | null, keys: string[], defaults: string[]) {
	const visible = Array.isArray(saved?.visible) ? saved.visible.filter((key) => keys.includes(key)) : [...defaults];
	if (saved?.version !== 2 && visible.includes('impact') && !visible.includes('quartile')) visible.push('quartile');
	const order = [...new Set([...(saved?.order ?? []), ...keys])].filter((key) => keys.includes(key));
	return order.map((id) => ({ id, visible: visible.includes(id) }));
}

/** Persisted column widths are fixed tracks, bounded like a fresh pointer resize. */
export function libraryColumnWidths(value: unknown, keys: string[]): Record<string, number> {
	if (!value || typeof value !== 'object' || Array.isArray(value)) return {};
	return Object.fromEntries(Object.entries(value).filter(([key, width]) => keys.includes(key) && typeof width === 'number' && Number.isFinite(width))
		.map(([key, width]) => [key, Math.round(Math.min(480, Math.max(48, width as number)))]));
}

/** Web metadata is rendered as text unless it has an explicit http(s) address. */
export function libraryMetadataUrl(value?: string | null): string | null {
	if (!value || /[\u0000-\u0020<>\\]/.test(value.trim())) return null;
	try {
		const url = new URL(value.trim());
		return ['https:', 'http:'].includes(url.protocol) && url.hostname && !url.username && !url.password ? url.href : null;
	} catch { return null; }
}

export function libraryAuthorEmail(value?: string): string | null {
	return value && /^[^\s<>"'@,;:?]+@[^\s<>"'@,;:?]+\.[^\s<>"'@,;:?]+$/.test(value.trim()) ? value.trim() : null;
}

export function libraryAuthorOrcid(value?: string): string | null {
	const id = value?.trim().replace(/^https?:\/\/(?:www\.)?orcid\.org\//i, '').toUpperCase();
	return id && /^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$/.test(id) ? id : null;
}

export function authorAffiliations(author: LibraryAuthor, affiliations: LibraryBib['affiliations'] = []): string[] {
	const directory = new Map(affiliations.filter((item) => item.id).map((item) => [item.id, item.name]));
	const references = author.affiliation_ids ?? [];
	return [...new Set([...(author.affiliation ?? []).map((name) => directory.get(name) ?? (references.includes(name) ? '' : name)),
		...references.flatMap((id) => directory.has(id) ? [directory.get(id)!] : [])]
		.map((name) => name.trim()).filter(Boolean))];
}

export function cleanLibraryDoi(value?: string | null): string | undefined {
	if (!value) return undefined;
	let decoded = value.replace(/[\u2010\u2011]/g, '-').replace(/\u00ad/g, '');
	try { decoded = decodeURIComponent(decoded); } catch { /* retain the visible identifier */ }
	let doi = decoded.match(/\b10\.\d{4,9}\/[^\s&"'<>\\${}]*[^\s&"'<>\\${}.,;:]/i)?.[0];
	if (!doi) return undefined;
	const brackets: Record<string, string> = { ')': '(', ']': '[', '}': '{' };
	while (doi && (/[.,;:]$/.test(doi) || (brackets[doi.slice(-1)] && doi.split(doi.slice(-1)).length > doi.split(brackets[doi.slice(-1)]).length))) doi = doi.slice(0, -1);
	return doi.toLowerCase();
}

/** Explicit language lists take priority; legacy records are read without relabelling known third-language terms. */
export function libraryKeywords(bib: LibraryBib): { zh: string[]; en: string[] } {
	const language = (term: string) => /[\u3040-\u30ff\uac00-\ud7af]/.test(term) ? '' : /[㐀-鿿]/.test(term) ? 'zh' : /[A-Za-z]/.test(term) ? 'en' : '';
	const legacy = [...(!bib.language || /^(en|zh)/i.test(bib.language) ? bib.keywords ?? [] : []), ...(bib.keywords_translation ?? [])];
	const values = (key: 'zh' | 'en') => [...new Set((bib[`keywords_${key}`] ?? legacy.filter((term) => language(term) === key)).map((term) => term.trim()).filter(Boolean))];
	return { zh: values('zh'), en: values('en') };
}

/** Compact byline for group paper lists. */
export function authorSummary(bib: LibraryBib): string {
	const authors = bib.authors ?? [];
	if (!authors.length) return '';
	const first = authors[0].family || authorName(authors[0]);
	return authors.length > 1 ? `${first} et al.` : first;
}

export function publicationDate(bib: LibraryBib): string {
	if (!bib.year) return '';
	return bib.month ? `${bib.year}-${String(bib.month).padStart(2, '0')}` : String(bib.year);
}

/** Translation is shown as done or not: AI guide ran, or nearly every passage has a saved translation. */
export const isTranslated = (paper: LibraryPaper): boolean =>
	Boolean(paper.metadata?.guide) || Boolean(paper.translation?.total && paper.translation.completed / paper.translation.total >= 0.9);

/** Sortable columns: the natural direction is used first; a second click reverses it. */
export const paperSorts: Record<string, 'asc' | 'desc'> = {
	title: 'asc', year: 'desc', journal: 'asc', impact: 'desc', added: 'desc', updated: 'desc'
};
export function nextSort(current: string, column: string): string {
	const [name, direction] = current.split(':');
	const natural = paperSorts[column];
	if (name !== column) return column;
	const active = direction ?? natural;
	return active === natural ? `${column}:${natural === 'asc' ? 'desc' : 'asc'}` : column;
}
export const sortDirection = (current: string, column: string): 'asc' | 'desc' | null => {
	const [name, direction] = current.split(':');
	return name === column ? (direction as 'asc' | 'desc' | undefined) ?? paperSorts[column] : null;
};
