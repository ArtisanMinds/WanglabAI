import assert from 'node:assert/strict';
import { test } from 'node:test';
import { Context } from '@deepseek-ai/cordis';
import { AgentModel, installModelSelectionOverride, modelSelectionProjectionDefinition } from '@deepseek-ai/dsh-agent';
import { createLiveSession } from '@deepseek-ai/dsh-agent-loop-testkit';
import { SessionId } from '@deepseek-ai/dsh-session';
import PersistedSessionDataService from '@deepseek-ai/dsh-session-data-persisted';
import SessionProjectionRegistry from '@deepseek-ai/dsh-session-projection';
import SessionStore from '@deepseek-ai/dsh-session-store';
import { WanglabExecutorFileSystem } from '../wanglab-executor-fs.mjs';
import WanglabExecutorSubprocessRuntime from '../wanglab-executor-subprocess.mjs';

for (const historical of [undefined, 'wanglab-run-retired']) {
	for (const legacyContext of [false, true]) {
	test(`executor routing follows root and Flash bindings with ${historical ? 'old history' : 'no request header'} (${legacyContext ? 'session context' : 'model selection'})`, async t => {
		const previous = process.env.AGENT_RUNTIME_SECRET;
		process.env.AGENT_RUNTIME_SECRET = 'binding-fixture-secret';
		t.after(() => {
			if (previous === undefined) delete process.env.AGENT_RUNTIME_SECRET;
			else process.env.AGENT_RUNTIME_SECRET = previous;
		});
		const routes = [];
		t.mock.method(globalThis, 'fetch', async (input, init) => {
			const url = new URL(input);
			if (url.pathname === '/internal/v1/executor/route') {
				routes.push(JSON.parse(init.body).run_id);
				return Response.json({ url: 'http://executor.test', token: 'test-token', cwd: '/workspace', expires_at: 9_999_999_999 });
			}
			if (url.pathname === '/executor/v1/processes') return Response.json({ id: 'process', pid: 1 });
			if (url.pathname === '/executor/v1/fs') return Response.json({ content: 'fixture' });
			return Response.json({ stdout: { data: '', next_offset: 0 }, stderr: { data: '', next_offset: 0 }, outcome: { exit_code: 0, signal: null } });
		});
		const ctx = new Context();
		t.after(() => ctx.fiber.dispose());
		await ctx.plugin(SessionStore);
		await ctx.plugin(PersistedSessionDataService);
		await ctx.plugin(SessionProjectionRegistry);
		const projection = await ctx.sessionProjections.register(modelSelectionProjectionDefinition);
		const session = await createLiveSession(ctx, { id: SessionId('binding-session') });
		if (historical) session.append('request/header', { header: { config: { provider: historical, model: 'fixture' } }, reason: 'initial' });
		const options = { provider: 'wanglab-run-original', model: 'fixture' };
		const model = new AgentModel(() => projection.stateOf(session), session, options, ctx);
		assert.equal(model.current()?.provider, historical ?? options.provider);
		const selection = { current: { provider: 'wanglab-run-current', model: 'fixture' } };
		const dispose = installModelSelectionOverride(ctx, () => selection.current);
		t.after(dispose);
		ctx.provide('agents', { currentInitiator: () => legacyContext
			? { ctx, session: { requestContext: () => selection.current }, options }
			: { ctx, session, model, options }
		});
		ctx.provide('sandboxPolicy', { defaultMode: 'workspace-write', resolve: () => ({ mode: 'workspace-write' }) });
		await ctx.plugin(WanglabExecutorFileSystem, { gatewayURL: 'http://gateway.test' });
		await ctx.plugin(WanglabExecutorSubprocessRuntime, { gatewayURL: 'http://gateway.test' });
		for (const runId of ['current', 'next']) {
			selection.current = { provider: `wanglab-run-${runId}${runId === 'next' ? '-flash' : ''}`, model: 'fixture' };
			assert.equal(await ctx.fs.readText({ targetKey: '/workspace/file' }), 'fixture');
			const handle = ctx.subprocess.spawn({ argv: ['true'], cwd: '/workspace', env: {}, signal: new AbortController().signal, graceMs: 100,
				stdio: { stdin: 'ignore', stdout: { maxBytes: 1024 }, stderr: { maxBytes: 1024 } } });
			assert.equal((await handle.done).exitCode, 0);
		}
		assert.deepEqual(routes, ['current', 'current', 'next', 'next']);
	});
	}
}

test('requested paths expand only a leading ~ to the Executor home', async t => {
	const previous = process.env.AGENT_RUNTIME_SECRET;
	process.env.AGENT_RUNTIME_SECRET = 'binding-fixture-secret';
	t.after(() => {
		if (previous === undefined) delete process.env.AGENT_RUNTIME_SECRET;
		else process.env.AGENT_RUNTIME_SECRET = previous;
	});
	const sent = [];
	t.mock.method(globalThis, 'fetch', async (input, init) => {
		const url = new URL(input);
		if (url.pathname === '/internal/v1/executor/route') {
			return Response.json({ url: 'http://executor.test', token: 'test-token', cwd: '/home/user/workspace', expires_at: 9_999_999_999 });
		}
		const body = JSON.parse(init.body);
		sent.push([body.action, body.path, body.cwd]);
		return Response.json(body.action === 'lstat' ? { info: { type: 'directory', version: 'v' } } : { targetKey: body.path, displayPath: body.path });
	});
	const ctx = new Context();
	t.after(async () => { await ctx.fiber.dispose(); });
	ctx.provide('agents', { currentInitiator: () => ({ ctx, model: { current: () => ({ provider: 'wanglab-run-current', model: 'fixture' }) }, session: { requestContext: () => undefined, requestHeader: () => undefined } }) });
	ctx.provide('sandboxPolicy', { defaultMode: 'danger-full-access', resolve: () => ({ mode: 'danger-full-access' }) });
	await ctx.plugin(WanglabExecutorFileSystem, { gatewayURL: 'http://gateway.test' });
	await ctx.fs.resolve('~/notes/a.md');
	await ctx.fs.resolve('~user/x.txt');
	await ctx.fs.resolve('a/~/b.txt', { cwd: '~' });
	await ctx.fs.lstat('~');
	assert.deepEqual(sent, [
		['resolve', '/home/user/notes/a.md', undefined],
		['resolve', '~user/x.txt', undefined],
		['resolve', 'a/~/b.txt', '~'],
		['lstat', '/home/user', undefined],
	]);
});

test('pre-Agent session cwd canonicalization describes an absolute target without granting filesystem access', async t => {
	const ctx = new Context();
	t.after(() => ctx.fiber.dispose());
	ctx.provide('agents', { currentInitiator: () => undefined });
	ctx.provide('sandboxPolicy', { defaultMode: 'workspace-write', resolve: () => ({ mode: 'workspace-write' }) });
	const remote = t.mock.method(globalThis, 'fetch', async () => { throw new Error('creation must not contact an Executor'); });
	await ctx.plugin(WanglabExecutorFileSystem, { gatewayURL: 'http://gateway.test' });
	const path = '/workspace/server-selected-conversation';
	const target = await ctx.fs.resolve(path);
	assert.equal(ctx.fs.processPath(target), path);
	assert.equal(target.displayPath, path);
	for (const operation of [
		() => ctx.fs.resolve('relative'),
		() => ctx.fs.resolve('/workspace/../other'),
		() => ctx.fs.stat(target),
		() => ctx.fs.readText(target),
		() => ctx.fs.writeText(target, 'must not write'),
	]) await assert.rejects(operation(), /no active Wanglab AgentRun route/);
	const controller = new AbortController();
	controller.abort();
	await assert.rejects(ctx.fs.resolve(path, { signal: controller.signal }), { code: 'FS_ABORTED' });
	assert.equal(remote.mock.callCount(), 0);
});
