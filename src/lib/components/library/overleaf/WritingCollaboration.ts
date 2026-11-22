import * as Y from 'yjs';
import type { ChangeSpec } from '@codemirror/state';
import { WEBUI_API_BASE_URL } from '$lib/constants';
import type { Lint, SavedFile } from '$lib/apis/library/writing';

type Saved = SavedFile & { content: string };
type Ready = Omit<Saved, 'path'> & { type: 'ready'; epoch: string };
export type ProofreadingSnapshot = { path: string; revision: number; items: Lint[] | null };
type Message = Ready | (Saved & { type: 'saved'; requestId?: string }) | (ProofreadingSnapshot & { type: 'proofreading' }) |
	{ type: 'error'; requestId?: string; status: number; detail: unknown };
type Status = 'connecting' | 'connected' | 'reconnecting' | 'unavailable';
type Selection = { start: number; end: number; direction: 'forward' | 'backward' | 'none' };
export type WritingEdit = { before: string; after: string };

type Editor = {
	getSelection: () => Selection | undefined;
	update: (content: string, selection?: Selection, changes?: ChangeSpec[]) => void;
	saved: (source: Saved) => void;
	saving?: (pending: boolean) => void;
	status: (value: Status) => void;
	proofreading: (snapshot: ProofreadingSnapshot) => void;
	backup: (content: string) => void;
	error: (reason: unknown) => void;
};

const server = Symbol();
// Save after a pause in typing, and at least once a minute while typing continues.
export const WRITING_IDLE_SAVE_MS = 10_000;
export const WRITING_MAX_SAVE_MS = 60_000;
export const writingSaveDelay = (deadline: number) => Math.max(0, Math.min(WRITING_IDLE_SAVE_MS, deadline - Date.now()));
const isLowSurrogate = (value: string, index: number) => /[\uDC00-\uDFFF]/.test(value[index] ?? '');

function textChange(before: string, after: string) {
	let start = 0;
	while (start < before.length && start < after.length && before[start] === after[start]) start++;
	if (isLowSurrogate(before, start) || isLowSurrogate(after, start)) start--;
	let suffix = 0;
	while (suffix < before.length - start && suffix < after.length - start && before.at(-1 - suffix) === after.at(-1 - suffix)) suffix++;
	if (isLowSurrogate(before, before.length - suffix) || isLowSurrogate(after, after.length - suffix)) suffix--;
	return { start, end: before.length - suffix, insert: after.slice(start, after.length - suffix) };
}

export function rebaseWritingEdit({ before, after }: WritingEdit, current: string) {
	if (current === before) return after;
	if (current === after || before === after) return current;
	const local = textChange(before, after);
	const remote = textChange(before, current);
	if (local.start === remote.start && local.end === remote.end && local.insert === remote.insert) return current;
	if (local.start === remote.start && (local.start === local.end || remote.start === remote.end)) return undefined;
	if (local.end <= remote.start) return current.slice(0, local.start) + local.insert + current.slice(local.end);
	if (remote.end <= local.start) {
		const shift = remote.insert.length - (remote.end - remote.start);
		return current.slice(0, local.start + shift) + local.insert + current.slice(local.end + shift);
	}
}

export class WritingCollaboration {
	private doc = new Y.Doc();
	private socket: WebSocket | undefined;
	private reconnectTimer: number | undefined;
	private saveTimer: number | undefined;
	private saveDeadline: number | undefined;
	private epoch: string | undefined;
	private ready: Ready | undefined;
	private initialized = false;
	private connected = false;
	private closed = false;
	private unauthorized = false;
	private composing = false;
	private pendingFrames: Uint8Array[] = [];
	private edits: (WritingEdit & { id: number })[];
	private editId = 0;
	private unsaved = false;
	private savedText = '';
	private revision = 0;
	private reconnectDelay = 500;
	private requestId = 0;
	private saving: { id: string; editId: number; result: Promise<void>; resolve: () => void; reject: (reason: unknown) => void } | undefined;

	constructor(private token: string, private projectId: string, private path: string, private editor: Editor,
		recovered: WritingEdit[] = []) {
		this.edits = recovered.map(edit => ({ ...edit, id: ++this.editId }));
		this.doc.on('update', this.sendUpdate);
		this.connect();
	}

	get hasLocalChanges() { return this.unsaved || this.composing; }
	get pendingEdits(): WritingEdit[] { return this.edits; }
	get canEdit() { return this.initialized && !this.unauthorized; }
	private get text() { return this.doc.getText('source'); }

	private connect() {
		const endpoint = new URL(`${WEBUI_API_BASE_URL}/library/tex/projects/${encodeURIComponent(this.projectId)}/collaboration`, location.href);
		endpoint.protocol = endpoint.protocol === 'https:' ? 'wss:' : 'ws:';
		endpoint.searchParams.set('path', this.path);
		const socket = this.socket = new WebSocket(endpoint);
		socket.binaryType = 'arraybuffer';
		socket.onopen = () => socket.send(JSON.stringify({ token: this.token }));
		socket.onmessage = ({ data }) => {
			if (this.socket !== socket) return;
			if (typeof data === 'string') this.receiveMessage(JSON.parse(data));
			else if (this.composing) this.pendingFrames.push(new Uint8Array(data));
			else this.receiveUpdate(new Uint8Array(data));
		};
		socket.onclose = ({ code }) => {
			if (this.socket !== socket || this.closed) return;
			this.socket = undefined;
			this.connected = false;
			this.ready = undefined;
			this.pendingFrames = [];
			if (this.saving) this.finishSave(new Error('Collaboration disconnected. Your draft is still open.'));
			if ([4401, 4403, 4404].includes(code)) {
				this.unauthorized = true;
				if (this.edits.length) this.editor.backup(this.text.toString());
				this.editor.status('unavailable');
				return;
			}
			this.editor.status('reconnecting');
			this.reconnectTimer = window.setTimeout(() => this.connect(), this.reconnectDelay);
			this.reconnectDelay = Math.min(this.reconnectDelay * 2, 5000);
		};
	}

	private receiveMessage(message: Message) {
		if (message.type === 'ready') {
			this.ready = message;
		} else if (message.type === 'proofreading') {
			this.editor.proofreading(message);
		} else if (message.type === 'saved') {
			const acknowledged = this.saving && message.requestId === this.saving.id ? this.saving : undefined;
			if (acknowledged) this.edits = this.edits.filter(edit => edit.id > acknowledged.editId);
			this.applySaved(message);
			if (acknowledged) this.finishSave();
		} else if (message.requestId && this.saving?.id === message.requestId) {
			const detail = message.detail;
			this.finishSave(Object.assign(new Error(typeof detail === 'string' ? detail : `Request failed (${message.status})`),
				{ status: message.status, detail }));
		} else if (!message.requestId) {
			this.editor.error(new Error(typeof message.detail === 'string' ? message.detail : `Request failed (${message.status})`));
		}
	}

	private applySaved(source: Saved) {
		this.revision = source.revision;
		this.savedText = source.content;
		if (!this.composing && this.text.toString() === source.content) {
			this.edits = [];
		}
		this.unsaved = this.edits.length > 0;
		if (!this.unsaved) this.cancelScheduledSave();
		this.editor.saved(source);
	}

	private receiveUpdate(update: Uint8Array) {
		if (this.ready) {
			const initial = this.ready;
			this.ready = undefined;
			const sameEpoch = this.epoch === initial.epoch;
			if (!sameEpoch) {
				this.doc.destroy();
				this.doc = new Y.Doc();
				this.doc.on('update', this.sendUpdate);
			}
			this.epoch = initial.epoch;
			this.merge(update, sameEpoch);
			if (!sameEpoch && this.edits.length) this.rebaseEdits();
			this.initialized = true;
			this.connected = true;
			this.reconnectDelay = 500;
			this.applySaved({ ...initial, path: this.path });
			if (this.unsaved) {
				const remote = new Y.Doc();
				Y.applyUpdate(remote, update);
				this.socket?.send(Y.encodeStateAsUpdate(this.doc, Y.encodeStateVector(remote)));
				remote.destroy();
				this.scheduleSave();
			}
			this.editor.status('connected');
		} else if (this.connected) {
			this.merge(update, true);
		}
	}

	private rebaseEdits() {
		const pending = this.edits;
		this.edits = [];
		let conflict = false;
		for (const edit of pending) {
			const before = this.text.toString();
			const after = rebaseWritingEdit(edit, before);
			if (after === undefined) conflict = true;
			else if (after !== before) {
				this.edits.push({ before, after, id: ++this.editId });
				this.replaceText(before, after);
			}
		}
		if (conflict) this.editor.backup(pending[pending.length - 1].after);
		if (this.edits.length) this.editor.update(this.text.toString());
	}

	private merge(update: Uint8Array, preserveSelection: boolean) {
		const selection = preserveSelection ? this.editor.getSelection() : undefined;
		const length = this.text.length;
		const start = selection && Y.createRelativePositionFromTypeIndex(this.text, Math.min(selection.start, length), 0);
		const end = selection && Y.createRelativePositionFromTypeIndex(this.text, Math.min(selection.end, length), selection.start === selection.end ? 0 : -1);
		const changes: ChangeSpec[] = [];
		const previous = this.text.toString();
		const observe = ({ delta }: Y.YTextEvent) => {
			let offset = 0;
			for (const change of delta) {
				if (change.retain) offset += change.retain;
				if (change.delete) {
					changes.push({ from: offset, to: offset + change.delete });
					offset += change.delete;
				}
				if (typeof change.insert === 'string') changes.push({ from: offset, insert: change.insert });
			}
		};
		this.text.observe(observe);
		Y.applyUpdate(this.doc, update, server);
		this.text.unobserve(observe);
		const next = selection && start && end ? {
			start: Y.createAbsolutePositionFromRelativePosition(start, this.doc)?.index ?? selection.start,
			end: Y.createAbsolutePositionFromRelativePosition(end, this.doc)?.index ?? selection.end,
			direction: selection.direction
		} : undefined;
		const content = this.text.toString();
		this.editor.update(content, next, preserveSelection && !previous.includes('\r') && !content.includes('\r') ? changes : undefined);
	}

	private sendUpdate = (update: Uint8Array, origin: unknown) => {
		if (origin === server || !this.connected || this.socket?.readyState !== WebSocket.OPEN) return;
		// The server saves received updates on disconnect. A tab can close before a timer runs.
		this.socket.send(update);
	};

	setValue(value: string) {
		if (!this.canEdit || this.composing) return;
		const previous = this.text.toString();
		if (previous === value) return;
		const last = this.edits.at(-1);
		if (last?.after === previous && last.id > (this.saving?.editId ?? 0)) last.after = value;
		else this.edits.push({ before: previous, after: value, id: ++this.editId });
		this.replaceText(previous, value);
		this.unsaved = value !== this.savedText;
		this.scheduleSave();
	}

	private replaceText(before: string, after: string) {
		const { start, end, insert } = textChange(before, after);
		this.doc.transact(() => {
			if (end > start) this.text.delete(start, end - start);
			if (insert) this.text.insert(start, insert);
		});
	}

	startComposition() { this.composing = true; }

	endComposition(value: string) {
		this.composing = false;
		this.setValue(value);
		for (const frame of this.pendingFrames) this.receiveUpdate(frame);
		this.pendingFrames = [];
		this.scheduleSave();
	}

	private scheduleSave() {
		if (!this.connected || !this.unsaved) { this.cancelScheduledSave(); return; }
		this.saveDeadline ??= Date.now() + WRITING_MAX_SAVE_MS;
		clearTimeout(this.saveTimer);
		this.saveTimer = window.setTimeout(() => {
			this.saveTimer = undefined;
			if (this.composing || !this.connected) return;
			void this.save().catch(reason => { if (this.connected) this.editor.error(reason); });
		}, writingSaveDelay(this.saveDeadline));
	}

	private cancelScheduledSave() {
		clearTimeout(this.saveTimer);
		this.saveTimer = undefined;
		this.saveDeadline = undefined;
	}

	async save(): Promise<void> {
		if (!this.connected || this.composing) throw new Error('Wait for the writing connection before saving.');
		if (this.saving) await this.saving.result;
		if (this.text.toString() === this.savedText) return;
		await this.command({ type: 'save', revision: this.revision });
	}

	async correct(start: number, end: number, replacement: string) {
		const content = this.text.toString();
		if (this.saving) await this.saving.result;
		await this.command({ type: 'correct', content, start: Array.from(content.slice(0, start)).length,
			end: Array.from(content.slice(0, end)).length, replacement });
	}

	private async command(command: object) {
		if (!this.socket || this.socket.readyState !== WebSocket.OPEN)
			throw new Error('Wait for the writing connection before saving.');
		if (!this.connected || this.composing) throw new Error('Wait for the writing connection before saving.');
		this.cancelScheduledSave();
		const id = `${this.doc.clientID}-${++this.requestId}`;
		let resolve!: () => void;
		let reject!: (reason: unknown) => void;
		const result = new Promise<void>((done, fail) => { resolve = done; reject = fail; });
		this.saving = { id, editId: this.editId, result, resolve, reject };
		this.editor.saving?.(true);
		this.socket.send(JSON.stringify({ ...command, requestId: id }));
		await result;
	}

	private finishSave(reason?: unknown) {
		const saving = this.saving;
		this.saving = undefined;
		if (saving) this.editor.saving?.(false);
		if (reason) saving?.reject(reason);
		else saving?.resolve();
		if (this.connected && this.unsaved) this.scheduleSave();
	}

	destroy() {
		this.closed = true;
		clearTimeout(this.reconnectTimer);
		this.cancelScheduledSave();
		this.socket?.close();
		this.socket = undefined;
		this.finishSave(new Error('Collaboration disconnected. Your draft is still open.'));
		this.doc.destroy();
	}
}
