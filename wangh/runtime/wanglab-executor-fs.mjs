import { createHmac } from 'node:crypto';
import { posix } from 'node:path';
import { pathToFileURL } from 'node:url';
import z from '@deepseek-ai/schemastery';
import { FileSystem, FsError } from '@deepseek-ai/dsh-fs';
import { currentModelSelection } from '@deepseek-ai/dsh-agent';

const RUN_PROVIDER_PREFIX = 'wanglab-run-';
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
		(agent?.ctx ? currentModelSelection(agent.ctx)?.provider : undefined) ??
		agent?.session.requestContext()?.provider ??
		agent?.session.requestHeader()?.config?.provider ??
		agent?.options?.provider;
	if (typeof provider !== 'string' || !provider.startsWith(RUN_PROVIDER_PREFIX)) {
		throw new Error('wanglab-executor-fs: no active Wanglab AgentRun route');
	}
	const runId = provider.slice(RUN_PROVIDER_PREFIX.length);
	if (!runId) throw new Error('wanglab-executor-fs: AgentRun route is empty');
	return runId;
}

function fsError(payload, fallback) {
	const detail = payload?.detail;
	const code = typeof detail?.code === 'string' ? detail.code : 'FS_IO_ERROR';
	const message = typeof detail?.message === 'string' ? detail.message : fallback;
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
	}

	get sandboxMode() {
		return this.defaultMode;
	}

	async route(runId, mode, refresh = false, targetPath) {
		const prefix = `${runId}:${mode}:`;
		const key = `${prefix}${targetPath === undefined ? 'default' : `target:${targetPath}`}`;
		const current = this.routes.get(key);
		const now = Math.floor(Date.now() / 1000);
		if (!refresh && current?.value && current.value.expires_at > now + ROUTE_REFRESH_SKEW_SECONDS) {
			return current.value;
		}
		if (!refresh && current?.pending) return current.pending;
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
		const pending = this.fetchRoute(runId, mode, targetPath);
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

	async fetchRoute(runId, mode, targetPath) {
		const endpoint = new URL('/internal/v1/executor/route', this.config.gatewayURL);
		const response = await fetch(endpoint, {
			method: 'POST',
			headers: {
			authorization: `Bearer ${runtimeToken()}`,
				'content-type': 'application/json'
			},
			body: JSON.stringify({ run_id: runId, sandbox_mode: mode,
				...(targetPath === undefined ? {} : { target_path: targetPath }) })
		});
		const payload = await response.json().catch(() => undefined);
		if (!response.ok || typeof payload?.url !== 'string' || typeof payload?.token !== 'string') {
			const detail = typeof payload?.detail === 'string' ? payload.detail : `HTTP ${response.status}`;
			throw new Error(`wanglab-executor-fs: executor route failed: ${detail}`);
		}
		return payload;
	}

	async request(action, payload, signal, sandboxPolicy) {
		const runId = currentRunId(this.ctx);
		const session = this.ctx.get('agents')?.currentInitiator()?.session;
		const policy = sandboxPolicy ?? this.ctx.sandboxPolicy.resolve({ session });
		const original = await this.route(runId, policy.mode);
		const path = payload.target ?? payload.path;
		const base = payload.cwd ?? original.cwd;
		const targetPath = typeof path === 'string' && posix.isAbsolute(path) ? path
			: typeof path === 'string' && typeof base === 'string'
				? `${posix.isAbsolute(base) ? base : `${original.cwd}/${base}`}/${path}` : undefined;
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
			const value = await response.json().catch(() => undefined);
			if (response.status === 401 && attempt === 0) continue;
			if (!response.ok) throw fsError(value, `executor filesystem ${action} failed`);
			if (!value || typeof value !== 'object') {
				throw new FsError(`executor filesystem ${action} returned invalid JSON`, 'FS_IO_ERROR');
			}
			return value;
		}
		throw new FsError('executor filesystem capability expired', 'FS_PERMISSION_DENIED');
	}

	async resolve(path, opts) {
		return this.request('resolve', { path, ...(opts?.cwd ? { cwd: opts.cwd } : {}) }, opts?.signal);
	}

	processPath(target) {
		return String(target.targetKey);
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
			{ path, ...(opts?.cwd ? { cwd: opts.cwd } : {}) },
			signal
		)).info ?? undefined;
	}

	async readText(target, signal) {
		return (await this.request('readText', { target: this.processPath(target) }, signal)).content;
	}

	async streamText(target, signal) {
		const content = await this.readText(target, signal);
		return (async function* () { yield content; })();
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
