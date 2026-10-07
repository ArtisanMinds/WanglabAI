import assert from 'node:assert/strict';
import { posix } from 'node:path';
import { test } from 'node:test';
import { Context } from '@deepseek-ai/cordis';
import { assembleContextFor, installModelSelection } from '@deepseek-ai/dsh-agent';
import AgentLoop from '@deepseek-ai/dsh-agent-loop';
import { mountAgentLoopTestDependencies } from '@deepseek-ai/dsh-agent-loop-testkit';
import { ToolCallId } from '@deepseek-ai/dsh-llm';
import * as Persona from '@deepseek-ai/dsh-persona';
import SandboxPolicy from '@deepseek-ai/dsh-sandbox-policy';
import { SessionId } from '@deepseek-ai/dsh-session';
import { renderContextSnapshot, renderPrompt } from '@deepseek-ai/dsh-system-prompt';
import * as ToolFs from '@deepseek-ai/dsh-tool-fs';
import WanglabExecutorFileSystem from '../wanglab-executor-fs.mjs';

const NATIVE = '/workspace/chat-private';
const FOLDER = '/workspace/folder-shared';

async function fixture(t, route = { cwd: FOLDER, native_cwd: NATIVE }, mode = 'workspace-write') {
	const previous = process.env.AGENT_RUNTIME_SECRET;
	process.env.AGENT_RUNTIME_SECRET = 'context-fixture-secret';
	t.after(() => {
		if (previous === undefined) delete process.env.AGENT_RUNTIME_SECRET;
		else process.env.AGENT_RUNTIME_SECRET = previous;
	});
	const routes = [];
	const files = new Map();
	t.mock.method(globalThis, 'fetch', async (input, init) => {
		const url = new URL(input);
		const body = JSON.parse(init.body);
		if (url.pathname === '/internal/v1/executor/route') {
			routes.push(body);
			if (body.context_only) return Response.json({ ...route, session_id: body.run_id, expires_at: 9_999_999_999 });
			return Response.json({ ...route, url: 'http://executor.test', token: 'signed-fixture', expires_at: 9_999_999_999 });
		}
		assert.equal(url.pathname, '/executor/v1/fs');
		assert.equal(init.headers.authorization, 'Bearer signed-fixture');
		if (body.action === 'resolve') {
			let cwd = body.cwd ?? route.cwd;
			if (route.workspace_imported && cwd.startsWith(NATIVE)) cwd = `${route.cwd}${cwd.slice(NATIVE.length)}`;
			const path = posix.resolve(cwd, body.path);
			return Response.json({ targetKey: path, displayPath: path });
		}
		assert.equal(body.action, 'writeText');
		assert.ok(body.target.startsWith(`${route.cwd}/`), 'fixture refuses mutations outside the signed workspace');
		const before = files.get(body.target) ?? null;
		files.set(body.target, body.content);
		return Response.json({ operation: before === null ? 'create' : 'update', version: 'fixture-version', before, after: body.content });
	});
	const ctx = new Context();
	t.after(() => ctx.fiber.dispose());
	await mountAgentLoopTestDependencies(ctx, { systemPrompt: { includeHarnessIdentity: false, personaPrefix: '' } });
	await ctx.plugin(AgentLoop, { agents: [] });
	await ctx.plugin(SandboxPolicy, { mode, workspaceRoot: '/fallback' });
	await ctx.plugin(WanglabExecutorFileSystem, { gatewayURL: 'http://gateway.test' });
	await ctx.plugin(ToolFs);
	const agent = async (id, { work = false, provider = `wanglab-run-${id}`, includeRuntimeContext = true } = {}) => {
		const selection = { current: { provider, model: 'fixture' } };
		const handle = await ctx.agents.create({
			sessionId: SessionId(id), meta: { cwd: NATIVE },
			agentOptions: { provider: 'wanglab-run-retired', model: 'fixture' },
			setup: async agentCtx => {
				installModelSelection(agentCtx, selection);
				await agentCtx.plugin(Persona, { prefix: 'WanglabAI fixture.', suffix: work ? 'Your working directory is {{cwd}}.' : '', includeRuntimeContext });
			},
		});
		return { agent: handle.agent, selection };
	};
	let call = 0;
	const write = (agent, path) => ctx.agents.withInitiator(agent, () => ctx.tools.execute({
		callId: ToolCallId(`fixture-write-${++call}`), name: 'write',
		arguments: { file_path: path, content: 'fixture contents' }, agent,
		signal: new AbortController().signal,
	}));
	return { ctx, agent, routes, files, write };
}

for (const [label, route] of [
	['private', { cwd: NATIVE }],
	['moved', { cwd: FOLDER, native_cwd: NATIVE }],
	['imported', { cwd: FOLDER, native_cwd: NATIVE, workspace_imported: true }],
]) {
	test(`${label} Chat/Work retain one native policy snapshot aligned with actual write authority`, async t => {
		const h = await fixture(t, route);
		for (const work of [false, true]) {
			const id = `${label}-${work ? 'work' : 'chat'}`;
			const { agent } = await h.agent(id, { work });
			const header = JSON.stringify(agent.session.header);
			const assembly = await h.ctx.systemPrompt.assemble(assembleContextFor(agent));
			assert.equal(assembly.contexts.filter(entry => entry.name === 'sandbox:policy').length, 1);
			assert.ok(renderContextSnapshot(assembly).includes(JSON.stringify(route.cwd)));
			assert.equal(assembly.variables.cwd, route.cwd);
			if (work) assert.ok(renderPrompt(assembly).includes(`Your working directory is ${route.cwd}.`));
			assert.equal(h.ctx.sandboxPolicy.resolve({ session: agent.session }).workspaceRoot, NATIVE);
			for (const path of ['relative.tex', `${route.cwd}/absolute.tex`]) {
				assert.equal((await h.write(agent, path)).isError, false);
				assert.equal(h.files.get(posix.resolve(route.cwd, path)), 'fixture contents');
			}
			for (const path of ['/workspace/parent.tex', '/workspace/other-user/foreign.tex']) {
				const result = await h.write(agent, path);
				assert.equal(result.isError, true);
				assert.equal(result.error.info.code, 'FS_SANDBOX_DENIED');
				assert.equal(h.files.has(path), false);
			}
			assert.equal(JSON.stringify(agent.session.header), header);
			assert.equal(h.routes.filter(entry => entry.run_id === id && entry.context_only).length, 1);
			assert.equal(h.routes.filter(entry => entry.run_id === id && !entry.context_only && entry.target_path === undefined).length, 1);
		}
	});
}

test('image suppression, non-Wanglab providers, and agentless assemblies do not fetch or add runtime context', async t => {
	const h = await fixture(t);
	const { agent: image } = await h.agent('image', { includeRuntimeContext: false });
	const imageAssembly = await h.ctx.systemPrompt.assemble(assembleContextFor(image));
	assert.deepEqual(imageAssembly.contexts, []);
	assert.equal(imageAssembly.variables.cwd, NATIVE);
	const { agent: external } = await h.agent('external', { work: true, provider: 'openai' });
	const externalAssembly = await h.ctx.systemPrompt.assemble(assembleContextFor(external));
	assert.equal(externalAssembly.variables.cwd, NATIVE);
	assert.ok(renderContextSnapshot(externalAssembly).includes(JSON.stringify(NATIVE)));
	const agentless = await h.ctx.systemPrompt.assemble();
	assert.equal(renderContextSnapshot(agentless), '');
	assert.deepEqual(h.routes, []);
});

test('current Flash binding wins over the historical request route and reuses its cached signed route', async t => {
	const h = await fixture(t);
	const { agent, selection } = await h.agent('current-flash', { work: true });
	for (const provider of ['wanglab-run-current-flash', 'wanglab-run-next']) {
		selection.current = { provider, model: 'fixture' };
		await h.ctx.systemPrompt.assemble(assembleContextFor(agent));
		await h.ctx.systemPrompt.assemble(assembleContextFor(agent));
	}
	assert.deepEqual(h.routes.map(entry => entry.run_id), ['current', 'next']);
});

test('read-only policy keeps its wording and blocks writes after cwd relocation', async t => {
	const h = await fixture(t, { cwd: FOLDER, native_cwd: NATIVE }, 'read-only');
	const { agent } = await h.agent('read-only', { work: true });
	const assembly = await h.ctx.systemPrompt.assemble(assembleContextFor(agent));
	assert.equal(assembly.variables.cwd, FOLDER);
	assert.ok(renderContextSnapshot(assembly).includes('WangH workspace access: read-only.'));
	assert.ok(!renderContextSnapshot(assembly).includes('workspace-write'));
	const result = await h.write(agent, 'blocked.tex');
	assert.equal(result.error.info.code, 'FS_SANDBOX_DENIED');
	assert.equal(h.files.size, 0);
});
