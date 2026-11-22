import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import * as Y from 'yjs';
import { WritingCollaboration } from './WritingCollaboration';

class TestSocket {
	static OPEN = 1;
	static connections: TestSocket[] = [];
	readyState = TestSocket.OPEN;
	onmessage?: (event: { data: string | ArrayBuffer }) => void;
	onclose?: (event: { code: number }) => void;
	send = vi.fn();
	constructor() { TestSocket.connections.push(this); }
	close(code = 1000) { this.onclose?.({ code }); }
	ready(epoch: string, doc: Y.Doc) {
		const content = doc.getText('source').toString();
		this.onmessage?.({ data: JSON.stringify({ type: 'ready', epoch, path: 'main.tex', revision: 1, content }) });
		this.onmessage?.({ data: Y.encodeStateAsUpdate(doc).buffer as ArrayBuffer });
	}
}

function document(content: string) {
	const doc = new Y.Doc();
	doc.getText('source').insert(0, content);
	return doc;
}

function createSession() {
	const editor = {
		getSelection: () => undefined,
		update: vi.fn(), saved: vi.fn(), status: vi.fn(), proofreading: vi.fn(), backup: vi.fn(), error: vi.fn()
	};
	return { session: new WritingCollaboration('token', 'project', 'main.tex', editor), editor };
}

beforeEach(() => {
	vi.useFakeTimers();
	vi.stubGlobal('window', globalThis);
	vi.stubGlobal('location', { href: 'http://localhost/library/tex' });
	vi.stubGlobal('WebSocket', TestSocket);
	TestSocket.connections = [];
});

afterEach(() => {
	vi.useRealTimers();
	vi.unstubAllGlobals();
});

test('reconnects with the same epoch and sends only missing user updates before saving', () => {
	const { session, editor } = createSession();
	const remote = document('ab');
	TestSocket.connections[0].ready('active', remote);
	TestSocket.connections[0].close(1006);
	expect(session.canEdit).toBe(true);
	session.setValue('local ab');
	remote.getText('source').insert(2, ' remote');
	vi.advanceTimersByTime(500);
	const socket = TestSocket.connections[1];
	socket.ready('active', remote);
	const update = socket.send.mock.calls[0][0];
	Y.applyUpdate(remote, update);
	expect(remote.getText('source').toString()).toBe('local ab remote');
	expect(editor.update).toHaveBeenLastCalledWith('local ab remote', undefined, expect.any(Array));
	expect(editor.backup).not.toHaveBeenCalled();
	session.destroy();
	remote.destroy();
});

test('replays local edits over disjoint changes when a 4409 rebuilds the document', () => {
	const { session, editor } = createSession();
	const first = document('first\nsecond\nthird');
	TestSocket.connections[0].ready('old', first);
	session.setValue('first\nSECOND\nthird');
	TestSocket.connections[0].close(4409);
	vi.advanceTimersByTime(500);
	const next = document('first\nsecond\nTHIRD');
	const socket = TestSocket.connections[1];
	socket.ready('new', next);
	Y.applyUpdate(next, socket.send.mock.calls[0][0]);
	expect(next.getText('source').toString()).toBe('first\nSECOND\nTHIRD');
	expect(editor.backup).not.toHaveBeenCalled();
	session.destroy();
	first.destroy();
	next.destroy();
});

test('preserves a conflicting local draft and keeps the current shared text', () => {
	const { session, editor } = createSession();
	const first = document('start\nshared paragraph\nend');
	TestSocket.connections[0].ready('old', first);
	session.setValue('start\nlocal paragraph\nend');
	TestSocket.connections[0].close(4409);
	vi.advanceTimersByTime(500);
	const next = document('start\nremote paragraph\nend');
	const socket = TestSocket.connections[1];
	socket.ready('new', next);
	expect(editor.backup).toHaveBeenCalledOnce();
	expect(editor.backup).toHaveBeenCalledWith('start\nlocal paragraph\nend');
	expect(editor.update).toHaveBeenLastCalledWith('start\nremote paragraph\nend', undefined, undefined);
	expect(socket.send).not.toHaveBeenCalled();
	session.destroy();
	first.destroy();
	next.destroy();
});

test('revocation stops retries and preserves pending user text', () => {
	const { session, editor } = createSession();
	const remote = document('shared');
	TestSocket.connections[0].ready('active', remote);
	session.setValue('unconfirmed shared');
	TestSocket.connections[0].close(4403);
	vi.advanceTimersByTime(10000);
	expect(session.canEdit).toBe(false);
	expect(TestSocket.connections).toHaveLength(1);
	expect(editor.backup).toHaveBeenCalledWith('unconfirmed shared');
	expect(editor.status).toHaveBeenLastCalledWith('unavailable');
	session.destroy();
	remote.destroy();
});
