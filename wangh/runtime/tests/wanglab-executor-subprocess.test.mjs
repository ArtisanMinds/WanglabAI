import assert from 'node:assert/strict';
import { getEventListeners } from 'node:events';
import { test } from 'node:test';
import { Context } from '@deepseek-ai/cordis';
import WanglabExecutorSubprocessRuntime from '../wanglab-executor-subprocess.mjs';

async function runtime(t, respond) {
	const previous = process.env.AGENT_RUNTIME_SECRET;
	process.env.AGENT_RUNTIME_SECRET = 'executor-fixture-secret';
	t.after(() => {
		if (previous === undefined) delete process.env.AGENT_RUNTIME_SECRET;
		else process.env.AGENT_RUNTIME_SECRET = previous;
	});
	t.mock.method(globalThis, 'fetch', async (input, init) => {
		const url = new URL(input);
		if (url.pathname === '/internal/v1/executor/route') {
			return Response.json({ url: 'http://executor.test', token: 'test-token', cwd: '/workspace', expires_at: 9_999_999_999 });
		}
		return respond(url, init);
	});
	const ctx = new Context();
	ctx.provide('agents', { currentInitiator: () => ({
		model: { current: () => undefined },
		session: { requestContext: () => ({ provider: 'wanglab-run-test' }) }
	}) });
	await ctx.plugin(WanglabExecutorSubprocessRuntime, { gatewayURL: 'http://gateway.test' });
	t.after(() => ctx.fiber.dispose());
	return ctx.subprocess;
}

function spec(signal) {
	return {
		argv: ['true'], cwd: '/workspace', env: {}, signal, graceMs: 100,
		stdio: { stdin: 'ignore', stdout: { maxBytes: 1024 }, stderr: { maxBytes: 1024 } }
	};
}

function completed(exitCode = 0) {
	return Response.json({
		stdout: { data: '', next_offset: 0 }, stderr: { data: '', next_offset: 0 },
		outcome: { exit_code: exitCode, signal: null }
	});
}

test('finished commands release cancellation listeners throughout a long turn', async t => {
	let deletes = 0;
	let nextId = 0;
	const service = await runtime(t, (url, init) => {
		if (init.method === 'DELETE') { deletes++; return Response.json({}); }
		if (url.pathname === '/executor/v1/processes') return Response.json({ id: `p-${nextId++}`, pid: nextId });
		return completed();
	});
	const controller = new AbortController();
	for (let index = 0; index < 128; index++) {
		const handle = service.spawn(spec(controller.signal));
		assert.equal(getEventListeners(controller.signal, 'abort').length, 1);
		assert.equal((await handle.done).exitCode, 0);
		assert.equal(getEventListeners(controller.signal, 'abort').length, 0);
	}
	controller.abort();
	await Promise.resolve();
	assert.equal(deletes, 0);
});

test('a failed spawn releases its cancellation listener', async t => {
	const service = await runtime(t, () => Response.json({ detail: 'spawn refused' }, { status: 403 }));
	const controller = new AbortController();
	await assert.rejects(service.spawn(spec(controller.signal)).done, /spawn refused/);
	assert.equal(getEventListeners(controller.signal, 'abort').length, 0);
});

test('executor preserves the native private PID and filesystem sandbox profile', async t => {
	let received;
	const service = await runtime(t, (url, init) => {
		if (url.pathname === '/executor/v1/processes') {
			received = JSON.parse(init.body).argv;
			return Response.json({ id: 'sandbox', pid: 20 });
		}
		return completed();
	});
	const command = spec(new AbortController().signal);
	command.argv = ['/usr/bin/bwrap', '--ro-bind', '/', '/', '--dev', '/dev', '--unshare-pid', '--proc', '/proc',
		'--die-with-parent', '--tmpfs', '/tmp', '--bind', '/workspace', '/workspace', '--unshare-net', '--',
		'/bin/bash', '-c', 'printf %s "$1"', 'bash', '--unshare-pid', '--proc', '/proc'];
	assert.equal((await service.spawn(command).done).exitCode, 0);
	assert.deepEqual(received, command.argv);
});

test('aborting an active command terminates it before reporting completion', async t => {
	const polling = Promise.withResolvers();
	const done = Promise.withResolvers();
	let deletes = 0;
	const service = await runtime(t, (url, init) => {
		if (init.method === 'DELETE') {
			deletes++;
			done.resolve(completed(143));
			return Response.json({});
		}
		if (url.pathname === '/executor/v1/processes') return Response.json({ id: 'active', pid: 42 });
		polling.resolve();
		return done.promise;
	});
	const controller = new AbortController();
	const handle = service.spawn(spec(controller.signal));
	await polling.promise;
	controller.abort();
	assert.equal((await handle.done).exitCode, 143);
	assert.equal(deletes, 1);
	assert.equal(getEventListeners(controller.signal, 'abort').length, 0);
});
