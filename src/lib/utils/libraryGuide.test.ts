import { describe, expect, it } from 'vitest';
import { libraryGuideRetry, libraryGuideText } from './libraryGuide';

describe('Library reading guide display', () => {
	it('formats saved circled list numbers and keeps parenthesized equations as text', () => {
		expect(libraryGuideText('① Method uses equation (2).\n② Check the result.\n(3) Review.'))
			.toEqual([{ text: '(1) Method uses equation (2).\n(2) Check the result.\n(3) Review.' }]);
	});
	it('recognizes the source PDF page and the endpoints of a cited range', () => {
		expect(libraryGuideText('原文（第 3 页）及 (pp. 4–6)', 8)).toEqual([
			{ text: '原文' }, { text: '（第 3 页）', pages: [3] }, { text: '及 ' }, { text: '(pp. 4–6)', pages: [4, 6] }
		]);
	});
	it('leaves invalid and out-of-bounds page references as text', () => {
		expect(libraryGuideText('Text (p. 0), (p. 12), (pp. 4-2).', 8))
			.toEqual([{ text: 'Text (p. 0), (p. 12), (pp. 4-2).' }]);
	});
});

describe('Library reading guide retry', () => {
	it('offers recovery for an interrupted guide before or after a page is saved', () => {
		for (const result of [null, { stage: 'paper', done: [0], total: 1 }]) {
			expect(libraryGuideRetry({ status: 'failed', error: 'interrupted', result })).toEqual({
				label: 'Retry', message: 'The task was interrupted. Saved results are available.'
			});
		}
	});
	it('offers only the action that matches the timed-out stage', () => {
		const failed = { status: 'failed', result: null };
		expect(libraryGuideRetry({ ...failed, error: 'guide_summary_timeout' })).toEqual({
			label: 'Retry summary',
			message: 'The paper summary timed out. Completed pages are saved.'
		});
		expect(libraryGuideRetry({ ...failed, error: 'guide_page_timeout' })).toEqual({
			label: 'Retry unfinished pages',
			message: 'Page reading timed out. Completed pages are saved.'
		});
	});

	it('recovers a legacy paper failure when the saved pages cover the whole PDF', () => {
		for (const error of ['library_task_failed', 'task_failed']) {
			expect(libraryGuideRetry({ status: 'failed', error, result: { stage: 'paper', done: [1, 0], total: 2 } })).toEqual({
				label: 'Retry summary',
				message: 'The summary could not finish. Completed pages are saved.'
			});
		}
	});

	it.each(['guide_page_timeout', 'guide_page_disconnected', 'guide_page_unavailable', 'recognition_failed', 'invalid_model_result'])(
		'offers manual recovery for saved page failures after %s', (code) => {
		const result = { errors: { 1: code } };
		const job = { status: 'failed', error: 'recognition_incomplete', result };
		expect(libraryGuideRetry(job)?.label).toBe('Retry unfinished pages');
		expect(libraryGuideRetry({ ...job, result: { ...result, timeout_retry_stages: ['pages'] } })?.label).toBe('Retry unfinished pages');
		expect(libraryGuideRetry({ ...job, error: 'guide_summary_timeout', result: { timeout_retry_stages: ['paper'] } })).toBeNull();
	});

	it('retries the page stage when its only page could not be recognized', () => {
		const job = { status: 'failed', error: 'invalid_model_result', result: { stage: 'pages', errors: { 0: 'invalid_model_result' } } };
		expect(libraryGuideRetry(job)?.label).toBe('Retry unfinished pages');
	});

	it('resumes a guide with missing translations within the retry limit', () => {
		const result = { errors: { 12: 'guide_translation_missing' } };
		const job = { status: 'failed', error: 'recognition_incomplete', result };
		expect(libraryGuideRetry(job)).toEqual({
			label: 'Retry unfinished pages', message: 'The model omitted a translation on a page. Completed pages are saved.'
		});
		expect(libraryGuideRetry({ ...job, error: 'guide_translation_missing', result: { ...result, stage: 'pages' } })?.label)
			.toBe('Retry unfinished pages');
		expect(libraryGuideRetry({ ...job, result: { ...result, automatic_retry_attempt: 5, automatic_retry_limit: 5 } }))
			.toBeNull();
	});

	it.each(['model_output_truncated', 'invalid_model_result'])('offers a segmented retry after %s', (error) => {
		const job = { status: 'failed', error, result: { stage: 'paper', done: [0, 1], total: 2 } };
		expect(libraryGuideRetry(job)?.label).toBe('Retry summary');
		expect(libraryGuideRetry({ ...job, result: { ...job.result, paper_output_policy: 'compact-30000-v1' } })?.label).toBe('Retry summary');
		expect(libraryGuideRetry({ ...job, result: { ...job.result, paper_output_policy: 'segmented-30000-v1' } })).toBeNull();
		expect(libraryGuideRetry({ ...job, result: { ...job.result, stage: 'pages' } })).toBeNull();
		expect(libraryGuideRetry({ ...job, result: { ...job.result, done: [0] } })).toBeNull();
		expect(libraryGuideRetry({ ...job, result: { ...job.result, failed: [0] } })).toBeNull();
	});

	it('requires all actual PDF pages for a legacy failure and skips running or unrelated jobs', () => {
		const failed = { status: 'failed', error: 'library_task_failed', result: { stage: 'paper', done: [0, 0], total: 2 } };
		expect(libraryGuideRetry(failed)).toBeNull();
		expect(libraryGuideRetry({ ...failed, result: { stage: 'paper', done: [0, 2], total: 2 } })).toBeNull();
		expect(libraryGuideRetry({ ...failed, result: { stage: 'paper', done: [0, 1], total: 2 } }, 3)).toBeNull();
		expect(libraryGuideRetry({ ...failed, error: 'guide_summary_timeout', status: 'queued' })).toBeNull();
		expect(libraryGuideRetry({ ...failed, error: 'insufficient_credit' })).toBeNull();
	});
});
