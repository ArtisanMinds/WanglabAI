import type { LibraryJob } from '$lib/apis/library';
import { libraryTaskError } from './library';

const paperOutputPolicy = 'segmented-30000-v1';

export function libraryGuideRetry(job: Pick<LibraryJob, 'status' | 'error' | 'result'> | null, pageCount?: number | null) {
	if (job?.status !== 'failed') return null;
	const { stage, done, total, paper_output_policy, failed, failed_pages, errors, timeout_retry_stages } = job.result ?? {};
	const attempted = Array.isArray(timeout_retry_stages) ? timeout_retry_stages : [];
	if (job.error === 'guide_summary_timeout') {
		return attempted.includes('paper') ? null : { label: 'Retry summary', message: libraryTaskError(job.error) };
	}
	const timedOutPage = job.error === 'recognition_incomplete' && errors && typeof errors === 'object'
		&& Object.values(errors).includes('guide_page_timeout');
	if (job.error === 'guide_page_timeout' || timedOutPage) {
		return attempted.includes('pages') ? null : { label: 'Retry unfinished pages', message: libraryTaskError('guide_page_timeout') };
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
