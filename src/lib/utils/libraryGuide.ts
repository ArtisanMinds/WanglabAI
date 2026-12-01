import type { LibraryJob, LibraryPaper } from '$lib/apis/library';
import { libraryTaskError } from './library';

const paperOutputPolicy = 'segmented-30000-v1';
const retryablePageErrors = ['guide_page_timeout', 'guide_page_disconnected', 'guide_page_unavailable', 'recognition_failed', 'invalid_model_result'];
const missingTranslation = 'guide_translation_missing';

export function libraryGuideStageLabel(stage: unknown): string {
	switch (stage) {
		case 'references': return 'Collecting reference abstracts';
		case 'saving_pages': return 'Saving...';
		case 'paper': return 'Writing the record, summary and guide';
		case 'graph': return 'Building the knowledge graph for research';
		default: return 'Recognizing text';
	}
}

export function libraryGuideGraphBatches(result: { stage?: unknown; graph_batches_done?: unknown; graph_batches_total?: unknown } | null | undefined) {
	if (result?.stage !== 'graph') return null;
	const { graph_batches_done: done, graph_batches_total: total } = result;
	return typeof done === 'number' && typeof total === 'number' && Number.isSafeInteger(done)
		&& Number.isSafeInteger(total) && total > 0 && done >= 0 && done <= total ? { done, total } : null;
}

export function activeLibraryGuideEmbedding(jobs: LibraryJob[], sourceVersion?: string): LibraryJob | null {
	const guide = jobs.find(job => job.kind === 'guide');
	if (guide?.status !== 'completed' || guide.result?.source_version !== sourceVersion) return null;
	return jobs.find(job => job.id === guide.result?.embedding_job_id && job.kind === 'embed'
		&& (job.status === 'queued' || job.status === 'running')) ?? null;
}

export function libraryReaderSourceKey(paper: Pick<LibraryPaper, 'id' | 'source_version' | 'parse_version'> | null,
	jobs: LibraryJob[]): string {
	// A guide can publish translations for the same parse version before its synthesis finishes.
	const saved = jobs.filter(job => (job.kind === 'guide' && job.result?.source_version)
		|| (['guide', 'parse', 'recognize'].includes(job.kind) && job.status === 'completed'));
	return JSON.stringify([paper?.id, paper?.source_version ?? paper?.parse_version,
		saved.map(job => [job.id, job.result?.source_version])]);
}

export function libraryGuideRetry(job: Pick<LibraryJob, 'status' | 'error' | 'result' | 'retry_graph'> | null, pageCount?: number | null) {
	if (job?.status !== 'failed') return null;
	if (job.retry_graph) return { label: 'Retry graph', message: 'The knowledge graph could not finish. Saved translations are available.' };
	if (job.error === 'interrupted' || job.error === 'library_provider_insufficient_quota') return { label: 'Retry', message: libraryTaskError(job.error) };
	const { stage, done, total, paper_output_policy, failed, failed_pages, errors, timeout_retry_stages,
		automatic_retry_attempt, automatic_retry_limit } = job.result ?? {};
	const attempted = Array.isArray(timeout_retry_stages) ? timeout_retry_stages : [];
	if (job.error === 'guide_summary_timeout') {
		return attempted.includes('paper') ? null : { label: 'Retry summary', message: libraryTaskError(job.error) };
	}
	const exhausted = typeof automatic_retry_attempt === 'number' && typeof automatic_retry_limit === 'number'
		&& automatic_retry_attempt >= automatic_retry_limit;
	const pageErrors = errors && typeof errors === 'object' ? Object.values(errors) : [];
	const pageError = retryablePageErrors.find(code => pageErrors.includes(code))
		?? (!exhausted && pageErrors.includes(missingTranslation) ? missingTranslation : undefined);
	if (job.error === 'guide_page_timeout' || (pageError && (job.error === 'recognition_incomplete' ||
		((job.error === 'invalid_model_result' || job.error === missingTranslation) && stage === 'pages')))) {
		return { label: 'Retry unfinished pages', message: libraryTaskError(pageError === 'recognition_failed' ? job.error : pageError || job.error) };
	}
	const splitRetry = (job.error === 'model_output_truncated' || job.error === 'invalid_model_result')
		&& paper_output_policy !== paperOutputPolicy;
	if (!splitRetry && job.error !== 'library_task_failed' && job.error !== 'task_failed') return null;
	const pages = pageCount ?? total;
	if (stage !== 'paper' || (Array.isArray(failed) && failed.length) || (Array.isArray(failed_pages) && failed_pages.length) || typeof pages !== 'number'
		|| !Number.isSafeInteger(pages) || pages < 1 || !Array.isArray(done)) return null;
	const saved = new Set(done.filter((index) => Number.isSafeInteger(index) && index >= 0 && index < pages));
	return saved.size === pages
		? { label: 'Retry summary', message: 'The summary could not finish. Completed pages are saved.' }
		: null;
}

type GuideTextPart = { text: string; pages?: number[] };

const numberedList = /(^|\s)([①-⑳❶-❿⓵-⓾])\s*/gu;
const circledNumbers = '①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳';
const filledNumbers = '❶❷❸❹❺❻❼❽❾❿';
const doubleNumbers = '⓵⓶⓷⓸⓹⓺⓻⓼⓽⓾';
const pageCitation = /[(（](?:(?:第\s*(\d+)(?:\s*[-–—至]\s*(\d+))?\s*页)|(?:pp?\.\s*(\d+)(?:\s*[-–—]\s*(\d+))?))[)）]/giu;

/** Format stored guide text and link explicit one-based PDF page citations. */
export function libraryGuideText(text: string, pageCount?: number | null): GuideTextPart[] {
	const formatted = text.replace(numberedList, (_, space: string, digit: string) =>
		`${space}(${Math.max(circledNumbers.indexOf(digit), filledNumbers.indexOf(digit), doubleNumbers.indexOf(digit)) + 1}) `);
	const parts: GuideTextPart[] = [];
	let cursor = 0;
	for (const match of formatted.matchAll(pageCitation)) {
		const start = Number(match[1] ?? match[3]);
		const end = Number(match[2] ?? match[4] ?? start);
		if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) || start < 1 || end < start || (pageCount && end > pageCount)) continue;
		if (match.index > cursor) parts.push({ text: formatted.slice(cursor, match.index) });
		parts.push({ text: match[0], pages: start === end ? [start] : [start, end] });
		cursor = match.index + match[0].length;
	}
	if (cursor < formatted.length) parts.push({ text: formatted.slice(cursor) });
	return parts;
}
