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
	input_tokens?: number;
	prompt_tokens?: number;
	completion_tokens?: number;
	cache_hit_ratio?: number;
	time_to_first_token_ms?: number;
	first_token_ms?: number;
	tokens_per_second?: number;
	llm_time_ms?: number;
	tool_time_ms?: number;
	agent_turns?: number;
	agent_steps?: number;
	cost?: number;
	total_cost?: number;
	input_cost?: number;
	output_cost?: number;
	prompt_cost?: number;
	completion_cost?: number;
	total_price?: number;
	cost_in_usd_ticks?: number;
	[key: string]: number | undefined;
};

export type DshTokenUsageProjection = {
	uncachedInputTokens: number;
	cacheReadTokens: number;
	cacheWriteTokens: number;
	outputTokens: number;
	/** Informational only: included in outputTokens, never added to totals. */
	reasoningTokens?: number;
};

export type DshSessionStatsProjection = {
	turns: number;
	steps: number;
	llmMs: number;
	toolMs: number;
	ttftMs: number;
	ttftSteps: number;
	decodeMs: number;
	decodeTokens: number;
};

export type DshContextPressureProjection = {
	contextWindow?: number;
	pressureTokens?: number;
	projectedTokens?: number;
};

export type DshContextBreakdownProjection = {
	systemTokens: number;
	toolsTokens: number;
	messageTokens: number;
};

export type DshSubagentTimingProjection = {
	settledMs: number;
	active?: {
		since: number;
		through: number;
	};
};

export type DshSessionProjections = {
	tokenUsage?: DshTokenUsageProjection;
	sessionStats?: DshSessionStatsProjection;
	contextPressure?: DshContextPressureProjection;
	contextBreakdown?: DshContextBreakdownProjection;
	subagentTiming?: DshSubagentTimingProjection;
	[key: string]: unknown;
};

export type DshSubagentCatalogEntry = {
	kind: 'child' | 'diagnostic' | (string & {});
	id: string;
	activity?: 'running' | 'inactive' | (string & {});
	hasChildren?: boolean;
	mode?: 'one-shot' | 'continuable' | (string & {});
	label?: string;
	reason?: string;
	projections?: DshSessionProjections;
	projections_as_of_seq?: number;
};

export type DshSubagentCatalog = {
	parent_session_id: string;
	parent_available: boolean;
	entries: DshSubagentCatalogEntry[];
	refreshed_at: number;
};

export type AgentSessionHarness = {
	session_id: string;
	projections: DshSessionProjections;
	projection_seqs: Record<string, number>;
	subagents?: DshSubagentCatalog;
};

export type AgentRun = {
	id: string;
	session_id: string;
	user_id?: string;
	chat_id: string | null;
	harness_session_id: string;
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
	chat_id: string | null;
	harness_session_id: string;
	workspace_id: string | null;
	model_id: string | null;
	protocol: string;
	status: string;
	current_run_id: string | null;
	last_event_seq: number;
	harness?: AgentSessionHarness;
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
	chat_id: string | null;
	message_id: string | null;
	seq: number;
	version: number;
	type: string;
	turn: number | null;
	step: number | null;
	data: unknown;
	source_event_seqs: number[];
	surface_op: string | Record<string, unknown> | null;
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
	dsh_job?: {
		id: string;
		kind?: string;
		label?: string;
		status: string;
		detail?: unknown;
		startedAt?: number;
		finishedAt?: number;
		[key: string]: unknown;
	};
	started_at: number;
	heartbeat_at: number;
	updated_at: number;
	finished_at: number | null;
};

export type AgentRuntimeStatus = {
	state: 'idle' | 'available' | 'busy' | 'congested' | 'unavailable';
	active_workspaces: number;
	queued: number;
	delayed: number;
	waiting: number;
	capacity: number;
	cpu_demand_ratio: number;
	memory_reservation_ratio: number;
	shared_cpu_cores: number;
	shared_memory_bytes: number;
	user_cpu_limit: number;
	user_memory_limit_bytes: number;
	updated_at: number | null;
};

export type AgentEventPage = {
	items: AgentEvent[];
	next_seq: number;
	has_more: boolean;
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
	method?: 'GET' | 'POST' | 'PUT';
	signal?: AbortSignal;
	body?: unknown;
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
			Authorization: `Bearer ${token}`,
			...(options.body === undefined ? {} : { 'Content-Type': 'application/json' })
		},
		...(options.body === undefined ? {} : { body: JSON.stringify(options.body) })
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

export const respondAgentInteraction = (
	token: string,
	runId: string,
	rpcId: string,
	value: Record<string, unknown>,
	signal?: AbortSignal
): Promise<Record<string, unknown>> =>
	request(
		token,
		`/runs/${encodeURIComponent(runId)}/interactions/${encodeURIComponent(rpcId)}/respond`,
		{ method: 'POST', body: { value }, signal }
	);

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

export type SubagentModelOption = {
	id: string;
	name: string;
	reasoning_efforts: string[];
};

/** The account's default subagent model; runs fall back to the first option when it is unset or unavailable. */
export type SubagentModelSettings = {
	model: string | null;
	reasoning_effort: string | null;
	available: boolean;
	options: SubagentModelOption[];
};

export const getSubagentModelSettings = (
	token: string,
	signal?: AbortSignal
): Promise<SubagentModelSettings> => request(token, '/subagent-model', { signal });

export const updateSubagentModelSettings = (
	token: string,
	value: { model: string | null; reasoning_effort: string | null }
): Promise<SubagentModelSettings> =>
	request(token, '/subagent-model', { method: 'PUT', body: value });

export type ImageResolution = '1K' | '2K' | '4K';

export type ImageToolModelOption = {
	id: string;
	name: string;
	resolutions: ImageResolution[];
};

/** The account's image tool model and default resolution; the backend owns both choices. */
export type ImageToolSettings = {
	model: string | null;
	resolution: ImageResolution;
	available: boolean;
	/** The model used when none is saved or the saved one is unavailable. */
	default_model: string | null;
	options: ImageToolModelOption[];
};

export const getImageToolSettings = (
	token: string,
	signal?: AbortSignal
): Promise<ImageToolSettings> => request(token, '/image-tool-settings', { signal });

export const updateImageToolSettings = (
	token: string,
	value: { model: string | null; resolution: ImageResolution }
): Promise<ImageToolSettings> =>
	request(token, '/image-tool-settings', { method: 'PUT', body: value });
