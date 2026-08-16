import { WEBUI_API_BASE_URL } from '$lib/constants';

const AGENT_API_BASE_URL = `${WEBUI_API_BASE_URL}/wanglab/agents`;

export type AgentRunStatus =
	| 'queued'
	| 'leased'
	| 'running'
	| 'cancelling'
	| 'completed'
	| 'failed'
	| 'cancelled'
	| (string & {});

export type AgentUsage = {
	uncached_input_tokens: number;
	cache_read_tokens: number;
	cache_write_tokens: number;
	output_tokens: number;
	reasoning_tokens: number;
	total_tokens: number;
	[key: string]: number;
};

export type AgentRun = {
	id: string;
	session_id: string;
	user_id?: string;
	chat_id: string;
	message_id: string;
	parent_run_id: string | null;
	model_id: string;
	protocol: string;
	status: AgentRunStatus;
	task_id?: string;
	current_turn: number;
	current_step: number;
	cancel_requested: boolean;
	lease_owner: string | null;
	lease_expires_at: number | null;
	config?: Record<string, unknown>;
	error: Record<string, unknown> | string | null;
	created_at: number;
	started_at: number | null;
	updated_at: number;
	finished_at: number | null;
};

export type AgentRunDetails = AgentRun & {
	usage: AgentUsage;
};

export type AgentSession = {
	id: string;
	user_id?: string;
	chat_id: string;
	workspace_id: string | null;
	model_id: string | null;
	protocol: string;
	status: string;
	current_run_id: string | null;
	last_event_seq: number;
	context_state?: Record<string, unknown>;
	context_version: number;
	context_source_seq: number;
	created_at: number;
	updated_at: number;
};

export type AgentEvent = {
	event_id: string;
	session_id: string;
	run_id: string;
	chat_id: string;
	message_id: string | null;
	seq: number;
	version: number;
	type: string;
	turn: number | null;
	step: number | null;
	data: unknown;
	source_event_seqs: number[];
	surface_op: string | null;
	ignorable: boolean;
	created_at: number;
};

export type AgentJob = {
	id: string;
	session_id: string;
	run_id: string;
	user_id?: string;
	parent_job_id: string | null;
	provider_job_id: string | null;
	kind: string;
	label: string;
	status: string;
	turn: number | null;
	step: number | null;
	progress: number | null;
	request?: Record<string, unknown>;
	result?: Record<string, unknown> | unknown[] | string | null;
	error: Record<string, unknown> | string | null;
	resource_limits?: Record<string, unknown>;
	started_at: number;
	heartbeat_at: number;
	updated_at: number;
	finished_at: number | null;
};

export type AgentWorkspaceLimits = {
	workspace_quota_bytes: number;
	cpu_cores: number;
	memory_bytes: number;
	max_concurrent_jobs: number;
	shared_cpu_cores: number;
	shared_memory_bytes: number;
};

export type AgentWorkspace = {
	id: string;
	project_id: number;
	used_bytes: number;
	quota_bytes: number;
	available_bytes: number;
	hard_quota: boolean;
	quota_reason?: string;
	pool?: {
		total_bytes: number;
		used_bytes: number;
		available_bytes: number;
	};
	limits: AgentWorkspaceLimits;
};

export type AgentEventPage = {
	items: AgentEvent[];
	next_seq: number;
	has_more: boolean;
};

export type AgentPanelPage = {
	session: AgentSession | null;
	runs: AgentRun[];
	selected_run: AgentRunDetails | null;
	jobs: AgentJob[];
	events: AgentEventPage;
};

export class AgentApiError extends Error {
	status: number;
	detail: unknown;

	constructor(status: number, detail: unknown) {
		const message =
			typeof detail === 'string'
				? detail
				: typeof detail === 'object' && detail && 'detail' in detail
					? String((detail as { detail?: unknown }).detail ?? `Request failed (${status})`)
					: `Request failed (${status})`;
		super(message);
		this.name = 'AgentApiError';
		this.status = status;
		this.detail = detail;
	}
}

type RequestOptions = {
	method?: 'GET' | 'POST';
	signal?: AbortSignal;
};

const request = async <T>(
	token: string,
	path: string,
	options: RequestOptions = {}
): Promise<T> => {
	const response = await fetch(`${AGENT_API_BASE_URL}${path}`, {
		method: options.method ?? 'GET',
		signal: options.signal,
		headers: {
			Accept: 'application/json',
			Authorization: `Bearer ${token}`
		}
	});

	if (!response.ok) {
		const body = await response.text().catch(() => '');
		let detail: unknown = body;
		try {
			detail = body ? JSON.parse(body) : null;
		} catch {
			// Keep non-JSON error bodies as text.
		}
		throw new AgentApiError(response.status, detail);
	}

	return response.json() as Promise<T>;
};

export const getAgentRuns = async (
	token: string,
	options: { chatId?: string; limit?: number; signal?: AbortSignal } = {}
): Promise<AgentRun[]> => {
	const search = new URLSearchParams();
	if (options.chatId) search.set('chat_id', options.chatId);
	search.set('limit', String(options.limit ?? 20));
	const response = await request<{ items: AgentRun[] }>(token, `/?${search.toString()}`, {
		signal: options.signal
	});
	return response.items;
};

export const getAgentPanel = (
	token: string,
	options: {
		chatId: string;
		selectedRunId?: string;
		eventAfterSeq?: number;
		eventTail?: boolean;
		eventLimit?: number;
		runLimit?: number;
		jobLimit?: number;
		signal?: AbortSignal;
	}
): Promise<AgentPanelPage> => {
	const search = new URLSearchParams({
		chat_id: options.chatId,
		event_after_seq: String(options.eventAfterSeq ?? -1),
		event_tail: String(options.eventTail ?? false),
		event_limit: String(options.eventLimit ?? 500),
		run_limit: String(options.runLimit ?? 12),
		job_limit: String(options.jobLimit ?? 25)
	});
	if (options.selectedRunId) search.set('selected_run_id', options.selectedRunId);
	return request(token, `/panel?${search.toString()}`, { signal: options.signal });
};

export const getAgentWorkspace = (token: string, signal?: AbortSignal): Promise<AgentWorkspace> =>
	request(token, '/workspace', { signal });

export const getAgentRun = (
	token: string,
	runId: string,
	signal?: AbortSignal
): Promise<AgentRunDetails> => request(token, `/runs/${encodeURIComponent(runId)}`, { signal });

export const getAgentJobs = async (
	token: string,
	runId: string,
	options: { limit?: number; signal?: AbortSignal } = {}
): Promise<AgentJob[]> => {
	const search = new URLSearchParams({ limit: String(options.limit ?? 100) });
	const response = await request<{ items: AgentJob[] }>(
		token,
		`/runs/${encodeURIComponent(runId)}/jobs?${search.toString()}`,
		{ signal: options.signal }
	);
	return response.items;
};

export const cancelAgentRun = (
	token: string,
	runId: string,
	signal?: AbortSignal
): Promise<AgentRun> =>
	request(token, `/runs/${encodeURIComponent(runId)}/cancel`, { method: 'POST', signal });

export const getAgentSession = async (
	token: string,
	chatId: string,
	signal?: AbortSignal
): Promise<AgentSession | null> => {
	try {
		return await request(token, `/chats/${encodeURIComponent(chatId)}/session`, { signal });
	} catch (error) {
		if (error instanceof AgentApiError && error.status === 404) return null;
		throw error;
	}
};

export const getAgentEvents = (
	token: string,
	sessionId: string,
	options: { afterSeq?: number; limit?: number; summary?: boolean; signal?: AbortSignal } = {}
): Promise<AgentEventPage> => {
	const search = new URLSearchParams({
		after_seq: String(options.afterSeq ?? -1),
		limit: String(options.limit ?? 200),
		summary: String(options.summary ?? false)
	});
	return request(token, `/sessions/${encodeURIComponent(sessionId)}/events?${search.toString()}`, {
		signal: options.signal
	});
};
