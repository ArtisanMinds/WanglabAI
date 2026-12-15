import { createHmac } from 'node:crypto';
import { Duplex, PassThrough, Writable } from 'node:stream';
import { posix } from 'node:path';
import { executionSpec } from './wanglab-executor-workspace.mjs';
import z from '@deepseek-ai/schemastery';
import { SubprocessRuntime } from '@deepseek-ai/dsh-subprocess';
import { executorRunId } from './wanglab-executor-attachments.mjs';

const RUN_PROVIDER_PREFIX = 'wanglab-run-';
const ROUTE_REFRESH_SKEW_SECONDS = 15;
const EXECUTOR_LANDLOCK = '/usr/local/bin/landlock-run';
const EXECUTOR_RIPGREP = '/usr/local/bin/rg';

export const name = 'wanglab-executor-subprocess';

export const Config = z.object({
	gatewayURL: z.string().default(
		process.env.AGENT_HARNESS_GATEWAY_URL ?? 'http://webui:8080'
	)
});

function internalRuntimeToken() {
	const secret = process.env.AGENT_RUNTIME_SECRET;
	if (!secret) {
		throw new Error('wanglab-executor-subprocess: AGENT_RUNTIME_SECRET is required');
	}
	return createHmac('sha256', secret)
		.update('wanglab-agent-runtime-v1')
		.digest('hex');
}

function initiatingRun(ctx) {
	const agent = ctx.get('agents')?.currentInitiator();
	const provider =
		agent?.model?.current()?.provider ??
		agent?.session?.requestContext?.()?.provider ??
		agent?.session?.requestHeader?.()?.config?.provider ??
		agent?.options?.provider;
	if (typeof provider !== 'string' || !provider.startsWith(RUN_PROVIDER_PREFIX)) {
		throw new Error('wanglab-executor-subprocess: no active Wanglab AgentRun route');
	}
	const runId = executorRunId(provider);
	if (!runId) throw new Error('wanglab-executor-subprocess: AgentRun route is empty');
	const mode = ctx.get('sandboxPolicy')?.resolve({ session: agent?.session }).mode ?? 'workspace-write';
	return { runId, mode };
}

function errorDetail(payload, fallback) {
	if (typeof payload?.detail === 'string') return payload.detail;
	if (typeof payload?.detail?.message === 'string') return payload.detail.message;
	return fallback;
}

function routeContains(route, path) {
	if (typeof route?.cwd !== 'string' || typeof path !== 'string') return false;
	if (!posix.isAbsolute(path) || path.includes('\0') || path.includes('\\') || path.split('/').includes('..')) return false;
	const relative = posix.relative(route.cwd, path);
	return relative === '' || (relative !== '..' && !relative.startsWith('../') && !posix.isAbsolute(relative));
}

class ExecutorRouter {
	constructor(gatewayURL) {
		this.gatewayURL = gatewayURL;
		this.routes = new Map();
	}

	async route(run, refresh = false, persistentTerminal = false, targetPath) {
		const prefix = `${run.runId}:${run.mode}:${persistentTerminal ? 'terminal' : 'run'}:`;
		const key = `${prefix}${targetPath === undefined ? 'default' : `target:${targetPath}`}`;
		const current = this.routes.get(key);
		const now = Math.floor(Date.now() / 1000);
		if (!refresh && current?.value?.expires_at > now + ROUTE_REFRESH_SKEW_SECONDS) {
			return current.value;
		}
		if (!refresh && current?.pending) return current.pending;
		if (targetPath !== undefined && !refresh) {
			const original = await this.route(run, false, persistentTerminal);
			if (routeContains(original, targetPath)) return original;
			for (const [cachedKey, cached] of this.routes) {
				if (cachedKey.startsWith(prefix) && cached.value?.expires_at > now + ROUTE_REFRESH_SKEW_SECONDS
					&& routeContains(cached.value, targetPath)) return cached.value;
			}
			const discovery = this.routes.get(`${prefix}discover`)?.pending;
			if (discovery) {
				await discovery.catch(() => {});
				return this.route(run, false, persistentTerminal, targetPath);
			}
		}
		const pending = this.fetchRoute(run, persistentTerminal, targetPath);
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

	async fetchRoute({ runId, mode }, persistentTerminal, targetPath) {
		const response = await fetch(
			new URL('/internal/v1/executor/route', this.gatewayURL),
			{
				method: 'POST',
				headers: {
					authorization: `Bearer ${internalRuntimeToken()}`,
					'content-type': 'application/json'
				},
				body: JSON.stringify({ run_id: runId, persistent_terminal: persistentTerminal, sandbox_mode: mode,
					...(targetPath === undefined ? {} : { target_path: targetPath }) })
			}
		);
		const payload = await response.json().catch(() => undefined);
		if (!response.ok || typeof payload?.url !== 'string' || typeof payload?.token !== 'string') {
			throw new Error(
				`executor route failed: ${errorDetail(payload, `HTTP ${response.status}`)}`
			);
		}
		return payload;
	}

	async request(run, path, { method = 'POST', body, signal, persistentTerminal = false, targetPath } = {}) {
		for (let attempt = 0; attempt < 2; attempt++) {
			const route = await this.route(run, attempt > 0, persistentTerminal, targetPath);
			const response = await fetch(new URL(path, route.url), {
				method,
				headers: {
					authorization: `Bearer ${route.token}`,
					...(body === undefined ? {} : { 'content-type': 'application/json' })
				},
				...(body === undefined ? {} : { body: JSON.stringify(body) }),
				signal
			});
			const payload = await response.json().catch(() => undefined);
			if (response.status === 401 && attempt === 0) continue;
			if (!response.ok) {
				throw new Error(errorDetail(payload, `executor request failed with HTTP ${response.status}`));
			}
			return payload;
		}
		throw new Error('executor capability expired');
	}
}

class RemoteOutputReader {
	constructor(maxBytes) {
		this.maxBytes = maxBytes;
		this.data = Buffer.alloc(0);
		this.baseOffset = 0;
		this.totalBytes = 0;
		this.spillPath = undefined;
	}

	push(frame) {
		const chunk = Buffer.from(frame.data ?? '', 'base64');
		const start = Number(frame.start_offset ?? 0);
		const next = Number(frame.next_offset ?? start + chunk.length);
		if (frame.lossy === true || start > this.totalBytes || start < this.baseOffset) {
			this.data = chunk;
			this.baseOffset = start;
		} else {
			const overlap = Math.max(0, this.totalBytes - start);
			this.data = Buffer.concat([this.data, chunk.subarray(overlap)]);
		}
		this.totalBytes = next;
		if (this.data.length > this.maxBytes) {
			const overflow = this.data.length - this.maxBytes;
			this.data = this.data.subarray(overflow);
			this.baseOffset += overflow;
		}
		if (typeof frame.spill_path === 'string') this.spillPath = frame.spill_path;
	}

	readFrom(fromByte) {
		const lossy = fromByte < this.baseOffset;
		const index = lossy ? 0 : Math.max(0, fromByte - this.baseOffset);
		return {
			text: this.data.subarray(index).toString('utf8'),
			nextOffset: this.totalBytes,
			lossy,
			...(this.spillPath === undefined ? {} : { spillPath: this.spillPath })
		};
	}
}

class DeferredInput extends Writable {
	constructor(handle, channel) {
		super({ decodeStrings: false });
		this.handle = handle;
		this.channel = channel;
	}

	_write(chunk, _encoding, callback) {
		const data = this.channel === 'control' ? Buffer.from(chunk).toString('base64')
			: Buffer.isBuffer(chunk) ? chunk.toString('utf8') : String(chunk);
		this.handle.sendInput(data, false, this.channel)
			.then(() => callback(), callback);
	}

	_final(callback) {
		this.handle.sendInput('', true, this.channel).then(() => callback(), callback);
	}

	_destroy(error, callback) {
		if (this.channel !== 'control' || this.handle.settled || this.writableFinished) { callback(error); return; }
		this.handle.sendInput('', true, this.channel).then(() => callback(error), failure => callback(error ?? failure));
	}
}

function outputMode(mode) {
	if (typeof mode === 'string') return mode;
	return {
		maxBytes: mode.maxBytes,
		...(mode.spill === undefined ? {} : { spill: { maxBytes: mode.spill.maxBytes } })
	};
}

function executorArgv(argv) {
	const values = [...argv];
	const executable = values[0]?.split('/').at(-1);
	if (executable === 'landlock-run') values[0] = EXECUTOR_LANDLOCK;
	if (executable === 'rg') values[0] = EXECUTOR_RIPGREP;
	return values;
}

class RemoteProcessHandle {
	constructor(router, runContext, spec) {
		this.router = router;
		this.runContext = runContext;
		this.spec = spec;
		this.remoteId = undefined;
		this.remotePid = -1;
		this.terminateRequested = false;
		this.stdoutOffset = 0;
		this.stderrOffset = 0;
		this.controlOffset = 0;
		this.settled = false;
		this.stdoutReader = typeof spec.stdio.stdout === 'object'
			? new RemoteOutputReader(spec.stdio.stdout.maxBytes)
			: undefined;
		this.stderrReader = typeof spec.stdio.stderr === 'object'
			? new RemoteOutputReader(spec.stdio.stderr.maxBytes)
			: undefined;
		this.stdout = spec.stdio.stdout === 'pipe' ? new PassThrough() : undefined;
		this.stderr = spec.stdio.stderr === 'pipe' ? new PassThrough() : undefined;
		this.collected = {
			...(this.stdoutReader ? { stdout: this.stdoutReader } : {}),
			...(this.stderrReader ? { stderr: this.stderrReader } : {})
		};
		this.stdin = spec.stdio.stdin === 'pipe' ? new DeferredInput(this) : undefined;
		this.toControl = spec.stdio.control === 'pipe' ? new DeferredInput(this, 'control') : undefined;
		this.fromControl = spec.stdio.control === 'pipe' ? new PassThrough() : undefined;
		this.control = this.toControl === undefined ? undefined
			: Duplex.from({ writable: this.toControl, readable: this.fromControl });
		// Like subprocess-ssh, allocation can fail before callers attach listeners.
		for (const stream of [this.stdin, this.stdout, this.stderr, this.toControl, this.fromControl, this.control]) stream?.on('error', () => {});
		this.ready = Promise.withResolvers();
		this.ready.promise.catch(() => {});
		const onAbort = () => this.terminate();
		spec.signal?.addEventListener('abort', onAbort, { once: true });
		this.done = this.run().finally(() => {
			this.settled = true;
			spec.signal?.removeEventListener('abort', onAbort);
		});
		this.done.catch(() => {});
		if (spec.signal?.aborted) this.terminate();
	}

	get pid() {
		return this.remotePid;
	}

	async run() {
		try {
			this.spec = executionSpec(this.spec, await this.router.route(this.runContext));
			const created = await this.router.request(this.runContext, '/executor/v1/processes', {
				body: {
					argv: executorArgv(this.spec.argv),
					cwd: this.spec.cwd,
					env: this.spec.env,
					graceMs: this.spec.graceMs,
					stdio: {
						stdin: this.spec.stdio.stdin,
						stdout: outputMode(this.spec.stdio.stdout),
						stderr: outputMode(this.spec.stdio.stderr),
						...(this.control === undefined ? {} : { control: 'pipe' })
					}
				},
				signal: this.spec.signal,
				targetPath: this.spec.cwd
			});
			this.remoteId = created.id;
			this.remotePid = created.pid;
			this.ready.resolve();
			if (this.terminateRequested) await this.terminateRemote();
			for (;;) {
				const status = await this.router.request(
					this.runContext,
					`/executor/v1/processes/${encodeURIComponent(this.remoteId)}/poll`,
					{ body: {
						stdoutOffset: this.stdoutOffset,
						stderrOffset: this.stderrOffset,
						...(this.control === undefined ? {} : { controlOffset: this.controlOffset }),
						waitMs: 250
					}, targetPath: this.spec.cwd }
				);
				this.consume('stdout', status.stdout, this.spec.stdio.stdout);
				this.consume('stderr', status.stderr, this.spec.stdio.stderr);
				if (this.control !== undefined) {
					if (status.control?.lossy) throw new Error('executor control pipe lost output');
					const bytes = Buffer.from(status.control?.data ?? '', 'base64');
					if (bytes.length && !this.fromControl.destroyed) {
						await new Promise((resolve, reject) => {
							const finish = error => {
								this.fromControl.off('close', closed);
								error && !this.fromControl.destroyed ? reject(error) : resolve();
							};
							const closed = () => finish();
							this.fromControl.once('close', closed);
							this.fromControl.write(bytes, finish);
						});
					}
					this.controlOffset = Number(status.control?.next_offset ?? this.controlOffset);
					if (status.control?.eof) this.fromControl.end();
				}
				if (status.outcome) {
					this.settled = true;
					this.stdout?.end();
					this.stderr?.end();
					this.fromControl?.end();
					return {
						exitCode: status.outcome.exit_code ?? null,
						signal: status.outcome.signal ?? null
					};
				}
			}
		} catch (error) {
			this.ready.reject(error);
			this.stdout?.destroy(error);
			this.stderr?.destroy(error);
			this.toControl?.destroy(error);
			this.fromControl?.destroy(error);
			throw error;
		}
	}

	consume(stream, frame, mode) {
		const chunk = Buffer.from(frame?.data ?? '', 'base64');
		if (mode === 'pipe') {
			if (frame?.lossy) throw new Error(`executor ${stream} pipe lost output`);
			if (chunk.length) this[stream].write(chunk);
		} else if (mode === 'inherit') {
			if (chunk.length) process[stream].write(chunk);
		} else {
			this[`${stream}Reader`].push(frame);
		}
		this[`${stream}Offset`] = Number(frame?.next_offset ?? this[`${stream}Offset`]);
	}

	async sendInput(data, close, channel) {
		await this.ready.promise;
		return this.router.request(
			this.runContext,
			`/executor/v1/processes/${encodeURIComponent(this.remoteId)}/input`,
			{ body: { data, close, ...(channel === undefined ? {} : { channel }) }, targetPath: this.spec.cwd }
		);
	}

	terminate() {
		if (this.terminateRequested) return;
		this.terminateRequested = true;
		this.control?.destroy();
		void this.ready.promise.then(() => this.terminateRemote()).catch(() => {});
	}

	async terminateRemote() {
		if (!this.remoteId) return;
		await this.router.request(
			this.runContext,
			`/executor/v1/processes/${encodeURIComponent(this.remoteId)}`,
			{ method: 'DELETE', targetPath: this.spec.cwd }
		);
	}

	async waitForExit(signal) {
		if (signal?.aborted) return false;
		if (!signal) {
			await this.done;
			return true;
		}
		return new Promise((resolve, reject) => {
			const onAbort = () => { cleanup(); resolve(false); };
			const cleanup = () => signal.removeEventListener('abort', onAbort);
			signal.addEventListener('abort', onAbort, { once: true });
			this.done.then(
				() => { cleanup(); resolve(true); },
				(error) => { cleanup(); reject(error); }
			);
		});
	}
}

class RemoteTerminalHandle {
	constructor(router, runContext, spec, created) {
		this.router = router;
		this.runContext = runContext;
		this.spec = spec;
		this.remoteId = created.id;
		this.pid = created.pid;
		this.output = new PassThrough();
		this.offset = 0;
		this.closing = false;
		this.cleanup = undefined;
		this.inflight = new Set();
		this.outcome = Promise.withResolvers();
		this.done = this.outcome.promise;
		this.done.catch(() => {});
		this.polling = this.poll();
		this.polling.catch(() => {});
	}

	static async create(router, runContext, spec) {
		spec = executionSpec(spec, await router.route(runContext, false, true));
		const created = await router.request(runContext, '/executor/v1/terminals', {
			body: {
					argv: executorArgv(spec.argv),
				cwd: spec.cwd,
				env: spec.env,
				rows: spec.rows,
				cols: spec.cols,
				terminalType: spec.terminalType,
				shellActivity: spec.shellActivity,
				graceMs: spec.graceMs
			},
			signal: spec.signal,
			persistentTerminal: true,
			targetPath: spec.cwd
		});
		if (typeof created?.id !== 'string' || !Number.isSafeInteger(created?.pid)) {
			throw new Error('executor terminal returned an invalid allocation');
		}
		return new RemoteTerminalHandle(router, runContext, spec, created);
	}

	tracked(promise) {
		this.inflight.add(promise);
		void promise.finally(() => this.inflight.delete(promise)).catch(() => {});
		return promise;
	}

	async poll() {
		try {
			for (;;) {
				const status = await this.tracked(this.router.request(
					this.runContext,
					`/executor/v1/terminals/${encodeURIComponent(this.remoteId)}/poll`,
					{ body: { offset: this.offset, waitMs: 250 }, persistentTerminal: true, targetPath: this.spec.cwd }
				));
				const frame = status?.output;
				if (frame?.lossy) throw new Error('executor terminal transport lost output');
				const chunk = Buffer.from(frame?.data ?? '', 'base64');
				if (chunk.length) this.output.write(chunk);
				this.offset = Number(frame?.next_offset ?? this.offset);
				if (status?.outcome) {
					this.output.end();
					this.outcome.resolve({
						exitCode: status.outcome.exit_code ?? null,
						signal: status.outcome.signal ?? null
					});
					return;
				}
			}
		} catch (error) {
			this.output.destroy(error);
			this.outcome.reject(error);
			throw error;
		}
	}

	async write(data) {
		if (this.closing) throw new Error('executor terminal is closing');
		await this.tracked(this.router.request(
			this.runContext,
			`/executor/v1/terminals/${encodeURIComponent(this.remoteId)}/input`,
			{ body: { data }, persistentTerminal: true, targetPath: this.spec.cwd }
		));
	}

	async inspectForeground() {
		if (this.closing) return undefined;
		const value = await this.tracked(this.router.request(
			this.runContext,
			`/executor/v1/terminals/${encodeURIComponent(this.remoteId)}/foreground`,
			{ body: {}, persistentTerminal: true, targetPath: this.spec.cwd }
		));
		const foreground = value?.foreground;
		if (!foreground || !Number.isSafeInteger(foreground.process_group_id)) return undefined;
		return {
			processGroupId: foreground.process_group_id,
			inputWaiting: foreground.input_waiting === true
		};
	}

	async resize(cols, rows) {
		if (this.closing) throw new Error('executor terminal is closing');
		await this.tracked(this.router.request(
			this.runContext,
			`/executor/v1/terminals/${encodeURIComponent(this.remoteId)}/resize`,
			{ body: { cols, rows }, persistentTerminal: true, targetPath: this.spec.cwd }
		));
	}

	async inspectActivity() {
		if (this.closing) throw new Error('executor terminal is closing');
		return this.tracked(this.router.request(
			this.runContext,
			`/executor/v1/terminals/${encodeURIComponent(this.remoteId)}/activity`,
			{ body: {}, persistentTerminal: true, targetPath: this.spec.cwd }
		));
	}

	async signalForeground(signal) {
		if (this.closing) throw new Error('executor terminal is closing');
		const value = await this.tracked(this.router.request(
			this.runContext,
			`/executor/v1/terminals/${encodeURIComponent(this.remoteId)}/signal`,
			{ body: { signal }, persistentTerminal: true, targetPath: this.spec.cwd }
		));
		if (!Number.isSafeInteger(value?.process_group_id)) {
			throw new Error('executor terminal returned an invalid foreground process group');
		}
		return value.process_group_id;
	}

	terminate() {
		if (this.cleanup) return this.cleanup;
		this.closing = true;
		this.cleanup = (async () => {
			await Promise.allSettled([...this.inflight]);
			await this.router.request(
				this.runContext,
				`/executor/v1/terminals/${encodeURIComponent(this.remoteId)}`,
				{ method: 'DELETE', persistentTerminal: true, targetPath: this.spec.cwd }
			);
			await this.polling;
			await Promise.allSettled([...this.inflight]);
		})();
		return this.cleanup;
	}
}

export class WanglabExecutorSubprocessRuntime extends SubprocessRuntime {
	static Config = Config;

	constructor(ctx, config) {
		super(ctx);
		this.router = new ExecutorRouter(config.gatewayURL);
		this.live = new Set();
		ctx.effect(() => async () => {
			const handles = [...this.live];
			const terminations = handles.map(handle => Promise.resolve(handle.terminate()));
			await Promise.allSettled([...terminations, ...handles.map(handle => handle.done)]);
		}, 'wanglab executor subprocess teardown');
	}

	async resolveExecutable(command, env, signal) {
		const runContext = initiatingRun(this.ctx);
		const value = await this.router.request(runContext, '/executor/v1/executable', {
			body: { command, env },
			signal
		});
		return value.path;
	}

	async terminalEnvironment(signal) {
		return this.router.request(initiatingRun(this.ctx), '/executor/v1/terminal-environment', { signal });
	}

	spawn(spec) {
		const handle = new RemoteProcessHandle(this.router, initiatingRun(this.ctx), spec);
		this.live.add(handle);
		void handle.done.finally(() => this.live.delete(handle)).catch(() => {});
		return handle;
	}

	async spawnTerminal(spec) {
		const handle = await RemoteTerminalHandle.create(
			this.router,
			initiatingRun(this.ctx),
			spec
		);
		this.live.add(handle);
		const release = async () => {
			try {
				await handle.terminate();
			} finally {
				this.live.delete(handle);
			}
		};
		void handle.done.then(release, release).catch(() => {});
		return handle;
	}
}

export default WanglabExecutorSubprocessRuntime;
