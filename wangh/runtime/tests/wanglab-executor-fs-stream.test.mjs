import assert from 'node:assert/strict';
import { test } from 'node:test';
import { Context } from '@deepseek-ai/cordis';
import WanglabExecutorFileSystem from '../wanglab-executor-fs.mjs';

const TARGET = { targetKey: '/workspace/file.txt', displayPath: '/workspace/file.txt' };

async function fixture(t, respond) {
	const previous = process.env.AGENT_RUNTIME_SECRET;
	process.env.AGENT_RUNTIME_SECRET = 'stream-fixture-secret';
	const calls = [];
	t.mock.method(globalThis, 'fetch', async (input, init) => {
		const url = new URL(input);
		const body = JSON.parse(init.body);
		calls.push({ path: url.pathname, body, signal: init.signal });
		if (url.pathname === '/internal/v1/executor/route') {
			return Response.json({ url: 'http://executor.test', token: 'fixture', cwd: '/workspace', expires_at: 9_999_999_999 });
		}
		return respond(body, init);
	});
	const ctx = new Context();
	ctx.provide('agents', { currentInitiator: () => ({ session: { requestContext: () => ({ provider: 'wanglab-run-fixture' }) } }) });
	ctx.provide('sandboxPolicy', { defaultMode: 'workspace-write', resolve: () => ({ mode: 'workspace-write' }) });
	await ctx.plugin(WanglabExecutorFileSystem, { gatewayURL: 'http://gateway.test' });
	t.after(async () => {
		await ctx.fiber.dispose();
		if (previous === undefined) delete process.env.AGENT_RUNTIME_SECRET;
		else process.env.AGENT_RUNTIME_SECRET = previous;
	});
	return { fs: ctx.fs, calls };
}

function raw(chunks, cancel = () => {}) {
	return new Response(new ReadableStream({
		start(controller) {
			for (const chunk of chunks) controller.enqueue(chunk);
			controller.close();
		}, cancel,
	}), { headers: { 'content-type': 'application/octet-stream' } });
}

test('text streaming preserves BOM and UTF-8 characters split between byte chunks', async t => {
	const text = '\ufeffFirst\r\n中文😀\nLast';
	const bytes = new TextEncoder().encode(text);
	const h = await fixture(t, body => {
		assert.deepEqual(body, { action: 'readText', target: TARGET.targetKey, stream: true });
		return raw([...bytes].map(byte => Uint8Array.of(byte)));
	});
	assert.equal((await Array.fromAsync(await h.fs.streamText(TARGET))).join(''), text);
	assert.equal(h.calls.filter(call => call.path === '/executor/v1/fs').length, 1);
});

test('retained Executor JSON and the normal whole-file reader keep their existing content', async t => {
	const h = await fixture(t, () => Response.json({ content: '\ufefflegacy\r\ntext' }));
	assert.deepEqual(await Array.fromAsync(await h.fs.streamText(TARGET)), ['\ufefflegacy\r\ntext']);
	assert.equal(await h.fs.readText(TARGET), '\ufefflegacy\r\ntext');
	assert.deepEqual(h.calls.filter(call => call.path === '/executor/v1/fs').map(call => call.body.stream), [true, undefined]);
});

for (const bytes of [Uint8Array.of(0), Uint8Array.of(0xff), Uint8Array.of(0xe4, 0xb8)]) {
	test(`text stream rejects binary or invalid UTF-8 bytes ${bytes.toString()}`, async t => {
		let cancelled = false;
		const h = await fixture(t, () => new Response(new ReadableStream({
			start(controller) { controller.enqueue(bytes); if (bytes.length > 1) controller.close(); },
			cancel() { cancelled = true; },
		}), { headers: { 'content-type': 'application/octet-stream' } }));
		await assert.rejects(Array.fromAsync(await h.fs.streamText(TARGET)), { code: 'FS_NOT_TEXT' });
		if (bytes.length === 1) assert.equal(cancelled, true);
	});
}

test('early iterator exit cancels unread bytes without requesting another range', async t => {
	let cancelled = false;
	const h = await fixture(t, () => new Response(new ReadableStream({
		start(controller) { controller.enqueue(new TextEncoder().encode('first\n')); },
		cancel() { cancelled = true; },
	}), { headers: { 'content-type': 'application/octet-stream' } }));
	for await (const chunk of await h.fs.streamText(TARGET)) {
		assert.equal(chunk, 'first\n');
		break;
	}
	assert.equal(cancelled, true);
	assert.equal(h.calls.filter(call => call.path === '/executor/v1/fs').length, 1);
});

test('abort while waiting for stream bytes settles and releases the response reader', async t => {
	const abort = new AbortController();
	const waiting = Promise.withResolvers();
	const h = await fixture(t, (_body, init) => new Response(new ReadableStream({
		start(controller) {
			init.signal.addEventListener('abort', () => controller.error(init.signal.reason), { once: true });
		},
		pull() { waiting.resolve(); },
	}), { headers: { 'content-type': 'application/octet-stream' } }));
	const chunks = await h.fs.streamText(TARGET, abort.signal);
	const read = Array.fromAsync(chunks);
	await waiting.promise;
	abort.abort();
	await assert.rejects(read, { code: 'FS_ABORTED' });
	assert.equal(h.calls.at(-1).signal, abort.signal);
});

test('HTTP errors and unexpected response types keep their failure meaning', async t => {
	let mode = 'denied';
	let cancelled = false;
	const h = await fixture(t, () => mode === 'denied'
		? Response.json({ detail: { code: 'FS_SANDBOX_DENIED', message: 'outside workspace' } }, { status: 403 })
		: new Response(new ReadableStream({ cancel() { cancelled = true; } }), { headers: { 'content-type': 'text/html' } }));
	await assert.rejects(h.fs.streamText(TARGET), { code: 'FS_SANDBOX_DENIED' });
	mode = 'unexpected';
	await assert.rejects(h.fs.streamText(TARGET), { code: 'FS_IO_ERROR' });
	assert.equal(cancelled, true);
});

test('expired capability refreshes once before opening the raw stream', async t => {
	let attempts = 0;
	const h = await fixture(t, () => ++attempts === 1
		? Response.json({ detail: 'expired' }, { status: 401 })
		: raw([new TextEncoder().encode('current')]));
	assert.equal((await Array.fromAsync(await h.fs.streamText(TARGET))).join(''), 'current');
	assert.equal(h.calls.filter(call => call.path === '/internal/v1/executor/route').length, 2);
	assert.equal(attempts, 2);
});

test('plain HTTP error details remain visible when resolving an executor path', async t => {
	const h = await fixture(t, () => Response.json({ detail: 'Executor workspace escapes its private root' }, { status: 403 }));
	await assert.rejects(h.fs.resolve('/workspace'), {
		code: 'FS_IO_ERROR', message: 'Executor workspace escapes its private root',
	});
});
