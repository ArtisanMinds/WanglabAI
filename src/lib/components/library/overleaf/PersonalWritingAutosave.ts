import type { Source } from '$lib/apis/library/writing';
import { WRITING_MAX_SAVE_MS, writingSaveDelay } from './WritingCollaboration';

type Draft = {
	source: Source;
	content: string;
	deadline?: number;
	timer?: ReturnType<typeof setTimeout>;
	pending?: Promise<Source>;
	sent?: string;
	failed: boolean;
};

export class PersonalWritingAutosave {
	private drafts = new Map<string, Draft>();
	private disposed = false;

	constructor(
		private persist: (source: Source) => Promise<Source>,
		private onError: (reason: unknown, path: string) => void,
		private onChange: () => void
	) {}

	get dirty() { return [...this.drafts.values()].some(draft => draft.content !== draft.source.content || draft.pending); }

	isDirty(path: string) {
		const draft = this.drafts.get(path);
		return !!draft && (draft.content !== draft.source.content || !!draft.pending);
	}

	isSaving(path: string) { return !!this.drafts.get(path)?.pending; }

	content(source: Source) { return this.drafts.get(source.path)?.content ?? source.content ?? ''; }

	edit(source: Source, content: string) {
		const draft = this.drafts.get(source.path) ?? { source, content, failed: false };
		this.drafts.set(source.path, draft);
		draft.content = content;
		if (content === (draft.pending ? draft.sent : draft.source.content)) {
			this.stopTimer(draft);
			draft.deadline = undefined;
			if (!draft.pending) this.drafts.delete(source.path);
		} else {
			draft.deadline ??= Date.now() + WRITING_MAX_SAVE_MS;
			this.stopTimer(draft);
			this.schedule(draft);
		}
		this.onChange();
	}

	async save(path: string) {
		const draft = this.drafts.get(path);
		if (!draft) return;
		// The next write must use the revision returned by the request already in flight.
		if (draft.pending) await draft.pending;
		await this.write(draft);
	}

	async saveAll() {
		for (const path of [...this.drafts.keys()]) await this.save(path);
	}

	async waitForSave(path: string) { await this.drafts.get(path)?.pending; }

	forget(path: string) {
		const draft = this.drafts.get(path);
		if (draft) this.stopTimer(draft);
		this.drafts.delete(path);
		this.onChange();
	}

	dispose() {
		this.disposed = true;
		for (const draft of this.drafts.values()) this.stopTimer(draft);
	}

	private stopTimer(draft: Draft) {
		clearTimeout(draft.timer);
		draft.timer = undefined;
	}

	private schedule(draft: Draft) {
		if (this.disposed || draft.pending || draft.timer || draft.failed || draft.deadline === undefined) return;
		draft.timer = setTimeout(() => {
			draft.timer = undefined;
			void this.write(draft).catch(reason => {
				if (!this.disposed && this.drafts.get(draft.source.path) === draft)
					this.onError(reason, draft.source.path);
			});
		}, writingSaveDelay(draft.deadline));
	}

	private async write(draft: Draft) {
		if (this.disposed || this.drafts.get(draft.source.path) !== draft || draft.pending || draft.content === draft.source.content) return;
		this.stopTimer(draft);
		draft.deadline = undefined;
		draft.sent = draft.content;
		const request = this.persist({ ...draft.source, content: draft.sent });
		draft.pending = request;
		this.onChange();
		try {
			draft.source = await request;
			draft.failed = false;
		} catch (reason) {
			draft.failed = true;
			throw reason;
		} finally {
			draft.pending = undefined;
			draft.sent = undefined;
			if (this.drafts.get(draft.source.path) === draft) {
				if (draft.content === draft.source.content) this.drafts.delete(draft.source.path);
				else this.schedule(draft);
				if (!this.disposed) this.onChange();
			}
		}
	}
}
