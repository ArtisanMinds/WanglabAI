import { AsyncLocalStorage } from 'node:async_hooks';
import { posix } from 'node:path';
import { FsError } from '@deepseek-ai/dsh-fs';

const RUN_PROVIDER_PREFIX = 'wanglab-run-';
// These model routes share the parent AgentRun's executor and workspace.
const CHILD_PROVIDER_SUFFIXES = ['-flash', '-gpt-6.1-sol', '-claude-sonnet-5-5'];
const ROUTE_BATCH_SIZE = 64;
const MAX_ROUTE_CACHES = 64;
const MAX_CACHED_FILES = 256;

export function executorRunId(provider) {
	if (typeof provider !== 'string' || !provider.startsWith(RUN_PROVIDER_PREFIX)) return undefined;
	const value = provider.slice(RUN_PROVIDER_PREFIX.length);
	const suffix = CHILD_PROVIDER_SUFFIXES.find(suffix => value.endsWith(suffix));
	return (suffix ? value.slice(0, -suffix.length) : value) || undefined;
}

function refKey(ref) {
	return JSON.stringify([ref.attachmentId, ref.name, ref.bytes]);
}

function fileRefs(messages) {
	const unique = new Map();
	for (const message of messages) {
		for (const block of message.content) {
			if (block.type === 'file') unique.set(refKey(block.attachment), block.attachment);
		}
	}
	return [...unique.values()];
}

function absolutePath(path) {
	return typeof path === 'string' && posix.isAbsolute(path) && posix.normalize(path) === path
		&& !path.includes('\0') && !path.includes('\\') && !path.split('/').includes('..');
}

function trustedPath(row) {
	if (!absolutePath(row.path) || !absolutePath(row.root) || row.root === '/') return false;
	const relative = posix.relative(row.root, row.path);
	return relative !== '' && relative !== '..' && !relative.startsWith('../') && !posix.isAbsolute(relative);
}

function validatedRows(rows, refs) {
	if (!Array.isArray(rows)) throw new FsError('Executor returned invalid attachment bindings.', 'FS_IO_ERROR');
	const requested = new Set(refs.map(refKey));
	const found = new Map();
	for (const row of rows) {
		if (row === null || typeof row !== 'object' || !requested.has(refKey(row))
			|| found.has(refKey(row)) || !trustedPath(row)) {
			throw new FsError('Executor returned invalid attachment bindings.', 'FS_IO_ERROR');
		}
		found.set(refKey(row), row);
	}
	return found;
}

/** Prefetch the authenticated Executor's file bindings before DSH projects handles. */
export class ExecutorAttachmentPaths {
	constructor(ctx, fetchRoute, verifyPaths) {
		this.ctx = ctx;
		this.fetchRoute = fetchRoute;
		this.verifyPaths = verifyPaths;
		this.routes = new Map();
		this.requests = new AsyncLocalStorage();
		ctx.on('llm/stream', (options, next) => {
			const refs = fileRefs(options.messages);
			const runId = executorRunId(options.provider);
			if (refs.length === 0 || runId === undefined) return next();
			return this.stream(options, next, runId, refs);
		});
		ctx.effect(() => () => {
			for (const route of this.routes.values()) route.pending?.controller.abort();
			this.routes.clear();
		}, 'WangH attachment route lookups');
	}

	path(hostPath) {
		return this.requests.getStore()?.get(hostPath);
	}

	reference(runId, mode, path) {
		const cache = this.routes.get(`${runId}:${mode}`);
		if (cache === undefined || cache.expiresAt <= Date.now() / 1000) return undefined;
		for (const row of cache.files.values()) {
			if (row?.path === path) {
				const { attachmentId, name, bytes } = row;
				return { attachmentId, name, bytes };
			}
		}
		return undefined;
	}

	async *stream(options, next, runId, refs) {
		const session = this.ctx.get('agents')?.currentInitiator()?.session;
		const mode = this.ctx.get('sandboxPolicy')?.resolve({ session }).mode ?? 'workspace-write';
		const paths = await this.prepare(runId, mode, refs, options.signal);
		const iterator = this.requests.run(paths, () => next()[Symbol.asyncIterator]());
		try {
			while (true) {
				const item = await this.requests.run(paths, () => iterator.next());
				if (item.done) return item.value;
				yield item.value;
			}
		} finally {
			if (iterator.return !== undefined) await this.requests.run(paths, () => iterator.return());
		}
	}

	cache(runId, mode) {
		const now = Date.now() / 1000;
		for (const [key, value] of this.routes) {
			if (value.pending === undefined && value.expiresAt <= now) this.routes.delete(key);
		}
		const key = `${runId}:${mode}`;
		let value = this.routes.get(key);
		if (value === undefined) {
			for (const [oldKey, oldValue] of this.routes) {
				if (this.routes.size < MAX_ROUTE_CACHES) break;
				if (oldValue.pending === undefined) this.routes.delete(oldKey);
			}
			value = { files: new Map(), expiresAt: 0 };
			this.routes.set(key, value);
		}
		return value;
	}

	async prepare(runId, mode, refs, signal) {
		signal?.throwIfAborted();
		const store = this.ctx.get('attachments');
		const paths = new Map();
		if (store === undefined) return paths;
		const hosts = new Map();
		for (const ref of refs) {
			let host;
			try { host = store.fileHostPath(ref); }
			catch { continue; } // Keep DSH's no-path projection for malformed historical references.
			if (host !== undefined) hosts.set(refKey(ref), host);
		}
		refs = refs.filter(ref => hosts.has(refKey(ref)));
		if (refs.length === 0) return paths;
		const cache = this.cache(runId, mode);
		const resolved = new Map();
		if (cache.pending !== undefined) {
			const loaded = await this.wait(cache, cache.pending, signal);
			for (const ref of refs) if (loaded.has(refKey(ref))) resolved.set(refKey(ref), loaded.get(refKey(ref)));
		}
		for (const ref of refs) {
			const key = refKey(ref);
			if (!resolved.has(key) && cache.files.has(key)) resolved.set(key, cache.files.get(key));
		}
		const missing = refs.filter(ref => !resolved.has(refKey(ref)));
		if (missing.length > 0) {
			const pending = { controller: new AbortController(), waiters: 0 };
			pending.promise = this.load(runId, mode, missing, cache, pending).finally(() => {
				if (cache.pending === pending) delete cache.pending;
			});
			cache.pending = pending;
			const loaded = await this.wait(cache, pending, signal);
			for (const [key, path] of loaded) resolved.set(key, path);
		}
		const candidates = [...resolved.values()].filter(row => row !== undefined);
		const verified = this.verifyPaths === undefined || candidates.length === 0 ? candidates
			: await this.verifyPaths(runId, mode, candidates, signal);
		signal?.throwIfAborted();
		for (const [key, row] of validatedRows(verified, candidates)) {
			paths.set(hosts.get(key), row.path);
		}
		return paths;
	}

	async wait(cache, pending, signal) {
		signal?.throwIfAborted();
		pending.waiters++;
		let abort;
		const cancelled = new Promise((_, reject) => {
			abort = () => reject(signal.reason ?? new FsError('Attachment binding lookup was cancelled.', 'FS_ABORTED'));
			signal?.addEventListener('abort', abort, { once: true });
		});
		try {
			return await Promise.race([pending.promise, cancelled]);
		} finally {
			signal?.removeEventListener('abort', abort);
			pending.waiters--;
			if (pending.waiters === 0) {
				pending.controller.abort();
				if (cache.pending === pending) delete cache.pending;
			}
		}
	}

	async load(runId, mode, refs, cache, pending) {
		const signal = pending.controller.signal;
		const loaded = new Map();
		for (let offset = 0; offset < refs.length; offset += ROUTE_BATCH_SIZE) {
			const batch = refs.slice(offset, offset + ROUTE_BATCH_SIZE);
			const response = await this.fetchRoute(runId, mode, batch, signal);
			signal.throwIfAborted();
			if (cache.pending !== pending) throw new FsError('Attachment binding lookup is no longer active.', 'FS_ABORTED');
			if (!Array.isArray(response.attachment_paths) || !Number.isFinite(response.expires_at)
				|| response.expires_at <= Date.now() / 1000) {
				throw new FsError('Executor returned invalid attachment bindings.', 'FS_IO_ERROR');
			}
			const found = validatedRows(response.attachment_paths, batch);
			cache.expiresAt = response.expires_at;
			for (const ref of batch) {
				const key = refKey(ref);
				const row = found.get(key);
				loaded.set(key, row);
				cache.files.set(key, row);
			}
			while (cache.files.size > MAX_CACHED_FILES) cache.files.delete(cache.files.keys().next().value);
		}
		return loaded;
	}
}
