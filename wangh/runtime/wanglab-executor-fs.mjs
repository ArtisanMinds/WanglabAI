import { createHash, createHmac } from 'node:crypto';
import { posix } from 'node:path';
import { executionCwd, executionPath, executorHomePath } from './wanglab-executor-workspace.mjs';
import { pathToFileURL } from 'node:url';
import z from '@deepseek-ai/schemastery';
import { FileSystem, FsError } from '@deepseek-ai/dsh-fs';
import { ExecutorAttachmentPaths, executorRunId } from './wanglab-executor-attachments.mjs';

const RUN_PROVIDER_PREFIX = 'wanglab-run-';
// Same remedy as the gateway's non-text read error, so the model switches tools
// instead of concluding the file is damaged.
const NOT_TEXT_REMEDY = 'For PDF, Office or image files, use the matching document skill or a terminal command instead of read';
const ROUTE_REFRESH_SKEW_SECONDS = 15;

export const name = 'wanglab-executor-fs';

export const Config = z.object({
	gatewayURL: z.string().default(
		process.env.AGENT_HARNESS_GATEWAY_URL ?? 'http://webui:8080'
	)
});

function runtimeToken() {
	const secret = process.env.AGENT_RUNTIME_SECRET;
	if (!secret) throw new Error('wanglab-executor-fs: AGENT_RUNTIME_SECRET is required');
	return createHmac('sha256', secret)
		.update('wanglab-agent-runtime-v1')
		.digest('hex');
}

function currentRunId(ctx) {
	const agent = ctx.get('agents')?.currentInitiator();
	const provider =
		agent?.model?.current()?.provider ??
		agent?.session?.requestContext?.()?.provider ??
		agent?.session?.requestHeader?.()?.config?.provider ??
		agent?.options?.provider;
	if (typeof provider !== 'string' || !provider.startsWith(RUN_PROVIDER_PREFIX)) {
		throw new Error('wanglab-executor-fs: no active Wanglab AgentRun route');
	}
	const runId = executorRunId(provider);
	if (!runId) throw new Error('wanglab-executor-fs: AgentRun route is empty');
	return runId;
}

function fsError(payload, fallback) {
	const detail = payload?.detail;
	const code = typeof detail?.code === 'string' ? detail.code : 'FS_IO_ERROR';
	const message = typeof detail === 'string' ? detail
		: typeof detail?.message === 'string' ? detail.message : fallback;
	return new FsError(message, code);
}

function routeContains(route, path) {
	if (typeof route?.cwd !== 'string' || typeof path !== 'string') return false;
	if (!posix.isAbsolute(path) || path.includes('\0') || path.includes('\\') || path.split('/').includes('..')) return false;
	const relative = posix.relative(route.cwd, path);
	return relative === '' || (relative !== '..' && !relative.startsWith('../') && !posix.isAbsolute(relative));
}

export class WanglabExecutorFileSystem extends FileSystem {
	static Config = Config;
	static inject = ['sandboxPolicy'];

	constructor(ctx, config) {
		super(ctx);
		this.config = config;
		this.routes = new Map();
		this.defaultMode = ctx.sandboxPolicy.defaultMode;
		this.attachmentPaths = new ExecutorAttachmentPaths(ctx,
			async (runId, mode, refs, signal) => {
				const route = await this.fetchRoute(runId, mode, undefined, refs, signal);
				signal?.throwIfAborted();
				const { attachment_paths: _attachmentPaths, ...capability } = route;
				this.routes.set(`${runId}:${mode}:default`, { value: capability });
				return route;
			},
			(runId, mode, files, signal) => this.verifyAttachmentPaths(runId, mode, files, signal));
		ctx.inject(['workingDirectory'], directoryCtx => directoryCtx.on('system-prompt/assemble', async (_assembly, context, next) => {
			const agent = context.agent;
			const selected = context.modelSelection ?? agent?.model?.current();
			const assembly = await next();
			const policyContext = assembly.contexts.find(entry => entry.name === 'sandbox:policy');
			const directoryContext = assembly.contexts.find(entry => entry.name === 'working-directory:current');
			if (!agent || (!policyContext && !directoryContext)) return assembly;
			const provider = selected?.provider ?? assembly.variables.provider ?? agent.options?.provider;
			const runId = executorRunId(provider);
			if (!runId) return assembly;
			const policy = ctx.sandboxPolicy.resolve({ session: agent.session });
			const directory = directoryCtx.workingDirectory.get(agent.session);
			context.signal?.throwIfAborted();
			const route = await this.route(runId, policy.mode, false, undefined, true);
			context.signal?.throwIfAborted();
			if (typeof route.cwd !== 'string' || !posix.isAbsolute(route.cwd)
				|| route.cwd.includes('\0') || route.cwd.includes('\\') || route.cwd.split('/').includes('..')) {
				throw new FsError('Executor returned an invalid workspace root.', 'FS_IO_ERROR');
			}
			// Relocate the existing durable policy snapshot; the native history
			// header stays unchanged, just like executionCwd's run-bound adapter.
			return {
				...assembly,
				contexts: assembly.contexts.map(entry => entry === policyContext
					? { ...entry, text: entry.text.replace(JSON.stringify(policy.workspaceRoot), JSON.stringify(route.cwd)) }
					: entry === directoryContext && directory !== undefined
						? { ...entry, text: entry.text.replace(JSON.stringify(directory), JSON.stringify(executionPath(directory, route))) }
						: entry),
				variables: assembly.variables.cwd === undefined ? assembly.variables
					: { ...assembly.variables, cwd: route.cwd },
			};
		}, { prepend: true }));
	}

	get sandboxMode() {
		return this.defaultMode;
	}

	async route(runId, mode, refresh = false, targetPath, contextOnly = false) {
		const prefix = `${runId}:${mode}:`;
		const key = `${prefix}${targetPath === undefined ? 'default' : `target:${targetPath}`}`;
		const current = this.routes.get(key);
		const now = Math.floor(Date.now() / 1000);
		if (!refresh && current?.value && current.value.expires_at > now + ROUTE_REFRESH_SKEW_SECONDS
			&& (contextOnly || (typeof current.value.url === 'string' && typeof current.value.token === 'string'))) {
			return current.value;
		}
		if (!refresh && current?.pending) {
			const value = await current.pending;
			if (contextOnly || (typeof value.url === 'string' && typeof value.token === 'string')) return value;
			return this.route(runId, mode, refresh, targetPath);
		}
		if (targetPath !== undefined && !refresh) {
			const original = await this.route(runId, mode);
			if (mode === 'danger-full-access' || routeContains(original, targetPath)) return original;
			for (const [cachedKey, cached] of this.routes) {
				if (cachedKey.startsWith(prefix) && cached.value?.expires_at > now + ROUTE_REFRESH_SKEW_SECONDS
					&& routeContains(cached.value, targetPath)) return cached.value;
			}
			const discovery = this.routes.get(`${prefix}discover`)?.pending;
			if (discovery) {
				await discovery.catch(() => {});
				return this.route(runId, mode, false, targetPath);
			}
		}
		const attachment = targetPath === undefined ? undefined : this.attachmentPaths.reference(runId, mode, targetPath);
		const pending = this.fetchRoute(runId, mode, targetPath, attachment === undefined ? undefined : [attachment], undefined, contextOnly);
		this.routes.set(key, { pending });
		if (targetPath !== undefined) this.routes.set(`${prefix}discover`, { pending });
		try {
			const value = await pending;
			this.routes.set(targetPath === undefined || !routeContains(value, targetPath) ? key : `${prefix}root:${value.cwd}`, { value });
			if (targetPath !== undefined && routeContains(value, targetPath)) this.routes.delete(key);
			return value;
		} catch (error) {
			if (this.routes.get(key)?.pending === pending) this.routes.delete(key);
			throw error;
		} finally {
			if (this.routes.get(`${prefix}discover`)?.pending === pending) this.routes.delete(`${prefix}discover`);
		}
	}

	async fetchRoute(runId, mode, targetPath, attachmentRefs, signal, contextOnly = false) {
		const endpoint = new URL('/internal/v1/executor/route', this.config.gatewayURL);
		const response = await fetch(endpoint, {
			method: 'POST',
			headers: {
			authorization: `Bearer ${runtimeToken()}`,
				'content-type': 'application/json'
			},
			body: JSON.stringify({ run_id: runId, sandbox_mode: mode,
				...(contextOnly ? { context_only: true } : {}),
				...(targetPath === undefined ? {} : { target_path: targetPath }),
				...(attachmentRefs === undefined ? {} : { attachment_refs: attachmentRefs }) }),
			signal,
		});
		const payload = await response.json().catch(() => undefined);
		if (!response.ok || (contextOnly ? typeof payload?.cwd !== 'string'
			: typeof payload?.url !== 'string' || typeof payload?.token !== 'string')) {
			const detail = typeof payload?.detail === 'string' ? payload.detail : `HTTP ${response.status}`;
			throw new Error(`wanglab-executor-fs: executor route failed: ${detail}`);
		}
		return payload;
	}

	async verifyAttachmentPaths(runId, mode, files, signal) {
		const groups = new Map();
		for (const file of files) {
			signal?.throwIfAborted();
			const route = await this.route(runId, mode, false, file.path);
			signal?.throwIfAborted();
			const key = JSON.stringify([route.url, route.token]);
			if (!groups.has(key)) groups.set(key, { route, files: [] });
			groups.get(key).files.push(file);
		}
		const verified = [];
		for (const group of groups.values()) {
			for (let offset = 0; offset < group.files.length; offset += 64) {
				const batch = group.files.slice(offset, offset + 64);
				try {
					const { value, route } = await this.attachmentRequest(runId, mode, group.route,
						{ action: 'verifyAttachments', files: batch, target: batch[0].path }, signal);
					group.route = route;
					if (!Array.isArray(value?.attachment_paths)) throw new FsError('Executor returned invalid attachment bindings.', 'FS_IO_ERROR');
					verified.push(...value.attachment_paths);
				} catch (error) {
					if (error?.code !== 'FS_IO_ERROR' || error.message !== 'Unknown executor filesystem action') throw error;
					verified.push(...await this.legacyVerifiedAttachmentPaths(runId, mode, group.route, batch, signal));
				}
			}
		}
		return verified;
	}

	async attachmentRequest(runId, mode, route, payload, signal) {
		for (let attempt = 0; attempt < 2; attempt++) {
			if (attempt > 0) route = await this.route(runId, mode, true, payload.target ?? payload.path);
			signal?.throwIfAborted();
			const response = await fetch(new URL('/executor/v1/fs', route.url), {
				method: 'POST',
				headers: { authorization: `Bearer ${route.token}`, 'content-type': 'application/json' },
				body: JSON.stringify(payload), signal,
			});
			const value = await response.json().catch(() => undefined);
			signal?.throwIfAborted();
			if (response.status === 401 && attempt === 0) continue;
			if (!response.ok) throw fsError(value, 'Executor attachment verification failed');
			if (!value || typeof value !== 'object') throw new FsError('Executor returned invalid attachment bindings.', 'FS_IO_ERROR');
			return { value, route };
		}
		throw new FsError('Executor filesystem capability expired', 'FS_PERMISSION_DENIED');
	}

	async legacyVerifiedAttachmentPaths(runId, mode, route, files, signal) {
		const call = async payload => {
			const result = await this.attachmentRequest(runId, mode, route, payload, signal);
			route = result.route;
			return result.value;
		};
		const verified = [];
		for (const file of files) {
			try {
				const resolved = await call({ action: 'resolve', path: file.path });
				const path = resolved.targetKey;
				if (typeof path !== 'string' || !posix.isAbsolute(path) || posix.normalize(path) !== path
					|| path.includes('\0') || path.includes('\\') || (mode !== 'danger-full-access' && !routeContains(route, path))) {
					throw new FsError('Executor returned invalid attachment bindings.', 'FS_IO_ERROR');
				}
				const before = (await call({ action: 'stat', target: path })).info;
				if (before?.type !== 'file' || before.size !== file.bytes || typeof before.version !== 'string' || !before.version) continue;
				const hash = createHash('sha256');
				for (let offset = 0; offset < file.bytes; offset += 1024 * 1024) {
					const length = Math.min(1024 * 1024, file.bytes - offset);
					const chunk = await call({ action: 'readByteRange', target: path, range: { offset, length } });
					if (typeof chunk.content !== 'string' || chunk.content.length > 4 * Math.ceil(length / 3)) {
						throw new FsError('Executor returned invalid attachment bytes.', 'FS_IO_ERROR');
					}
					const bytes = Buffer.from(chunk.content, 'base64');
					if (bytes.length !== length || bytes.toString('base64') !== chunk.content) {
						throw new FsError('Executor returned invalid attachment bytes.', 'FS_IO_ERROR');
					}
					hash.update(bytes);
				}
				const digest = `sha256:${hash.digest('hex')}`;
				const after = (await call({ action: 'stat', target: path })).info;
				if (after?.type !== 'file' || after.size !== before.size || after.version !== before.version) continue;
				if (digest === file.attachmentId) verified.push({ ...file, path,
					root: routeContains(route, path) ? route.cwd : posix.dirname(path) });
			} catch (error) {
				if (error?.code !== 'FS_NOT_FOUND') throw error;
			}
		}
		return verified;
	}

	async requestResponse(action, payload, signal, sandboxPolicy) {
		const runId = currentRunId(this.ctx);
		const session = this.ctx.get('agents')?.currentInitiator()?.session;
		const policy = sandboxPolicy ?? this.ctx.sandboxPolicy.resolve({ session });
		const original = await this.route(runId, policy.mode);
		if (payload.cwd !== undefined) payload = { ...payload, cwd: executionCwd(payload.cwd, original) };
		if (action === 'resolve' && typeof payload.path === 'string') {
			payload = { ...payload, path: executionCwd(payload.path, original) };
		}
		const path = payload.target ?? payload.path;
		const base = payload.cwd ?? original.cwd;
		const requestedTarget = typeof path === 'string' && posix.isAbsolute(path) ? path
			: typeof path === 'string' && typeof base === 'string'
				? `${posix.isAbsolute(base) ? base : `${original.cwd}/${base}`}/${path}` : undefined;
		const targetPath = executionPath(requestedTarget, original);
		for (let attempt = 0; attempt < 2; attempt++) {
			const route = await this.route(runId, policy.mode, attempt > 0, targetPath);
			const scopedPath = route.cwd !== original.cwd && typeof payload.path === 'string' && targetPath !== undefined
				? { path: targetPath, cwd: route.cwd } : {};
			const endpoint = new URL('/executor/v1/fs', route.url);
			const response = await fetch(endpoint, {
				method: 'POST',
				headers: {
					authorization: `Bearer ${route.token}`,
					'content-type': 'application/json'
				},
				body: JSON.stringify({ action, ...payload, ...scopedPath }),
				signal
			});
			if (!response.ok) {
				const value = await response.json().catch(() => undefined);
				if (response.status === 401 && attempt === 0) continue;
				throw fsError(value, `executor filesystem ${action} failed`);
			}
			return response;
		}
		throw new FsError('executor filesystem capability expired', 'FS_PERMISSION_DENIED');
	}

	async request(action, payload, signal, sandboxPolicy) {
		const response = await this.requestResponse(action, payload, signal, sandboxPolicy);
		const value = await response.json().catch(() => undefined);
		if (!value || typeof value !== 'object') {
			throw new FsError(`executor filesystem ${action} returned invalid JSON`, 'FS_IO_ERROR');
		}
		return value;
	}

	async resolve(path, opts) {
		// Session creation canonicalizes its server-owned absolute cwd before
		// an Agent exists. Describe that execution-world address without I/O;
		// every observation and mutation still requires its signed run route.
		if (this.ctx.get('agents')?.currentInitiator() === undefined
			&& typeof path === 'string' && posix.isAbsolute(path)
			&& !path.includes('\0') && !path.includes('\\') && !path.split('/').includes('..')) {
			if (opts?.signal?.aborted) throw new FsError('resolve aborted', 'FS_ABORTED');
			return { targetKey: path, displayPath: path };
		}
		return this.request('resolve', { path: executorHomePath(path), ...(opts?.cwd ? { cwd: opts.cwd } : {}) }, opts?.signal);
	}

	processPath(target) {
		return String(target.targetKey);
	}

	processPathFromHostPath(hostPath) {
		return this.attachmentPaths.path(hostPath);
	}

	fileUrl(target) {
		return pathToFileURL(this.processPath(target)).href;
	}

	contains(parent, child) {
		const relative = posix.relative(this.processPath(parent), this.processPath(child));
		return relative === '' || (relative !== '..' && !relative.startsWith('../') && !posix.isAbsolute(relative));
	}

	async stat(target, signal) {
		return (await this.request('stat', { target: this.processPath(target) }, signal)).info ?? undefined;
	}

	async lstat(path, opts, signal) {
		return (await this.request(
			'lstat',
			{ path: executorHomePath(path), ...(opts?.cwd ? { cwd: opts.cwd } : {}) },
			signal
		)).info ?? undefined;
	}

	async readText(target, signal) {
		return (await this.request('readText', { target: this.processPath(target) }, signal)).content;
	}

	async streamText(target, signal) {
		const response = await this.requestResponse('readText', {
			target: this.processPath(target), stream: true,
		}, signal);
		// Retained Executors ignore the optional stream flag and return their existing JSON.
		if (response.headers.get('content-type')?.split(';', 1)[0] === 'application/json') {
			const value = await response.json().catch(() => undefined);
			if (typeof value?.content !== 'string') throw new FsError('Executor returned invalid text.', 'FS_IO_ERROR');
			return (async function* () { signal?.throwIfAborted(); yield value.content; })();
		}
		if (!response.body || response.headers.get('content-type')?.split(';', 1)[0] !== 'application/octet-stream') {
			await response.body?.cancel();
			throw new FsError('Executor returned invalid text stream.', 'FS_IO_ERROR');
		}
		return (async function* () {
			const reader = response.body.getReader();
			const decoder = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true });
			const decode = (value, stream) => {
				try {
					return decoder.decode(value, { stream });
				} catch (error) {
					throw new FsError(`cannot read "${target.displayPath}": invalid UTF-8 text. ${NOT_TEXT_REMEDY}`, 'FS_NOT_TEXT', { cause: error });
				}
			};
			let completed = false;
			try {
				while (true) {
					signal?.throwIfAborted();
					const { done, value } = await reader.read();
					if (done) {
						completed = true;
						break;
					}
					if (value.includes(0)) throw new FsError(`cannot read "${target.displayPath}": binary file. ${NOT_TEXT_REMEDY}`, 'FS_NOT_TEXT');
					yield decode(value, true);
				}
				yield decode(undefined, false);
			} catch (error) {
				if (signal?.aborted) throw new FsError('read aborted', 'FS_ABORTED');
				throw error;
			} finally {
				if (!completed) await reader.cancel().catch(_error => undefined);
				reader.releaseLock();
			}
		})();
	}

	async readBytes(target, signal, maxBytes) {
		const value = await this.request(
			'readBytes',
			{ target: this.processPath(target), maxBytes },
			signal
		);
		return Uint8Array.from(Buffer.from(value.content, 'base64'));
	}

	async readByteRange(target, range, signal) {
		const value = await this.request('readByteRange', {
			target: this.processPath(target), range
		}, signal);
		return Uint8Array.from(Buffer.from(value.content, 'base64'));
	}

	async listDir(target, signal) {
		return (await this.request('listDir', { target: this.processPath(target) }, signal)).entries;
	}

	async writableTarget(target, sandboxPolicy) {
		const policy = sandboxPolicy ?? this.ctx.sandboxPolicy.resolve();
		if (policy.mode === 'danger-full-access') return target;
		if (policy.mode === 'read-only') {
			throw new FsError(
				`cannot write "${target.displayPath}": file access denied under read-only mode`,
				'FS_SANDBOX_DENIED'
			);
		}
		const fresh = await this.request('resolve', { path: target.displayPath }, undefined, policy);
		const route = await this.route(currentRunId(this.ctx), policy.mode, false, this.processPath(fresh));
		if (!routeContains(route, this.processPath(fresh))) {
			throw new FsError(
				`cannot write "${target.displayPath}": file access denied under workspace-write mode`,
				'FS_SANDBOX_DENIED'
			);
		}
		return fresh;
	}

	async writeText(target, content, expected, signal, sandboxPolicy) {
		const session = this.ctx.get('agents')?.currentInitiator()?.session;
		const policy = sandboxPolicy ?? this.ctx.sandboxPolicy.resolve({ session });
		const writable = await this.writableTarget(target, policy);
		return this.request('writeText', {
			target: this.processPath(writable),
			content,
			...(expected ? { expected } : {})
		}, signal, policy);
	}

	async editText(target, edit, expected, signal, sandboxPolicy) {
		const session = this.ctx.get('agents')?.currentInitiator()?.session;
		const policy = sandboxPolicy ?? this.ctx.sandboxPolicy.resolve({ session });
		const writable = await this.writableTarget(target, policy);
		return this.request('editText', {
			target: this.processPath(writable),
			edit,
			...(expected ? { expected } : {})
		}, signal, policy);
	}
}

export default WanglabExecutorFileSystem;
