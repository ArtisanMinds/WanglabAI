import assert from 'node:assert/strict';
import { test } from 'node:test';
import { Context } from '@deepseek-ai/cordis';
import Runtime from '../wanglab-executor-subprocess.mjs';

const ORIGINAL = '/workspace/original';
const SHARED = '/workspace/folder';

async function runtime(t, respond) {
	const secret = process.env.AGENT_RUNTIME_SECRET;
	process.env.AGENT_RUNTIME_SECRET = 'scope-fixture-secret';
	t.after(() => {
		if (secret === undefined) delete process.env.AGENT_RUNTIME_SECRET;
		else process.env.AGENT_RUNTIME_SECRET = secret;
	});
	const routes = [];
	const requests = [];
	t.mock.method(globalThis, 'fetch', async (input, init) => {
		const url = new URL(input);
		if (url.pathname === '/internal/v1/executor/route') {
			const body = JSON.parse(init.body);
			routes.push(body);
			const cwd = body.target_path?.startsWith(`${SHARED}/`) ? SHARED : ORIGINAL;
			return Response.json({ url: 'http://executor.test', token: JSON.stringify({ cwd }), cwd, expires_at: 9_999_999_999 });
		}
		const claims = JSON.parse(init.headers.authorization.slice('Bearer '.length));
		requests.push({ path: url.pathname, method: init.method, cwd: claims.cwd });
		assert.equal(claims.cwd, SHARED, `shared allocation used ${claims.cwd} for ${url.pathname}`);
		return respond(url, init);
	});
	const ctx = new Context();
	ctx.provide('agents', { currentInitiator: () => ({ model: { current: () => undefined }, session: { requestContext: () => ({ provider: 'wanglab-run-scoped' }) } }) });
	await ctx.plugin(Runtime, { gatewayURL: 'http://gateway.test' });
	t.after(() => ctx.fiber.dispose());
	return { service: ctx.subprocess, routes, requests };
}

test('shared subprocess keeps its approved root for input, poll, cancellation, and capability refresh', async t => {
	const created = Promise.withResolvers();
	const stopped = Promise.withResolvers();
	let expired = false;
	const h = await runtime(t, (url, init) => {
		if (url.pathname === '/executor/v1/processes') {
			created.resolve();
			return Response.json({ id: 'process', pid: 1 });
		}
		if (url.pathname.endsWith('/input')) return Response.json({});
		if (init.method === 'DELETE') {
			stopped.resolve();
			return Response.json({});
		}
		if (!expired) {
			expired = true;
			return Response.json({ detail: 'Expired capability' }, { status: 401 });
		}
		return stopped.promise.then(() => Response.json({
			stdout: { data: '', next_offset: 0 }, stderr: { data: '', next_offset: 0 },
			outcome: { exit_code: 143, signal: null }
		}));
	});
	const handle = h.service.spawn({
		argv: ['true'], cwd: `${SHARED}/subdirectory`, env: {}, graceMs: 100,
		stdio: { stdin: 'pipe', stdout: { maxBytes: 1024 }, stderr: { maxBytes: 1024 } }
	});
	await created.promise;
	await new Promise((resolve, reject) => handle.stdin.write('fixture input', error => error ? reject(error) : resolve()));
	handle.terminate();
	assert.equal((await handle.done).exitCode, 143);
	assert.equal(h.routes.length, 3);
	assert.equal(h.routes[0].target_path, undefined);
	assert.deepEqual(h.routes.slice(1).map(route => route.target_path), [`${SHARED}/subdirectory`, `${SHARED}/subdirectory`]);
	assert.ok(h.requests.some(request => request.path.endsWith('/input')));
	assert.ok(h.requests.some(request => request.method === 'DELETE'));
});

test('shared PTY keeps its approved root for every lifetime request', async t => {
	let closing = false;
	const h = await runtime(t, async (url, init) => {
		if (url.pathname === '/executor/v1/terminals') return Response.json({ id: 'terminal', pid: 42 });
		if (url.pathname.endsWith('/foreground') || url.pathname.endsWith('/signal')) {
			return Response.json({ foreground: { process_group_id: 42, input_waiting: true }, process_group_id: 42 });
		}
		if (url.pathname.endsWith('/resize')) return Response.json({});
		if (url.pathname.endsWith('/activity')) return Response.json({ state: 'unknown', revision: 1 });
		if (url.pathname.endsWith('/input')) return Response.json({});
		if (init.method === 'DELETE') { closing = true; return Response.json({}); }
		await new Promise(resolve => setTimeout(resolve, 5));
		return Response.json({ output: { data: '', next_offset: 0 },
			...(closing ? { outcome: { exit_code: 0, signal: null } } : {}) });
	});
	const handle = await h.service.spawnTerminal({ argv: ['sh'], cwd: `${SHARED}/subdirectory`, env: {}, rows: 24, cols: 80, graceMs: 100 });
	await handle.write('fixture input');
	assert.equal((await handle.inspectForeground()).processGroupId, 42);
	assert.equal(await handle.signalForeground('SIGINT'), 42);
	await handle.resize(111, 37);
	assert.deepEqual(await handle.inspectActivity(), { state: 'unknown', revision: 1 });
	await handle.terminate();
	assert.equal((await handle.done).exitCode, 0);
	assert.equal(h.routes.length, 2);
	assert.ok(h.routes.every(route => route.persistent_terminal === true));
	assert.ok(h.requests.some(request => request.path.endsWith('/foreground')));
	assert.ok(h.requests.some(request => request.path.endsWith('/signal')));
	assert.ok(h.requests.some(request => request.path.endsWith('/resize')));
	assert.ok(h.requests.some(request => request.path.endsWith('/activity')));
	assert.ok(h.requests.some(request => request.method === 'DELETE'));
});
