import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { PersonalWritingAutosave } from './PersonalWritingAutosave';
import { WRITING_IDLE_SAVE_MS, WRITING_MAX_SAVE_MS } from './WritingCollaboration';
import type { Source } from '$lib/apis/library/writing';

const main = { path: 'main.tex', revision: 1, content: 'saved text' };
const bib = { path: 'refs.bib', revision: 1, content: 'saved bibliography' };

describe('personal writing autosave', () => {
	beforeEach(() => { vi.useFakeTimers(); });
	afterEach(() => { vi.useRealTimers(); });

	it('saves each edited file after a pause in typing', async () => {
		const persist = vi.fn(async (file: Source) => ({ ...file, revision: file.revision + 1 }));
		const autosave = new PersonalWritingAutosave(persist, vi.fn(), vi.fn());
		autosave.edit(main, 'first draft');
		await vi.advanceTimersByTimeAsync(WRITING_IDLE_SAVE_MS - 1000);
		autosave.edit(bib, 'new bibliography');
		autosave.edit(main, 'latest draft');
		await vi.advanceTimersByTimeAsync(WRITING_IDLE_SAVE_MS - 1000);
		expect(persist).not.toHaveBeenCalled();
		await vi.advanceTimersByTimeAsync(1000);
		expect(persist.mock.calls).toEqual([[{ ...bib, content: 'new bibliography' }], [{ ...main, content: 'latest draft' }]]);
		expect(autosave.dirty).toBe(false);
	});

	it('saves continuous typing at least once a minute', async () => {
		const persist = vi.fn(async (file: Source) => ({ ...file, revision: file.revision + 1 }));
		const autosave = new PersonalWritingAutosave(persist, vi.fn(), vi.fn());
		for (let elapsed = 0; elapsed < WRITING_MAX_SAVE_MS; elapsed += 2000) {
			autosave.edit(main, `draft ${elapsed}`);
			await vi.advanceTimersByTimeAsync(2000);
		}
		expect(persist).toHaveBeenCalledTimes(1);
		expect(persist.mock.calls[0][0].content).toBe(`draft ${WRITING_MAX_SAVE_MS - 2000}`);
	});

	it('cancels saves when undone and bases the next save on the in-flight revision', async () => {
		let resolve!: (file: Source) => void;
		const persist = vi.fn(async (file: Source) => ({ ...file, revision: file.revision + 1 }));
		const autosave = new PersonalWritingAutosave(persist, vi.fn(), vi.fn());
		autosave.edit(main, 'undone');
		autosave.edit(main, main.content);
		await vi.advanceTimersByTimeAsync(WRITING_MAX_SAVE_MS);
		expect(persist).not.toHaveBeenCalled();
		persist.mockImplementationOnce(() => new Promise<Source>(done => { resolve = done; }));
		autosave.edit(main, 'sent text');
		const sending = autosave.save(main.path);
		autosave.edit(main, main.content);
		const savingLatest = autosave.save(main.path);
		expect(persist).toHaveBeenCalledTimes(1);
		resolve({ ...main, content: 'sent text', revision: 2 });
		await Promise.all([sending, savingLatest]);
		expect(persist).toHaveBeenLastCalledWith({ ...main, revision: 2 });
		await vi.advanceTimersByTimeAsync(WRITING_MAX_SAVE_MS);
		expect(persist).toHaveBeenCalledTimes(2);
	});

	it('keeps a conflicted draft visible without repeating the failing request', async () => {
		const conflict = Object.assign(new Error('Source file changed'), { status: 409 });
		const onError = vi.fn();
		const persist = vi.fn().mockRejectedValue(conflict);
		const autosave = new PersonalWritingAutosave(persist, onError, vi.fn());
		autosave.edit(main, 'conflicting draft');
		await vi.advanceTimersByTimeAsync(WRITING_MAX_SAVE_MS * 2);
		expect(persist).toHaveBeenCalledTimes(1);
		expect(onError).toHaveBeenCalledWith(conflict, main.path);
		expect(autosave.content(main)).toBe('conflicting draft');
		expect(autosave.dirty).toBe(true);
	});
});
