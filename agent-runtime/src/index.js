import { createHmac, randomUUID } from 'node:crypto';
import { hostname } from 'node:os';
import process from 'node:process';

import { createClient } from 'redis';

const redisUrl =
	process.env.AGENT_REDIS_URL || process.env.REDIS_URL || process.env.WEBSOCKET_REDIS_URL;
const keyPrefix =
	process.env.AGENT_QUEUE_PREFIX || `${process.env.REDIS_KEY_PREFIX || 'open-webui'}:agent-runtime`;
const queueKey = `${keyPrefix}:queue`;
const processingKey = `${keyPrefix}:processing`;
const recoveryLockKey = `${keyPrefix}:recovery-lock`;
const internalUrl = (
	process.env.AGENT_RUNTIME_INTERNAL_URL || 'http://127.0.0.1:8080/internal/v1'
).replace(/\/$/, '');
const secret =
	process.env.AGENT_RUNTIME_SECRET || process.env.WEBUI_SECRET_KEY || 'wanglab-agent-runtime-local';

function finiteNumber(name, fallback, { min = -Infinity, max = Infinity } = {}) {
	const parsed = Number(process.env[name]);
	const value = Number.isFinite(parsed) ? parsed : fallback;
	return Math.min(max, Math.max(min, value));
}

function finiteInteger(name, fallback, { min = 1, max = Number.MAX_SAFE_INTEGER } = {}) {
	return Math.trunc(finiteNumber(name, fallback, { min, max }));
}

const leaseMs = finiteInteger('AGENT_RUNTIME_LEASE_MS', 90_000, {
	min: 15_000,
	max: 600_000
});
const heartbeatMs = finiteInteger('AGENT_RUNTIME_HEARTBEAT_MS', 20_000, {
	min: 5_000,
	max: Math.max(5_000, Math.floor(leaseMs / 2))
});
const userCpu = finiteNumber('AGENT_USER_CPU_CORES', 4, { min: 0.1, max: 1024 });
const userMemory = finiteInteger('AGENT_USER_MEMORY_BYTES', 4 * 1024 ** 3, {
	min: 1,
	max: Number.MAX_SAFE_INTEGER
});
const sharedCpu = finiteNumber('AGENT_SHARED_CPU_CORES', 8, {
	min: userCpu,
	max: 4096
});
const sharedMemory = finiteInteger('AGENT_SHARED_MEMORY_BYTES', 16 * 1024 ** 3, {
	min: userMemory,
	max: Number.MAX_SAFE_INTEGER
});
const resourceConcurrency = Math.max(
	1,
	Math.min(256, Math.floor(sharedCpu / userCpu), Math.floor(sharedMemory / userMemory))
);
const concurrency = finiteInteger('AGENT_RUNTIME_CONCURRENCY', resourceConcurrency, {
	min: 1,
	max: resourceConcurrency
});
const workerBase = `${hostname()}:${process.pid}:${randomUUID()}`;

if (!redisUrl) {
	throw new Error('AGENT_REDIS_URL, REDIS_URL, or WEBSOCKET_REDIS_URL is required');
}

const token = createHmac('sha256', secret).update('wanglab-agent-runtime-v1').digest('hex');
const redis = createClient({ url: redisUrl });
redis.on('error', (error) => console.error('[agent-runtime] Redis error', error));

let stopping = false;
const controllers = new Map();
const blockingClients = new Set();

function headers() {
	return {
		Authorization: `Bearer ${token}`,
		'Content-Type': 'application/json'
	};
}

async function api(path, options = {}) {
	const { timeoutMs = 30_000, ...fetchOptions } = options;
	const timeoutSignal = timeoutMs > 0 ? AbortSignal.timeout(timeoutMs) : null;
	const signal =
		fetchOptions.signal && timeoutSignal
			? AbortSignal.any([fetchOptions.signal, timeoutSignal])
			: fetchOptions.signal || timeoutSignal || undefined;
	const response = await fetch(`${internalUrl}${path}`, {
		...fetchOptions,
		signal,
		headers: { ...headers(), ...(fetchOptions.headers || {}) }
	});
	const text = await response.text();
	let body = null;
	if (text) {
		try {
			body = JSON.parse(text);
		} catch {
			body = text;
		}
	}
	if (!response.ok) {
		const error = new Error(`Internal API ${response.status}: ${text.slice(0, 500)}`);
		error.status = response.status;
		error.body = body;
		throw error;
	}
	return body;
}

async function waitForBackend() {
	let delay = 250;
	while (!stopping) {
		try {
			await api('/health');
			return;
		} catch {
			await new Promise((resolve) => setTimeout(resolve, delay));
			delay = Math.min(delay * 2, 5_000);
		}
	}
}

async function requeue(raw) {
	const transaction = redis.multi();
	transaction.lRem(processingKey, 1, raw);
	transaction.lPush(queueKey, raw);
	await transaction.exec();
}

async function acknowledge(raw) {
	await redis.lRem(processingKey, 1, raw);
}

async function resolveClaimConflict(raw, runId) {
	try {
		const run = await api(`/runs/${encodeURIComponent(runId)}`);
		if (['completed', 'failed', 'cancelled'].includes(run.status)) {
			await acknowledge(raw);
			return;
		}
		if (['leased', 'running', 'cancelling'].includes(run.status)) {
			// A duplicate queue item lost the claim to the legitimate worker.
			await acknowledge(raw);
			return;
		}
	} catch (error) {
		if (error.status === 404) {
			await acknowledge(raw);
			return;
		}
	}
	await new Promise((resolve) => setTimeout(resolve, 2_000));
	await requeue(raw);
}

function parseQueueItem(raw) {
	try {
		const item = JSON.parse(raw);
		return item?.version === 1 && typeof item.run_id === 'string' ? item : null;
	} catch {
		return null;
	}
}

async function reclaimProcessing(recoveredRunIds = [], queueState = null) {
	let queuedRunIds;
	let processingRunIds;
	if (queueState) {
		({ queuedRunIds, processingRunIds } = queueState);
	} else {
		const [queuedItems, processingItems] = await Promise.all([
			redis.lRange(queueKey, 0, -1),
			redis.lRange(processingKey, 0, -1)
		]);
		queuedRunIds = new Set(queuedItems.map((raw) => parseQueueItem(raw)?.run_id).filter(Boolean));
		processingRunIds = new Set(
			processingItems.map((raw) => parseQueueItem(raw)?.run_id).filter(Boolean)
		);
		const handled = new Set();
		for (const raw of processingItems) {
			const item = parseQueueItem(raw);
			if (!item) {
				await acknowledge(raw);
				continue;
			}
			if (handled.has(item.run_id)) {
				await acknowledge(raw);
				continue;
			}
			handled.add(item.run_id);
			try {
				const run = await api(`/runs/${encodeURIComponent(item.run_id)}`);
				if (run.status === 'queued') {
					await requeue(raw);
					processingRunIds.delete(item.run_id);
					queuedRunIds.add(item.run_id);
				} else if (['completed', 'failed', 'cancelled'].includes(run.status)) {
					await acknowledge(raw);
					processingRunIds.delete(item.run_id);
				}
			} catch (error) {
				if (error.status === 404) {
					await acknowledge(raw);
					processingRunIds.delete(item.run_id);
				}
			}
		}
	}
	const missingRunIds = [...new Set(recoveredRunIds)].filter(
		(runId) => !queuedRunIds.has(runId) && !processingRunIds.has(runId)
	);
	if (missingRunIds.length > 0) {
		await redis.lPush(
			queueKey,
			missingRunIds.map((runId) => JSON.stringify({ version: 1, run_id: runId, attempt: 0 }))
		);
		for (const runId of missingRunIds) queuedRunIds.add(runId);
	}
	return { queuedRunIds, processingRunIds };
}

function waitUntil(ms, signal) {
	if (signal?.aborted) return Promise.resolve();
	return new Promise((resolve) => {
		const timer = setTimeout(done, ms);
		function done() {
			signal?.removeEventListener('abort', done);
			clearTimeout(timer);
			resolve();
		}
		signal?.addEventListener('abort', done, { once: true });
	});
}

async function heartbeat(runId, workerId, leaseGeneration, controller) {
	while (!stopping && !controller.signal.aborted) {
		await waitUntil(heartbeatMs, controller.signal);
		if (stopping || controller.signal.aborted) return;
		try {
			const result = await api(`/runs/${encodeURIComponent(runId)}/heartbeat`, {
				method: 'POST',
				body: JSON.stringify({
					worker_id: workerId,
					lease_generation: leaseGeneration,
					lease_ms: leaseMs
				})
			});
			if (result?.cancel_requested) controller.abort(new Error('Run cancelled'));
		} catch (error) {
			console.error(`[agent-runtime] heartbeat failed for ${runId}`, error.message);
			controller.abort(error);
			return;
		}
	}
}

async function execute(raw, slot) {
	let item;
	try {
		item = JSON.parse(raw);
	} catch {
		await acknowledge(raw);
		return;
	}
	if (item?.version !== 1 || typeof item.run_id !== 'string') {
		await acknowledge(raw);
		return;
	}

	const runId = item.run_id;
	const workerId = `${workerBase}:${slot}`;
	let claim;
	try {
		claim = await api(`/runs/${encodeURIComponent(runId)}/claim`, {
			method: 'POST',
			body: JSON.stringify({ worker_id: workerId, lease_ms: leaseMs })
		});
	} catch (error) {
		if (error.status === 409) {
			await resolveClaimConflict(raw, runId);
		} else if (error.status === 404) {
			await acknowledge(raw);
		}
		return;
	}
	const leaseGeneration = Number(claim?.lease_generation);
	if (!Number.isSafeInteger(leaseGeneration) || leaseGeneration < 1) {
		console.error(`[agent-runtime] invalid lease generation for ${runId}`);
		await requeue(raw);
		return;
	}

	const controller = new AbortController();
	controllers.set(runId, controller);
	const heartbeatPromise = heartbeat(runId, workerId, leaseGeneration, controller);
	try {
		await api(`/runs/${encodeURIComponent(runId)}/execute`, {
			method: 'POST',
			body: JSON.stringify({
				worker_id: workerId,
				lease_generation: leaseGeneration,
				lease_ms: leaseMs
			}),
			signal: controller.signal,
			timeoutMs: 0
		});
		await acknowledge(raw);
	} catch (error) {
		if (!controller.signal.aborted) {
			console.error(`[agent-runtime] execution failed for ${runId}`, error.message);
		}
		try {
			const run = await api(`/runs/${encodeURIComponent(runId)}`);
			if (['completed', 'failed', 'cancelled'].includes(run.status)) {
				await acknowledge(raw);
			} else if (run.status === 'queued') {
				await requeue(raw);
			}
		} catch (statusError) {
			if (statusError.status === 404) await acknowledge(raw);
		}
	} finally {
		controller.abort();
		controllers.delete(runId);
		await heartbeatPromise.catch(() => {});
	}
}

async function worker(slot, blockingClient) {
	while (!stopping) {
		try {
			const raw = await blockingClient.sendCommand(['BRPOPLPUSH', queueKey, processingKey, '5']);
			if (raw) await execute(raw, slot);
		} catch (error) {
			if (!stopping) {
				console.error(`[agent-runtime] worker ${slot} failed`, error);
				await new Promise((resolve) => setTimeout(resolve, 1_000));
			}
		}
	}
}

async function recoverLoop() {
	while (!stopping) {
		const lockValue = `${workerBase}:${Date.now()}`;
		try {
			const acquired = await redis.set(recoveryLockKey, lockValue, {
				NX: true,
				PX: 25_000
			});
			if (acquired) {
				try {
					let cursor = null;
					let queueState = null;
					do {
						const recovered = await api('/recover', {
							method: 'POST',
							body: JSON.stringify({ cursor, limit: 200 })
						});
						queueState = await reclaimProcessing(recovered?.run_ids || [], queueState);
						if (!recovered?.has_more) break;
						if (typeof recovered.next_cursor !== 'string' || !recovered.next_cursor) {
							throw new Error('Recovery page did not provide a next cursor');
						}
						cursor = recovered.next_cursor;
					} while (!stopping);
				} finally {
					await redis
						.eval(
							"if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end",
							{ keys: [recoveryLockKey], arguments: [lockValue] }
						)
						.catch(() => {});
				}
			}
		} catch (error) {
			if (!stopping) console.error('[agent-runtime] recovery failed', error.message);
		}
		await new Promise((resolve) => setTimeout(resolve, 30_000));
	}
}

async function shutdown(signal) {
	if (stopping) return;
	stopping = true;
	console.log(`[agent-runtime] received ${signal}, stopping`);
	for (const controller of controllers.values()) controller.abort();
	await Promise.all([...blockingClients].map((client) => client.close().catch(() => {})));
	await redis.close().catch(() => {});
}

process.on('SIGTERM', () => void shutdown('SIGTERM'));
process.on('SIGINT', () => void shutdown('SIGINT'));

await redis.connect();
await waitForBackend();
await reclaimProcessing();
const workerClients = await Promise.all(
	[...Array(concurrency)].map(async (_, index) => {
		const client = createClient({ url: redisUrl });
		client.on('error', (error) =>
			console.error(`[agent-runtime] Redis worker ${index} error`, error)
		);
		await client.connect();
		blockingClients.add(client);
		return client;
	})
);
console.log(`[agent-runtime] ready with ${concurrency} workers`);
await Promise.all([...workerClients.map((client, index) => worker(index, client)), recoverLoop()]);
