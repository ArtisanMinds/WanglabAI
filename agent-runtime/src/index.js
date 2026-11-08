import { createHash, createHmac, randomUUID } from 'node:crypto';
import { hostname } from 'node:os';
import process from 'node:process';

import { createClient } from 'redis';

import { computeResourceConcurrency } from './resources.js';

const redisUrl =
	process.env.AGENT_REDIS_URL || process.env.REDIS_URL || process.env.WEBSOCKET_REDIS_URL;
const keyPrefix =
	process.env.AGENT_QUEUE_PREFIX || `${process.env.REDIS_KEY_PREFIX || 'open-webui'}:agent-runtime`;
const queueKey = `${keyPrefix}:queue`;
const processingKey = `${keyPrefix}:processing`;
const delayedKey = `${keyPrefix}:delayed`;
const recoveryLockKey = `${keyPrefix}:recovery-lock`;
const resourcePoolId = (process.env.AGENT_RESOURCE_POOL_ID || 'default').trim() || 'default';
if (!/^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$/.test(resourcePoolId)) {
	throw new Error(
		'AGENT_RESOURCE_POOL_ID must contain only letters, numbers, dots, dashes, or underscores'
	);
}
const runtimeStatusKey = `${keyPrefix}:resource-pool:${resourcePoolId}:status`;
const resourcePoolHash = createHash('sha256')
	.update(`${keyPrefix}\0${resourcePoolId}`)
	.digest('hex')
	.slice(0, 32);
// The hash tag keeps every key touched by a resource-lease script in one Redis
// Cluster slot while the configured pool ID isolates independent cgroups.
const resourcePoolPrefix = `${keyPrefix}:resource-pool:{${resourcePoolHash}}`;
const runtimeWorkspacesKey = `${resourcePoolPrefix}:workspaces`;
const runtimeRefsPrefix = `${resourcePoolPrefix}:refs:`;
const runtimeRunsKey = `${resourcePoolPrefix}:runs`;
const runtimeRunRefsPrefix = `${resourcePoolPrefix}:run-refs:`;
const runtimeWaitersKey = `${resourcePoolPrefix}:waiters`;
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
const deferBaseMs = finiteInteger('AGENT_RUNTIME_DEFER_BASE_MS', 500, {
	min: 100,
	max: 5_000
});
const deferMaxMs = finiteInteger('AGENT_RUNTIME_DEFER_MAX_MS', 5_000, {
	min: deferBaseMs,
	max: 60_000
});
const userCpu = finiteNumber('AGENT_USER_CPU_CORES', 16, { min: 0.1, max: 1024 });
const userMemory = finiteInteger('AGENT_USER_MEMORY_BYTES', 32 * 1024 ** 3, {
	min: 1,
	max: Number.MAX_SAFE_INTEGER
});
const sharedCpu = finiteNumber('AGENT_SHARED_CPU_CORES', 32, {
	min: userCpu,
	max: 4096
});
const sharedMemory = finiteInteger('AGENT_SHARED_MEMORY_BYTES', 128 * 1024 ** 3, {
	min: userMemory,
	max: Number.MAX_SAFE_INTEGER
});
// A run reserves both a CPU and a memory slice. The pool cannot admit more
// runs than either resource can sustain. With the default 32c/128GiB pool this
// is two 16c/32GiB reservations (CPU-bound), not four based on memory alone.
const resourceConcurrency = computeResourceConcurrency({
	sharedCpu,
	userCpu,
	sharedMemory,
	userMemory
});
const concurrency = finiteInteger('AGENT_RUNTIME_CONCURRENCY', resourceConcurrency, {
	min: 1,
	max: resourceConcurrency
});
// A workspace may borrow every idle run slot. An extra dispatcher below stays
// outside this resource limit so newly competing workspaces can still register
// as waiters while all resource slots are occupied.
const workspaceRunLimit = finiteInteger('AGENT_RUNTIME_MAX_RUNS_PER_WORKSPACE', concurrency, {
	min: 1,
	max: concurrency
});
const dispatcherConcurrency = concurrency + 1;
const slotLeaseMs = finiteInteger(
	'AGENT_RUNTIME_SLOT_LEASE_MS',
	Math.max(leaseMs, heartbeatMs * 3),
	{
		min: Math.max(15_000, heartbeatMs * 2),
		max: 1_200_000
	}
);
const resourceHoldSyncMs = finiteInteger('AGENT_RUNTIME_RESOURCE_HOLD_SYNC_MS', 2_000, {
	min: 500,
	max: Math.max(500, Math.floor(slotLeaseMs / 3))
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
const activeWorkspaceRefs = new Map();
const backgroundWorkspaceRefs = new Map();
const pendingRunResources = new Map();
let backgroundSyncPromise = null;

function runtimePressure(activeWorkspaces, activeRuns, queued, delayed, resourceWaiting) {
	const waiting = Math.max(0, resourceWaiting);
	const memoryReservationRatio =
		sharedMemory > 0 ? (Math.max(0, activeWorkspaces) * userMemory) / sharedMemory : 0;
	let state = 'available';
	if (activeWorkspaces === 0 && activeRuns === 0 && queued === 0 && delayed === 0) state = 'idle';
	else if (waiting > 0) state = 'congested';
	else if (activeWorkspaces >= concurrency || activeRuns >= concurrency) state = 'busy';
	return {
		state,
		active_workspaces: activeWorkspaces,
		active_runs: activeRuns,
		queued,
		delayed,
		resource_waiting: waiting,
		waiting,
		capacity: concurrency,
		// CPU is scheduled competitively by the parent/child cgroups. Without
		// cgroup telemetry, active users cannot be presented as actual CPU usage.
		cpu_demand_ratio: 0,
		memory_reservation_ratio: Number(memoryReservationRatio.toFixed(3)),
		shared_cpu_cores: sharedCpu,
		shared_memory_bytes: sharedMemory,
		user_cpu_limit: userCpu,
		user_memory_limit_bytes: userMemory,
		resource_pool_id: resourcePoolId,
		updated_at: Date.now(),
		runtime_id: workerBase
	};
}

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

function workspaceLease(workspaceId, ref, kind = 'run') {
	const member = createHash('sha256').update(workspaceId).digest('hex');
	return {
		member,
		ref,
		kind,
		refsKey: `${runtimeRefsPrefix}${member}`,
		runRefsKey: `${runtimeRunRefsPrefix}${member}`
	};
}

function resourceWaiterMember(workspaceMember, runId) {
	return `${workspaceMember}:${runId}`;
}

async function acquireWorkspaceLease(lease, { allowOverflow = false, waiterMember = '' } = {}) {
	const now = Date.now();
	const code = Number(
		await redis.eval(
			`redis.call('zremrangebyscore', KEYS[1], '-inf', ARGV[1])
			redis.call('zremrangebyscore', KEYS[2], '-inf', ARGV[1])
			redis.call('zremrangebyscore', KEYS[3], '-inf', ARGV[1])
			redis.call('zremrangebyscore', KEYS[4], '-inf', ARGV[1])
			redis.call('zremrangebyscore', KEYS[5], '-inf', ARGV[1])
			local ref_count = redis.call('zcard', KEYS[2])
			if ref_count == 0 then redis.call('zrem', KEYS[1], ARGV[4]) end
			if ARGV[7] == 'run' then
				if ref_count == 0 and redis.call('zcard', KEYS[1]) >= tonumber(ARGV[2]) then return 1 end
				if redis.call('zcard', KEYS[3]) >= tonumber(ARGV[11]) then return 2 end
				local workspace_runs = redis.call('zcard', KEYS[4])
				if workspace_runs >= tonumber(ARGV[8]) then return 3 end
				local waiters = redis.call('zrange', KEYS[5], 0, -1)
				if workspace_runs >= 1 then
					for _, value in ipairs(waiters) do
						if string.sub(value, 1, 64) ~= ARGV[4] then return 4 end
					end
				end
			elseif ref_count == 0 and ARGV[10] ~= '1' and redis.call('zcard', KEYS[1]) >= tonumber(ARGV[2]) then
				return 1
			end
			redis.call('zadd', KEYS[2], ARGV[3], ARGV[5])
			local latest = redis.call('zrange', KEYS[2], -1, -1, 'withscores')
			redis.call('zadd', KEYS[1], latest[2], ARGV[4])
			redis.call('pexpireat', KEYS[2], tonumber(latest[2]) + tonumber(ARGV[6]))
			if ARGV[7] == 'run' then
				redis.call('zadd', KEYS[3], ARGV[3], ARGV[5])
				redis.call('zadd', KEYS[4], ARGV[3], ARGV[5])
				redis.call('pexpireat', KEYS[4], tonumber(ARGV[3]) + tonumber(ARGV[6]))
			end
			if ARGV[9] ~= '' then redis.call('zrem', KEYS[5], ARGV[9]) end
			return 0`,
			{
				keys: [
					runtimeWorkspacesKey,
					lease.refsKey,
					runtimeRunsKey,
					lease.runRefsKey,
					runtimeWaitersKey
				],
				arguments: [
					String(now),
					String(concurrency),
					String(now + slotLeaseMs),
					lease.member,
					lease.ref,
					String(slotLeaseMs),
					lease.kind,
					String(workspaceRunLimit),
					waiterMember,
					allowOverflow ? '1' : '0',
					String(concurrency)
				]
			}
		)
	);
	return {
		acquired: code === 0,
		reason:
			['admitted', 'workspace-capacity', 'run-capacity', 'workspace-fairness', 'waiter-fairness'][
				code
			] || 'unknown'
	};
}

async function renewWorkspaceLease(lease) {
	const now = Date.now();
	return (
		Number(
			await redis.eval(
				`redis.call('zremrangebyscore', KEYS[1], '-inf', ARGV[1])
				redis.call('zremrangebyscore', KEYS[2], '-inf', ARGV[1])
				redis.call('zremrangebyscore', KEYS[3], '-inf', ARGV[1])
				redis.call('zremrangebyscore', KEYS[4], '-inf', ARGV[1])
				if not redis.call('zscore', KEYS[2], ARGV[4]) then return 0 end
				if ARGV[6] == 'run' and not redis.call('zscore', KEYS[4], ARGV[4]) then return 0 end
				redis.call('zadd', KEYS[2], ARGV[2], ARGV[4])
				local latest = redis.call('zrange', KEYS[2], -1, -1, 'withscores')
				redis.call('zadd', KEYS[1], latest[2], ARGV[3])
				redis.call('pexpireat', KEYS[2], tonumber(latest[2]) + tonumber(ARGV[5]))
				if ARGV[6] == 'run' then
					redis.call('zadd', KEYS[3], ARGV[2], ARGV[4])
					redis.call('zadd', KEYS[4], ARGV[2], ARGV[4])
					redis.call('pexpireat', KEYS[4], tonumber(ARGV[2]) + tonumber(ARGV[5]))
				end
				return 1`,
				{
					keys: [runtimeWorkspacesKey, lease.refsKey, runtimeRunsKey, lease.runRefsKey],
					arguments: [
						String(now),
						String(now + slotLeaseMs),
						lease.member,
						lease.ref,
						String(slotLeaseMs),
						lease.kind
					]
				}
			)
		) === 1
	);
}

async function releaseWorkspaceLease(lease) {
	const now = Date.now();
	await redis.eval(
		`redis.call('zrem', KEYS[2], ARGV[3])
		if ARGV[5] == 'run' then
			redis.call('zrem', KEYS[3], ARGV[3])
			redis.call('zrem', KEYS[4], ARGV[3])
		end
		redis.call('zremrangebyscore', KEYS[2], '-inf', ARGV[1])
		redis.call('zremrangebyscore', KEYS[3], '-inf', ARGV[1])
		redis.call('zremrangebyscore', KEYS[4], '-inf', ARGV[1])
		local ref_count = redis.call('zcard', KEYS[2])
		if ref_count == 0 then
			redis.call('del', KEYS[2])
			redis.call('zrem', KEYS[1], ARGV[2])
			return 0
		end
		local latest = redis.call('zrange', KEYS[2], -1, -1, 'withscores')
		redis.call('zadd', KEYS[1], latest[2], ARGV[2])
		redis.call('pexpireat', KEYS[2], tonumber(latest[2]) + tonumber(ARGV[4]))
		return ref_count`,
		{
			keys: [runtimeWorkspacesKey, lease.refsKey, runtimeRunsKey, lease.runRefsKey],
			arguments: [String(now), lease.member, lease.ref, String(slotLeaseMs), lease.kind]
		}
	);
}

async function resourcePoolCounts() {
	const now = Date.now();
	const counts = await redis.eval(
		`redis.call('zremrangebyscore', KEYS[1], '-inf', ARGV[1])
		redis.call('zremrangebyscore', KEYS[2], '-inf', ARGV[1])
		redis.call('zremrangebyscore', KEYS[3], '-inf', ARGV[1])
		return {redis.call('zcard', KEYS[1]), redis.call('zcard', KEYS[2]), redis.call('zcard', KEYS[3])}`,
		{
			keys: [runtimeWorkspacesKey, runtimeRunsKey, runtimeWaitersKey],
			arguments: [String(now)]
		}
	);
	return {
		activeWorkspaces: Number(counts?.[0] || 0),
		activeRuns: Number(counts?.[1] || 0),
		resourceWaiting: Number(counts?.[2] || 0)
	};
}

async function markResourceWaiting(lease, runId) {
	await redis.eval(
		"if not redis.call('zscore', KEYS[1], ARGV[2]) then return redis.call('zadd', KEYS[1], ARGV[1], ARGV[2]) else return 0 end",
		{
			keys: [runtimeWaitersKey],
			arguments: [
				String(Date.now() + Math.max(slotLeaseMs, 10 * 60_000)),
				resourceWaiterMember(lease.member, runId)
			]
		}
	);
}

async function clearResourceWaiting(item, workspaceMember = item?.workspace_member) {
	if (!workspaceMember || typeof item?.run_id !== 'string') return;
	await redis.zRem(runtimeWaitersKey, resourceWaiterMember(workspaceMember, item.run_id));
}

async function releaseTrackedLease(lease) {
	await releaseWorkspaceLease(lease);
	activeWorkspaceRefs.delete(lease.ref);
}

async function fetchProviderJobResourceHolds() {
	const holds = new Map();
	let cursor = '';
	for (let page = 0; page < 10_000; page += 1) {
		const search = new URLSearchParams({ limit: '500' });
		if (cursor) search.set('cursor', cursor);
		const response = await api(`/resource-holds?${search.toString()}`);
		if (!response || !Array.isArray(response.items)) {
			throw new Error('Resource-hold snapshot is malformed');
		}
		for (const item of response.items) {
			if (
				typeof item?.hold_id !== 'string' ||
				!item.hold_id ||
				typeof item?.run_id !== 'string' ||
				!item.run_id ||
				typeof item?.workspace_id !== 'string' ||
				!item.workspace_id
			) {
				throw new Error('Resource-hold snapshot contains an invalid item');
			}
			holds.set(item.hold_id, item);
		}
		if (!response.has_more) return holds;
		if (
			typeof response.next_cursor !== 'string' ||
			!response.next_cursor ||
			response.next_cursor === cursor
		) {
			throw new Error('Resource-hold snapshot did not advance its cursor');
		}
		cursor = response.next_cursor;
	}
	throw new Error('Resource-hold snapshot exceeded the page limit');
}

async function ensureBackgroundLease(lease) {
	if (await renewWorkspaceLease(lease)) return;
	const admission = await acquireWorkspaceLease(lease, { allowOverflow: true });
	if (!admission.acquired) {
		throw new Error(`Background resource hold was rejected: ${admission.reason}`);
	}
	activeWorkspaceRefs.set(lease.ref, lease);
}

async function performBackgroundResourceSync() {
	for (const lease of backgroundWorkspaceRefs.values()) await ensureBackgroundLease(lease);
	for (const lease of pendingRunResources.values()) await ensureBackgroundLease(lease);

	const snapshot = await fetchProviderJobResourceHolds();
	const previous = new Map(backgroundWorkspaceRefs);
	for (const [holdId, item] of snapshot) {
		const expectedMember = createHash('sha256').update(item.workspace_id).digest('hex');
		const existing = previous.get(holdId);
		if (existing && existing.member === expectedMember) {
			continue;
		}
		const lease = workspaceLease(item.workspace_id, `provider-job:${holdId}:${workerBase}`, 'hold');
		const admission = await acquireWorkspaceLease(lease, { allowOverflow: true });
		if (!admission.acquired) {
			throw new Error(`Provider-job resource hold was rejected: ${admission.reason}`);
		}
		activeWorkspaceRefs.set(lease.ref, lease);
		backgroundWorkspaceRefs.set(holdId, lease);
	}

	for (const [holdId, lease] of previous) {
		const current = backgroundWorkspaceRefs.get(holdId);
		if (snapshot.has(holdId) && current === lease) continue;
		if (current === lease) backgroundWorkspaceRefs.delete(holdId);
		await releaseTrackedLease(lease);
	}
	for (const [runId, lease] of [...pendingRunResources]) {
		pendingRunResources.delete(runId);
		await releaseTrackedLease(lease);
	}
	return snapshot;
}

async function syncBackgroundResources({ force = false } = {}) {
	if (backgroundSyncPromise) {
		await backgroundSyncPromise;
		if (force) return syncBackgroundResources();
		return;
	}
	const task = performBackgroundResourceSync();
	backgroundSyncPromise = task;
	try {
		return await task;
	} finally {
		if (backgroundSyncPromise === task) backgroundSyncPromise = null;
	}
}

async function holdRunResourceUntilNextSnapshot(runId, workspaceId) {
	const previous = pendingRunResources.get(runId);
	if (previous) return;
	const lease = workspaceLease(workspaceId, `provider-job-pending:${runId}:${workerBase}`, 'hold');
	const admission = await acquireWorkspaceLease(lease, { allowOverflow: true });
	if (!admission.acquired) {
		throw new Error(`Pending provider-job resource hold was rejected: ${admission.reason}`);
	}
	activeWorkspaceRefs.set(lease.ref, lease);
	pendingRunResources.set(runId, lease);
}

async function requeue(raw) {
	const transaction = redis.multi();
	transaction.lRem(processingKey, 1, raw);
	transaction.lPush(queueKey, raw);
	await transaction.exec();
}

function deferredItem(item, reason, workspaceMember) {
	const attempt = Math.min(30, Math.max(0, Number(item?.attempt) || 0) + 1);
	const next = { ...item, version: 1, attempt, defer_reason: reason };
	if (reason === 'resource' && workspaceMember) next.workspace_member = workspaceMember;
	else delete next.workspace_member;
	return JSON.stringify(next);
}

function deferDelayMs(item) {
	const attempt = Math.min(20, Math.max(0, Number(item?.attempt) || 0));
	return Math.min(deferMaxMs, deferBaseMs * 2 ** attempt);
}

async function defer(raw, item, { reason = 'error', lease = null } = {}) {
	if (reason === 'resource' && lease) await markResourceWaiting(lease, item.run_id);
	else await clearResourceWaiting(item);
	const value = deferredItem(item, reason, lease?.member);
	const dueAt = Date.now() + deferDelayMs(item);
	const removed = Number(
		await redis.eval(
			"local removed = redis.call('lrem', KEYS[1], 1, ARGV[1]); if removed > 0 then redis.call('zadd', KEYS[2], ARGV[3], ARGV[2]); end; return removed",
			{
				keys: [processingKey, delayedKey],
				arguments: [raw, value, String(dueAt)]
			}
		)
	);
	if (removed === 0 && reason === 'resource') await clearResourceWaiting(item, lease?.member);
}

async function releaseDeferred(limit = 200) {
	return Number(
		(await redis.eval(
			"local values = redis.call('zrangebyscore', KEYS[1], '-inf', ARGV[1], 'limit', 0, ARGV[2]); for _, value in ipairs(values) do if redis.call('zrem', KEYS[1], value) == 1 then redis.call('lpush', KEYS[2], value); end; end; return #values",
			{
				keys: [delayedKey, queueKey],
				arguments: [String(Date.now()), String(limit)]
			}
		)) || 0
	);
}

async function acknowledge(raw, item = null) {
	if (item) await clearResourceWaiting(item);
	await redis.lRem(processingKey, 1, raw);
}

async function resolveClaimConflict(raw, item) {
	const runId = item.run_id;
	try {
		const run = await api(`/runs/${encodeURIComponent(runId)}`);
		if (['completed', 'failed', 'cancelled'].includes(run.status)) {
			await acknowledge(raw, item);
			return;
		}
		if (['leased', 'running', 'cancelling'].includes(run.status)) {
			// A duplicate queue item lost the claim to the legitimate worker.
			await acknowledge(raw, item);
			return;
		}
		if (run.status === 'queued') {
			await defer(raw, item);
			return;
		}
	} catch (error) {
		if (error.status === 404) {
			await acknowledge(raw, item);
			return;
		}
	}
	await defer(raw, item);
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
	let delayedRunIds;
	if (queueState) {
		({ queuedRunIds, processingRunIds, delayedRunIds } = queueState);
	} else {
		const [queuedItems, processingItems, delayedItems] = await Promise.all([
			redis.lRange(queueKey, 0, -1),
			redis.lRange(processingKey, 0, -1),
			redis.sendCommand(['ZRANGE', delayedKey, '0', '-1'])
		]);
		queuedRunIds = new Set(queuedItems.map((raw) => parseQueueItem(raw)?.run_id).filter(Boolean));
		processingRunIds = new Set(
			processingItems.map((raw) => parseQueueItem(raw)?.run_id).filter(Boolean)
		);
		delayedRunIds = new Set();
		for (const raw of delayedItems) {
			const item = parseQueueItem(raw);
			if (
				!item ||
				queuedRunIds.has(item.run_id) ||
				processingRunIds.has(item.run_id) ||
				delayedRunIds.has(item.run_id)
			) {
				await redis.sendCommand(['ZREM', delayedKey, raw]);
				continue;
			}
			delayedRunIds.add(item.run_id);
		}
		const handled = new Set();
		for (const raw of processingItems) {
			const item = parseQueueItem(raw);
			if (!item) {
				await acknowledge(raw);
				continue;
			}
			if (handled.has(item.run_id)) {
				await acknowledge(raw, item);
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
					await acknowledge(raw, item);
					processingRunIds.delete(item.run_id);
				}
			} catch (error) {
				if (error.status === 404) {
					await acknowledge(raw, item);
					processingRunIds.delete(item.run_id);
				}
			}
		}
	}
	const missingRunIds = [...new Set(recoveredRunIds)].filter(
		(runId) => !queuedRunIds.has(runId) && !processingRunIds.has(runId) && !delayedRunIds.has(runId)
	);
	if (missingRunIds.length > 0) {
		await redis.lPush(
			queueKey,
			missingRunIds.map((runId) => JSON.stringify({ version: 1, run_id: runId, attempt: 0 }))
		);
		for (const runId of missingRunIds) queuedRunIds.add(runId);
	}
	return { queuedRunIds, processingRunIds, delayedRunIds };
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

async function heartbeat(runId, workerId, leaseGeneration, workspaceResource, controller) {
	while (!stopping && !controller.signal.aborted) {
		await waitUntil(heartbeatMs, controller.signal);
		if (stopping || controller.signal.aborted) return;
		try {
			if (!(await renewWorkspaceLease(workspaceResource))) {
				throw new Error('Global runtime capacity lease was lost');
			}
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
		await acknowledge(raw, item);
		return;
	}

	const runId = item.run_id;
	const workerId = `${workerBase}:${slot}`;
	let run;
	try {
		run = await api(`/runs/${encodeURIComponent(runId)}`);
	} catch (error) {
		if (error.status === 404) await acknowledge(raw, item);
		else await defer(raw, item);
		return;
	}
	if (['completed', 'failed', 'cancelled'].includes(run.status)) {
		await acknowledge(raw, item);
		return;
	}
	if (['leased', 'running', 'cancelling'].includes(run.status)) {
		await resolveClaimConflict(raw, item);
		return;
	}
	const workspaceId = run?.config?.workspace_id;
	if (typeof workspaceId !== 'string' || !workspaceId.trim()) {
		console.error(`[agent-runtime] run ${runId} has no workspace_id`);
		await defer(raw, item);
		return;
	}
	const workspaceResource = workspaceLease(workspaceId, `run:${runId}:${workerId}:${randomUUID()}`);
	const admission = await acquireWorkspaceLease(workspaceResource, {
		waiterMember: resourceWaiterMember(workspaceResource.member, runId)
	});
	if (!admission.acquired) {
		await defer(raw, item, { reason: 'resource', lease: workspaceResource });
		return;
	}
	activeWorkspaceRefs.set(workspaceResource.ref, workspaceResource);
	let executionStarted = false;
	try {
		let claim;
		try {
			claim = await api(`/runs/${encodeURIComponent(runId)}/claim`, {
				method: 'POST',
				body: JSON.stringify({ worker_id: workerId, lease_ms: leaseMs })
			});
		} catch (error) {
			if (error.status === 409) {
				await resolveClaimConflict(raw, item);
			} else if (error.status === 404) {
				await acknowledge(raw, item);
			} else {
				console.error(`[agent-runtime] claim failed for ${runId}`, error.message);
				await defer(raw, item);
			}
			return;
		}
		const leaseGeneration = Number(claim?.lease_generation);
		if (!Number.isSafeInteger(leaseGeneration) || leaseGeneration < 1) {
			console.error(`[agent-runtime] invalid lease generation for ${runId}`);
			await defer(raw, item);
			return;
		}

		const controller = new AbortController();
		controllers.set(runId, controller);
		const heartbeatPromise = heartbeat(
			runId,
			workerId,
			leaseGeneration,
			workspaceResource,
			controller
		);
		try {
			executionStarted = true;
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
			await acknowledge(raw, item);
		} catch (error) {
			if (!controller.signal.aborted) {
				console.error(`[agent-runtime] execution failed for ${runId}`, error.message);
			}
			try {
				const run = await api(`/runs/${encodeURIComponent(runId)}`);
				if (['completed', 'failed', 'cancelled'].includes(run.status)) {
					await acknowledge(raw, item);
				} else if (run.status === 'queued') {
					await defer(raw, item);
				}
			} catch (statusError) {
				if (statusError.status === 404) await acknowledge(raw, item);
			}
		} finally {
			controller.abort();
			controllers.delete(runId);
			await heartbeatPromise.catch(() => {});
		}
	} finally {
		if (executionStarted && !stopping) {
			try {
				await syncBackgroundResources({ force: true });
			} catch (error) {
				console.error(
					`[agent-runtime] provider-job resource handoff failed for ${runId}`,
					error.message
				);
				await holdRunResourceUntilNextSnapshot(runId, workspaceId).catch((holdError) => {
					console.error(
						`[agent-runtime] pending provider-job resource hold failed for ${runId}`,
						holdError.message
					);
				});
			}
		}
		await releaseTrackedLease(workspaceResource).catch((error) => {
			if (!stopping)
				console.error(`[agent-runtime] slot release failed for ${runId}`, error.message);
		});
	}
}

async function deferredLoop() {
	while (!stopping) {
		try {
			const released = await releaseDeferred();
			if (released >= 200) continue;
		} catch (error) {
			if (!stopping) console.error('[agent-runtime] delayed queue failed', error.message);
		}
		await new Promise((resolve) => setTimeout(resolve, 250));
	}
}

async function backgroundResourceLoop() {
	while (!stopping) {
		try {
			await syncBackgroundResources();
		} catch (error) {
			if (!stopping)
				console.error('[agent-runtime] provider-job resource sync failed', error.message);
		}
		await waitUntil(resourceHoldSyncMs);
	}
}

async function waitForInitialResourceHolds() {
	let delay = 250;
	while (!stopping) {
		try {
			await syncBackgroundResources({ force: true });
			return;
		} catch (error) {
			console.error('[agent-runtime] initial provider-job resource sync failed', error.message);
			await waitUntil(delay);
			delay = Math.min(delay * 2, 5_000);
		}
	}
}

async function publishRuntimeStatus() {
	const [pool, queued, delayed] = await Promise.all([
		resourcePoolCounts(),
		redis.lLen(queueKey),
		redis.zCard(delayedKey)
	]);
	const resourceWaiting = Math.max(
		pool.resourceWaiting,
		pool.activeRuns >= concurrency ? Number(queued) : 0
	);
	const snapshot = runtimePressure(
		pool.activeWorkspaces,
		pool.activeRuns,
		Number(queued),
		Number(delayed),
		resourceWaiting
	);
	await redis.set(runtimeStatusKey, JSON.stringify(snapshot), { EX: 10 });
}

async function statusLoop() {
	while (!stopping) {
		try {
			await publishRuntimeStatus();
		} catch (error) {
			if (!stopping) console.error('[agent-runtime] status publish failed', error.message);
		}
		await waitUntil(2_000);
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
	await Promise.all(
		[...activeWorkspaceRefs.values()].map((lease) => releaseWorkspaceLease(lease).catch(() => {}))
	);
	await redis.close().catch(() => {});
}

process.on('SIGTERM', () => void shutdown('SIGTERM'));
process.on('SIGINT', () => void shutdown('SIGINT'));

await redis.connect();
await waitForBackend();
await waitForInitialResourceHolds();
await reclaimProcessing();
const workerClients = await Promise.all(
	[...Array(dispatcherConcurrency)].map(async (_, index) => {
		const client = createClient({ url: redisUrl });
		client.on('error', (error) =>
			console.error(`[agent-runtime] Redis worker ${index} error`, error)
		);
		await client.connect();
		blockingClients.add(client);
		return client;
	})
);
console.log(
	`[agent-runtime] ready with ${dispatcherConcurrency} dispatchers and ${concurrency} resource slots in pool ${resourcePoolId}`
);
await Promise.all([
	...workerClients.map((client, index) => worker(index, client)),
	recoverLoop(),
	deferredLoop(),
	backgroundResourceLoop(),
	statusLoop()
]);
