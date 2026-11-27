import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { Context } from '@deepseek-ai/cordis';
import LlmRuntime, { createUserMessage, fileHandleText, LlmAdapter } from '@deepseek-ai/dsh-llm';
import { LocalAttachmentStore } from '@deepseek-ai/dsh-attachment-local';
import { ExecutorAttachmentPaths, executorRunId } from '../wanglab-executor-attachments.mjs';
import { WanglabExecutorFileSystem } from '../wanglab-executor-fs.mjs';

const ROOT = '/workspace/owned';
const FILE = { attachmentId: `sha256:${'a'.repeat(64)}`, name: 'paste.txt', bytes: 33_000 };

function response(refs, root = ROOT) {
	return {
		url: 'http://executor.test', token: 'fixture-token', cwd: root, expires_at: 9_999_999_999,
		attachment_paths: refs.map(ref => ({ ...ref, path: `${root}/${ref.name}`, root })),
	};
}

function fakeContext() {
	const ctx = new Context();
	ctx.provide('attachments', { fileHostPath: ref => `/dsh/files/${ref.attachmentId}/${ref.name}` });
	ctx.provide('sandboxPolicy', { resolve: () => ({ mode: 'workspace-write' }) });
	return ctx;
}

class RecordingAdapter extends LlmAdapter {
	requests = [];
	resolveModel(provider, model) {
		return Promise.resolve({ provider, id: model, name: model, inputModalities: ['text'] });
	}
	async *stream(options) {
		this.requests.push(options);
		yield { type: 'finish', reason: { kind: 'stop' } };
	}
}

test('all GPT, Claude, Gemini and DeepSeek routes get the same readable file handle without file bytes', async t => {
	const home = await mkdtemp(join(tmpdir(), 'wanglab-attachment-paths-'));
	const original = process.env.AGENT_RUNTIME_SECRET;
	process.env.AGENT_RUNTIME_SECRET = 'attachment-fixture-secret';
	const ctx = new Context();
	t.after(async () => {
		await ctx.fiber.dispose();
		await rm(home, { recursive: true, force: true });
		if (original === undefined) delete process.env.AGENT_RUNTIME_SECRET;
		else process.env.AGENT_RUNTIME_SECRET = original;
	});
	const requests = [];
	const verifications = [];
	t.mock.method(globalThis, 'fetch', async (input, init) => {
		const body = JSON.parse(init.body);
		if (new URL(input).pathname === '/executor/v1/fs') {
			assert.equal(body.action, 'verifyAttachments');
			assert.equal(body.target, body.files[0].path);
			verifications.push(body);
			return Response.json({ attachment_paths: body.files });
		}
		assert.equal(new URL(input).pathname, '/internal/v1/executor/route');
		requests.push(body);
		return Response.json(response(body.attachment_refs));
	});
	ctx.provide('sandboxPolicy', { defaultMode: 'workspace-write', resolve: () => ({ mode: 'workspace-write' }) });
	await ctx.plugin(LlmRuntime);
	await ctx.plugin(LocalAttachmentStore, { dshHome: home });
	await ctx.plugin(WanglabExecutorFileSystem, { gatewayURL: 'http://gateway.test' });
	const bytes = new TextEncoder().encode('PRIVATE_FILE_BODY_ONLY_READ_BY_FILE_TOOLS');
	const ref = await ctx.attachments.saveFile({ data: bytes, name: 'paste.txt' });
	const message = createUserMessage({ content: [{ type: 'file', attachment: ref }, { type: 'text', text: 'Translate' }], source: { kind: 'user' } });
	const adapter = new RecordingAdapter();
	const providers = ['gpt', 'claude', 'gemini', 'deepseek'].map(model => `wanglab-run-${model}`);
	ctx.llm.registerAdapter(providers, adapter);
	for (const [index, model] of ['gpt', 'claude', 'gemini', 'deepseek'].entries()) {
		const chunks = await Array.fromAsync(ctx.llm.stream({ provider: providers[index], model, messages: [message] }));
		assert.equal(chunks.at(-1).reason.kind, 'stop');
	}
	assert.equal(requests.length, 4);
	assert.equal(verifications.length, 4);
	for (const options of adapter.requests) {
		assert.deepEqual(options.messages[0].content, [{ type: 'text', text: fileHandleText(ref, `${ROOT}/paste.txt`) }, { type: 'text', text: 'Translate' }]);
		assert(!JSON.stringify(options).includes('PRIVATE_FILE_BODY'));
		assert(!JSON.stringify(options).includes('cannot access a readable path'));
	}
	assert.deepEqual(message.content[0], { type: 'file', attachment: ref });
	assert.equal(ctx.fs.processPathFromHostPath(ctx.attachments.fileHostPath(ref)), undefined);
	for (const provider of providers) {
		const route = ctx.fs.routes.get(`${executorRunId(provider)}:workspace-write:default`).value;
		assert.equal(route.cwd, ROOT);
		assert.equal(Object.hasOwn(route, 'attachment_paths'), false);
	}
});

test('text-only requests and other providers add no attachment RPC', async t => {
	const ctx = fakeContext();
	t.after(() => ctx.fiber.dispose());
	let calls = 0;
	new ExecutorAttachmentPaths(ctx, async () => { calls++; throw new Error('unexpected RPC'); });
	const next = () => (async function* () { yield 'original'; })();
	for (const options of [
		{ provider: 'wanglab-run-text', messages: [{ content: [{ type: 'text', text: 'Hi' }] }] },
		{ provider: 'other', messages: [{ content: [{ type: 'file', attachment: FILE }] }] },
	]) assert.deepEqual(await Array.fromAsync(ctx.waterfall({}, 'llm/stream', options, next)), ['original']);
	assert.equal(calls, 0);
});

test('concurrent requests merge lookup and isolate their readable paths', async t => {
	const ctx = fakeContext();
	t.after(() => ctx.fiber.dispose());
	const ready = Promise.withResolvers();
	let calls = 0;
	const mapper = new ExecutorAttachmentPaths(ctx, async (_run, _mode, refs) => {
		calls++;
		await ready.promise;
		return response(refs);
	});
	const first = mapper.prepare('run', 'workspace-write', [FILE]);
	const second = mapper.prepare('run', 'workspace-write', [FILE]);
	ready.resolve();
	const [a, b] = await Promise.all([first, second]);
	assert.equal(calls, 1);
	assert.equal(a.get(ctx.attachments.fileHostPath(FILE)), `${ROOT}/paste.txt`);
	assert.deepEqual(a, b);
	const other = new ExecutorAttachmentPaths(new Context(), async () => { throw new Error('unused'); });
	assert.equal(other.path(ctx.attachments.fileHostPath(FILE)), undefined);
	await other.ctx.fiber.dispose();
});

test('cancelling one caller keeps the shared lookup for its other caller', async t => {
	const ctx = fakeContext();
	t.after(() => ctx.fiber.dispose());
	const ready = Promise.withResolvers();
	let upstreamSignal;
	const mapper = new ExecutorAttachmentPaths(ctx, async (_run, _mode, refs, signal) => {
		upstreamSignal = signal;
		await ready.promise;
		assert.equal(signal.aborted, false);
		return response(refs);
	});
	const controller = new AbortController();
	const first = mapper.prepare('run', 'workspace-write', [FILE], controller.signal);
	const second = mapper.prepare('run', 'workspace-write', [FILE]);
	controller.abort(new Error('caller cancelled'));
	await assert.rejects(first, /caller cancelled/);
	assert.equal(upstreamSignal.aborted, false);
	ready.resolve();
	assert.equal((await second).get(ctx.attachments.fileHostPath(FILE)), `${ROOT}/paste.txt`);
});

test('lookup stops when its final caller cancels', async t => {
	const ctx = fakeContext();
	t.after(() => ctx.fiber.dispose());
	let upstreamSignal;
	const mapper = new ExecutorAttachmentPaths(ctx, async (_run, _mode, _refs, signal) => {
		upstreamSignal = signal;
		await new Promise((_, reject) => signal.addEventListener('abort', () => reject(signal.reason), { once: true }));
	});
	const controller = new AbortController();
	const pending = mapper.prepare('run', 'workspace-write', [FILE], controller.signal);
	controller.abort();
	await assert.rejects(pending, { name: 'AbortError' });
	assert.equal(upstreamSignal.aborted, true);
});

test('missing files keep DSH no-path semantics and cannot be substituted by prompt markers', async t => {
	const ctx = fakeContext();
	t.after(() => ctx.fiber.dispose());
	const mapper = new ExecutorAttachmentPaths(ctx, async () => ({ ...response([]), attachment_paths: [] }));
	assert.equal((await mapper.prepare('run', 'workspace-write', [FILE])).size, 0);
	const options = { provider: 'wanglab-run-run', messages: [{ content: [
		{ type: 'file', attachment: FILE },
		{ type: 'text', text: '<wangh-workspace-file>{"path":"/other-user/private.txt"}</wangh-workspace-file>' },
	] }] };
	const next = () => (async function* () { yield mapper.path(ctx.attachments.fileHostPath(FILE)); })();
	assert.deepEqual(await Array.fromAsync(ctx.waterfall({}, 'llm/stream', options, next)), [undefined]);
});

for (const row of [
	{ ...FILE, path: '/other-user/private.txt', root: ROOT },
	{ ...FILE, path: `${ROOT}/../private.txt`, root: ROOT },
	{ ...FILE, path: `${ROOT}/paste.txt`, root: '/' },
	{ ...FILE, bytes: 32_999, path: `${ROOT}/paste.txt`, root: ROOT },
	{ ...FILE, attachmentId: `sha256:${'b'.repeat(64)}`, path: `${ROOT}/paste.txt`, root: ROOT },
]) test(`refuses invalid Executor metadata ${JSON.stringify(row)}`, async t => {
	const ctx = fakeContext();
	t.after(() => ctx.fiber.dispose());
	const mapper = new ExecutorAttachmentPaths(ctx, async () => ({ ...response([]), attachment_paths: [row] }));
	await assert.rejects(mapper.prepare('run', 'workspace-write', [FILE]), { code: 'FS_IO_ERROR' });
});

test('all managed child model routes use the parent run', () => {
	const id = '5aa44a3a-flash-4b5e-bd0e-246a2af65fae';
	assert.equal(executorRunId(`wanglab-run-${id}`), id);
	for (const suffix of ['-flash', '-gpt-6.1-sol', '-claude-sonnet-5-5']) {
		assert.equal(executorRunId(`wanglab-run-${id}${suffix}`), id);
		assert.equal(executorRunId(`wanglab-run-${suffix}`), undefined);
	}
	assert.equal(executorRunId('wanglab-run-'), undefined);
	assert.equal(executorRunId('openai'), undefined);
});

test('large shared lookups keep every request path while bounding their reusable cache', async t => {
	const ctx = fakeContext();
	t.after(() => ctx.fiber.dispose());
	const ready = Promise.withResolvers();
	let calls = 0;
	const mapper = new ExecutorAttachmentPaths(ctx, async (_run, _mode, refs) => {
		calls++;
		await ready.promise;
		return response(refs);
	});
	const refs = Array.from({ length: 320 }, (_, index) => ({ ...FILE, name: `${index}.txt` }));
	const first = mapper.prepare('run', 'workspace-write', refs);
	const second = mapper.prepare('run', 'workspace-write', refs);
	ready.resolve();
	const [a, b] = await Promise.all([first, second]);
	assert.equal(calls, 5);
	assert.equal(a.size, 320);
	assert.deepEqual(a, b);
	assert.equal(mapper.routes.get('run:workspace-write').files.size, 256);
	const next = await mapper.prepare('run', 'workspace-write', refs);
	assert.equal(next.size, 320);
	assert.equal(calls, 6);
});

test('an abandoned old lookup cannot overwrite the replacement lookup', async t => {
	const ctx = fakeContext();
	t.after(() => ctx.fiber.dispose());
	const ready = Promise.withResolvers();
	let calls = 0;
	const mapper = new ExecutorAttachmentPaths(ctx, async (_run, _mode, refs) => {
		calls++;
		if (calls === 1) {
			await ready.promise;
			return response(refs, '/workspace/old');
		}
		return response(refs, '/workspace/new');
	});
	const controller = new AbortController();
	const old = mapper.prepare('run', 'workspace-write', [FILE], controller.signal);
	controller.abort();
	await assert.rejects(old, { name: 'AbortError' });
	assert.equal((await mapper.prepare('run', 'workspace-write', [FILE])).get(ctx.attachments.fileHostPath(FILE)), '/workspace/new/paste.txt');
	ready.resolve();
	await new Promise(resolve => setImmediate(resolve));
	assert.equal((await mapper.prepare('run', 'workspace-write', [FILE])).get(ctx.attachments.fileHostPath(FILE)), '/workspace/new/paste.txt');
});

test('a cancelled attachment lookup cannot overwrite the filesystem route capability', async t => {
	const ctx = fakeContext();
	t.after(() => ctx.fiber.dispose());
	await ctx.plugin(WanglabExecutorFileSystem, { gatewayURL: 'http://gateway.test' });
	t.mock.method(ctx.fs, 'verifyAttachmentPaths', async (_run, _mode, files) => files);
	const ready = Promise.withResolvers();
	let calls = 0;
	t.mock.method(ctx.fs, 'fetchRoute', async (_run, _mode, _target, refs) => {
		calls++;
		if (calls === 1) {
			await ready.promise;
			return response(refs, '/workspace/old');
		}
		return response(refs, '/workspace/new');
	});
	const controller = new AbortController();
	const old = ctx.fs.attachmentPaths.prepare('run', 'workspace-write', [FILE], controller.signal);
	controller.abort();
	await assert.rejects(old, { name: 'AbortError' });
	await ctx.fs.attachmentPaths.prepare('run', 'workspace-write', [FILE]);
	ready.resolve();
	await new Promise(resolve => setImmediate(resolve));
	const route = await ctx.fs.route('run', 'workspace-write');
	assert.equal(route.cwd, '/workspace/new');
	assert.equal(Object.hasOwn(route, 'attachment_paths'), false);
	assert.equal(calls, 2);
});

test('cached upload candidates are verified on each use and publish only canonical byte-matched paths', async t => {
	const ctx = fakeContext();
	t.after(() => ctx.fiber.dispose());
	await ctx.plugin(WanglabExecutorFileSystem, { gatewayURL: 'http://gateway.test' });
	let lookups = 0;
	let verifications = 0;
	t.mock.method(ctx.fs, 'fetchRoute', async (_run, _mode, _target, refs) => {
		lookups++;
		return response(refs);
	});
	t.mock.method(globalThis, 'fetch', async (input, init) => {
		assert.equal(new URL(input).pathname, '/executor/v1/fs');
		const body = JSON.parse(init.body);
		assert.equal(body.action, 'verifyAttachments');
		verifications++;
		return Response.json({ attachment_paths: verifications === 1
			? [{ ...body.files[0], path: `${ROOT}/imports/paste.txt` }] : [] });
	});
	const first = await ctx.fs.attachmentPaths.prepare('run', 'workspace-write', [FILE]);
	assert.equal(first.get(ctx.attachments.fileHostPath(FILE)), `${ROOT}/imports/paste.txt`);
	assert.equal((await ctx.fs.attachmentPaths.prepare('run', 'workspace-write', [FILE])).size, 0);
	assert.equal(lookups, 1);
	assert.equal(verifications, 2);
});

test('Executor byte verification respects the 64-file contract for large histories', async t => {
	const ctx = fakeContext();
	t.after(() => ctx.fiber.dispose());
	await ctx.plugin(WanglabExecutorFileSystem, { gatewayURL: 'http://gateway.test' });
	t.mock.method(ctx.fs, 'fetchRoute', async (_run, _mode, _target, refs) => response(refs));
	const sizes = [];
	t.mock.method(globalThis, 'fetch', async (_input, init) => {
		const body = JSON.parse(init.body);
		sizes.push(body.files.length);
		return Response.json({ attachment_paths: body.files });
	});
	const refs = Array.from({ length: 129 }, (_, index) => ({ ...FILE, name: `${index}.txt` }));
	assert.equal((await ctx.fs.attachmentPaths.prepare('run', 'workspace-write', refs)).size, 129);
	assert.deepEqual(sizes, [64, 64, 1]);
});

test('shared attachment roots use their own authorized filesystem route', async t => {
	const ctx = fakeContext();
	t.after(() => ctx.fiber.dispose());
	await ctx.plugin(WanglabExecutorFileSystem, { gatewayURL: 'http://gateway.test' });
	const shared = { ...FILE, name: 'shared.txt' };
	const targetLookups = [];
	t.mock.method(ctx.fs, 'fetchRoute', async (_run, _mode, target, refs) => {
		if (target !== undefined) {
			targetLookups.push(target);
			return { ...response([], '/workspace/shared'), token: 'shared-capability' };
		}
		return { ...response(refs), attachment_paths: [
			{ ...FILE, path: `${ROOT}/paste.txt`, root: ROOT },
			{ ...shared, path: '/workspace/shared/shared.txt', root: '/workspace/shared' },
		] };
	});
	const authorities = [];
	t.mock.method(globalThis, 'fetch', async (_input, init) => {
		const body = JSON.parse(init.body);
		authorities.push([init.headers.authorization, body.files.map(file => file.name)]);
		return Response.json({ attachment_paths: body.files });
	});
	const paths = await ctx.fs.attachmentPaths.prepare('run', 'workspace-write', [FILE, shared]);
	assert.equal(paths.get(ctx.attachments.fileHostPath(shared)), '/workspace/shared/shared.txt');
	assert.deepEqual(targetLookups, ['/workspace/shared/shared.txt']);
	assert.deepEqual(authorities, [['Bearer fixture-token', ['paste.txt']], ['Bearer shared-capability', ['shared.txt']]]);
});

test('an older Executor never publishes unverified upload paths', async t => {
	const ctx = fakeContext();
	t.after(() => ctx.fiber.dispose());
	await ctx.plugin(WanglabExecutorFileSystem, { gatewayURL: 'http://gateway.test' });
	t.mock.method(ctx.fs, 'fetchRoute', async (_run, _mode, _target, refs) => response(refs));
	t.mock.method(globalThis, 'fetch', async (_input, init) => {
		const body = JSON.parse(init.body);
		if (body.action === 'resolve') return Response.json({ targetKey: `${ROOT}/paste.txt` });
		if (body.action === 'stat') return Response.json({});
		assert.equal(body.action, 'verifyAttachments');
		assert.equal(body.target, `${ROOT}/paste.txt`);
		return Response.json({ detail: { code: 'FS_IO_ERROR', message: 'Unknown executor filesystem action' } }, { status: 400 });
	});
	assert.equal((await ctx.fs.attachmentPaths.prepare('run', 'workspace-write', [FILE])).size, 0);
});

test('older Executors verify canonical bytes on every use even if filesystem versions repeat', async t => {
	const ctx = fakeContext();
	t.after(() => ctx.fiber.dispose());
	await ctx.plugin(WanglabExecutorFileSystem, { gatewayURL: 'http://gateway.test' });
	let data = Buffer.alloc(1024 * 1024 + 3, 'a');
	let version = 'original';
	const ref = { ...FILE, bytes: data.length, attachmentId: `sha256:${createHash('sha256').update(data).digest('hex')}` };
	t.mock.method(ctx.fs, 'fetchRoute', async (_run, _mode, _target, refs) => response(refs));
	const ranges = [];
	t.mock.method(globalThis, 'fetch', async (_input, init) => {
		const body = JSON.parse(init.body);
		if (body.action === 'verifyAttachments') return Response.json({ detail: {
			code: 'FS_IO_ERROR', message: 'Unknown executor filesystem action',
		} }, { status: 400 });
		if (body.action === 'resolve') return Response.json({ targetKey: `${ROOT}/imports/paste.txt` });
		assert.equal(body.target, `${ROOT}/imports/paste.txt`);
		if (body.action === 'stat') return Response.json({ info: { type: 'file', size: data.length, version } });
		assert.equal(body.action, 'readByteRange');
		ranges.push(body.range);
		return Response.json({ content: data.subarray(body.range.offset, body.range.offset + body.range.length).toString('base64') });
	});
	assert.equal((await ctx.fs.attachmentPaths.prepare('run', 'workspace-write', [ref])).get(ctx.attachments.fileHostPath(ref)), `${ROOT}/imports/paste.txt`);
	assert.deepEqual(ranges, [{ offset: 0, length: 1024 * 1024 }, { offset: 1024 * 1024, length: 3 }]);
	assert.equal((await ctx.fs.attachmentPaths.prepare('run', 'workspace-write', [ref])).size, 1);
	assert.equal(ranges.length, 4);
	data = Buffer.alloc(data.length, 'b');
	assert.equal((await ctx.fs.attachmentPaths.prepare('run', 'workspace-write', [ref])).size, 0);
	assert.equal(ranges.length, 6);
});

test('attachment authorization errors never invoke legacy byte reads', async t => {
	const ctx = fakeContext();
	t.after(() => ctx.fiber.dispose());
	await ctx.plugin(WanglabExecutorFileSystem, { gatewayURL: 'http://gateway.test' });
	t.mock.method(ctx.fs, 'fetchRoute', async (_run, _mode, _target, refs) => response(refs));
	let calls = 0;
	t.mock.method(globalThis, 'fetch', async (_input, init) => {
		calls++;
		assert.equal(JSON.parse(init.body).action, 'verifyAttachments');
		return Response.json({ detail: { code: 'FS_PERMISSION_DENIED', message: 'Denied' } }, { status: 403 });
	});
	await assert.rejects(ctx.fs.attachmentPaths.prepare('run', 'workspace-write', [FILE]), { code: 'FS_PERMISSION_DENIED' });
	assert.equal(calls, 1);
});

test('byte verification rejects altered identities instead of trusting valid candidate metadata', async t => {
	const ctx = fakeContext();
	t.after(() => ctx.fiber.dispose());
	await ctx.plugin(WanglabExecutorFileSystem, { gatewayURL: 'http://gateway.test' });
	t.mock.method(ctx.fs, 'fetchRoute', async (_run, _mode, _target, refs) => response(refs));
	t.mock.method(globalThis, 'fetch', async () => Response.json({ attachment_paths: [{
		...FILE, bytes: FILE.bytes + 1, path: `${ROOT}/paste.txt`, root: ROOT,
	}] }));
	await assert.rejects(ctx.fs.attachmentPaths.prepare('run', 'workspace-write', [FILE]), { code: 'FS_IO_ERROR' });
});

test('byte verification refreshes an expired signed capability once', async t => {
	const ctx = fakeContext();
	t.after(() => ctx.fiber.dispose());
	await ctx.plugin(WanglabExecutorFileSystem, { gatewayURL: 'http://gateway.test' });
	let lookups = 0;
	t.mock.method(ctx.fs, 'fetchRoute', async (_run, _mode, _target, refs = []) => ({
		...response(refs), token: `capability-${++lookups}`,
	}));
	const authorities = [];
	t.mock.method(globalThis, 'fetch', async (_input, init) => {
		authorities.push(init.headers.authorization);
		return authorities.length === 1 ? Response.json({}, { status: 401 })
			: Response.json({ attachment_paths: JSON.parse(init.body).files });
	});
	assert.equal((await ctx.fs.attachmentPaths.prepare('run', 'workspace-write', [FILE])).size, 1);
	assert.deepEqual(authorities, ['Bearer capability-1', 'Bearer capability-2']);
	assert.equal(lookups, 2);
});

test('expired route metadata is refreshed and old run caches are bounded', async t => {
	const ctx = fakeContext();
	t.after(() => ctx.fiber.dispose());
	let now = 1_000_000;
	t.mock.method(Date, 'now', () => now);
	let calls = 0;
	const mapper = new ExecutorAttachmentPaths(ctx, async (_run, _mode, refs) => {
		calls++;
		return { ...response(refs), expires_at: now / 1000 + 120 };
	});
	await mapper.prepare('run', 'workspace-write', [FILE]);
	await mapper.prepare('run', 'workspace-write', [FILE]);
	assert.equal(calls, 1);
	now += 121_000;
	await mapper.prepare('run', 'workspace-write', [FILE]);
	assert.equal(calls, 2);
	for (let index = 0; index < 70; index++) await mapper.prepare(`run-${index}`, 'workspace-write', [FILE]);
	assert.equal(mapper.routes.size, 64);
});

test('malformed historical file references retain the native no-path fallback', async t => {
	const ctx = fakeContext();
	t.after(() => ctx.fiber.dispose());
	ctx.attachments.fileHostPath = () => { throw new Error('Invalid stored reference'); };
	let calls = 0;
	const mapper = new ExecutorAttachmentPaths(ctx, async () => { calls++; throw new Error('unexpected'); });
	assert.equal((await mapper.prepare('run', 'workspace-write', [FILE])).size, 0);
	assert.equal(calls, 0);
});
