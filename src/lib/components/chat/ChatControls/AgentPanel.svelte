<script lang="ts">
	import { getContext, onDestroy, onMount } from 'svelte';
	import type { i18n as i18nType } from 'i18next';
	import type { Writable } from 'svelte/store';
	import { toast } from 'svelte-sonner';

	import {
		AgentApiError,
		cancelAgentRun,
		getAgentEvents,
		getAgentPanel,
		getAgentWorkspace,
		type AgentEvent,
		type AgentEventPage,
		type AgentJob,
		type AgentRun,
		type AgentRunDetails,
		type AgentSession,
		type AgentWorkspace
	} from '$lib/apis/agents';
	import ToolCallDisplay from '$lib/components/common/ToolCallDisplay.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Bolt from '$lib/components/icons/Bolt.svelte';
	import CheckCircle from '$lib/components/icons/CheckCircle.svelte';
	import ClockRotateRight from '$lib/components/icons/ClockRotateRight.svelte';
	import QueueList from '$lib/components/icons/QueueList.svelte';
	import Refresh from '$lib/components/icons/Refresh.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';

	const i18n: Writable<i18nType> = getContext('i18n');
	const ACTIVE_STATUSES = new Set(['queued', 'leased', 'running', 'cancelling']);
	const EVENT_WINDOW_SIZE = 500;
	const MAX_EVENT_DRAIN_PAGES = 4;
	type RefreshOptions = { includeWorkspace?: boolean; resetEvents?: boolean; force?: boolean };

	export let chatId: string | null;
	export let eventTarget: EventTarget;

	let mounted = false;
	let destroyed = false;
	let loadedChatId = '';
	let generation = 0;
	let pollTimer: ReturnType<typeof setTimeout> | null = null;
	let requestController: AbortController | null = null;
	let workspaceController: AbortController | null = null;
	let cancelController: AbortController | null = null;
	let refreshInFlight = false;
	let pendingRefresh: RefreshOptions | null = null;
	let workspaceLoading = false;
	let awaitingRun = false;
	let awaitingRunSince = 0;

	let loading = true;
	let refreshing = false;
	let cancelling = false;
	let cancellingRunId = '';
	let error = '';
	let workspaceError = '';
	let session: AgentSession | null = null;
	let runs: AgentRun[] = [];
	let selectedRunId = '';
	let selectedRun: AgentRunDetails | null = null;
	let jobs: AgentJob[] = [];
	let events: AgentEvent[] = [];
	let nextEventSeq = -1;
	let workspace: AgentWorkspace | null = null;
	let followLatest = true;

	$: isSelectedRunActive = selectedRun ? ACTIVE_STATUSES.has(selectedRun.status) : false;
	$: recentRuns = runs.slice(0, 6);
	$: trajectory = buildTrajectory(events, selectedRunId);
	$: workspacePercent = workspace?.quota_bytes
		? Math.min(100, (workspace.used_bytes / workspace.quota_bytes) * 100)
		: 0;
	$: cancelling = Boolean(cancellingRunId && cancellingRunId === selectedRunId);

	$: if (mounted && chatId && chatId !== loadedChatId) {
		void loadChat(chatId);
	}

	const dataRecord = (value: unknown): Record<string, unknown> =>
		typeof value === 'object' && value !== null && !Array.isArray(value)
			? (value as Record<string, unknown>)
			: {};

	const asNumber = (value: unknown): number => {
		const number = Number(value ?? 0);
		return Number.isFinite(number) ? number : 0;
	};

	const stringify = (value: unknown): string => {
		if (typeof value === 'string') return value;
		try {
			return JSON.stringify(value ?? '');
		} catch {
			return String(value ?? '');
		}
	};

	const errorMessage = (value: unknown): string => {
		if (value instanceof AgentApiError || value instanceof Error) return value.message;
		if (typeof value === 'string') return value;
		const data = dataRecord(value);
		return String(data.message ?? data.detail ?? $i18n.t('Agent runtime is unavailable'));
	};

	const formatBytes = (bytes: number): string => {
		if (!Number.isFinite(bytes) || bytes <= 0) return '0 B';
		const units = ['B', 'KB', 'MB', 'GB', 'TB'];
		const index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
		const value = bytes / 1024 ** index;
		return `${value >= 10 || index === 0 ? value.toFixed(0) : value.toFixed(1)} ${units[index]}`;
	};

	const formatTokens = (tokens: number): string =>
		new Intl.NumberFormat(undefined, {
			notation: tokens >= 10_000 ? 'compact' : 'standard'
		}).format(tokens);

	const formatTime = (timestamp: number | null | undefined): string => {
		if (!timestamp) return '';
		return new Intl.DateTimeFormat(undefined, {
			hour: '2-digit',
			minute: '2-digit',
			second: '2-digit'
		}).format(new Date(timestamp));
	};

	const statusLabel = (status: string): string => {
		const labels: Record<string, string> = {
			queued: $i18n.t('Queued'),
			leased: $i18n.t('Starting'),
			running: $i18n.t('Running'),
			cancelling: $i18n.t('Cancelling'),
			completed: $i18n.t('Completed'),
			failed: $i18n.t('Failed'),
			interrupted: $i18n.t('Interrupted'),
			cancelled: $i18n.t('Cancelled')
		};
		return labels[status] ?? status;
	};

	const statusDotClass = (status: string): string => {
		if (status === 'completed') return 'bg-emerald-500';
		if (status === 'failed') return 'bg-red-500';
		if (status === 'cancelled') return 'bg-gray-400 dark:bg-gray-500';
		if (status === 'cancelling') return 'bg-amber-500';
		return 'bg-blue-500';
	};

	const runError = (run: AgentRunDetails | AgentRun | null): string => {
		if (!run?.error) return '';
		if (typeof run.error === 'string') return run.error;
		return String(run.error.message ?? run.error.detail ?? stringify(run.error));
	};

	const buildTrajectory = (allEvents: AgentEvent[], runId: string): AgentEvent[] => {
		if (!runId) return [];
		const runEvents = allEvents.filter((event) => event.run_id === runId && !event.ignorable);
		const calledIds = new Set(
			runEvents
				.filter((event) => event.type === 'tool.called')
				.map((event) => String(dataRecord(event.data).call_id ?? ''))
		);
		return runEvents
			.filter(
				(event) =>
					event.type !== 'tool.completed' ||
					!calledIds.has(String(dataRecord(event.data).call_id ?? ''))
			)
			.slice(-80);
	};

	const matchingToolResult = (event: AgentEvent): AgentEvent | null => {
		const callId = String(dataRecord(event.data).call_id ?? '');
		return (
			[...events]
				.reverse()
				.find(
					(candidate) =>
						candidate.run_id === event.run_id &&
						candidate.type === 'tool.completed' &&
						String(dataRecord(candidate.data).call_id ?? '') === callId
				) ?? null
		);
	};

	const eventLabel = (event: AgentEvent): string => {
		const data = dataRecord(event.data);
		const labels: Record<string, string> = {
			'run.queued': $i18n.t('Run queued'),
			'run.recovered': $i18n.t('Run recovered'),
			'run.interrupted': $i18n.t('Run interrupted'),
			'run.completed': $i18n.t('Run completed'),
			'run.failed': $i18n.t('Run failed'),
			'run.cancelled': $i18n.t('Run cancelled'),
			'request.snapshot': $i18n.t('Context prepared'),
			'provider.started': $i18n.t('Model request started'),
			'provider.completed': $i18n.t('Model response received'),
			'assistant.completed': $i18n.t('Assistant response completed'),
			'tool.completed': data.error ? $i18n.t('Tool failed') : $i18n.t('Tool completed')
		};
		return labels[event.type] ?? event.type.replaceAll('.', ' ');
	};

	const eventDetail = (event: AgentEvent): string => {
		const data = dataRecord(event.data);
		if (event.type === 'request.snapshot') {
			const tools = Array.isArray(data.tools) ? data.tools.length : asNumber(data.tools_count);
			return tools
				? `${String(data.model ?? '')} · ${tools} ${$i18n.t('tools')}`
				: String(data.model ?? '');
		}
		if (event.type === 'provider.completed' || event.type === 'assistant.completed') {
			const usage = dataRecord(data.usage);
			const total = asNumber(usage.total_tokens);
			const cached = asNumber(usage.cache_read_tokens);
			return [
				total ? `${formatTokens(total)} ${$i18n.t('tokens')}` : '',
				cached ? `${formatTokens(cached)} ${$i18n.t('cached')}` : ''
			]
				.filter(Boolean)
				.join(' · ');
		}
		if (event.type === 'run.failed' || event.type === 'tool.completed') {
			return data.error ? errorMessage(data.error) : '';
		}
		return '';
	};

	const leaseState = (run: AgentRunDetails | null): string => {
		if (!run || !ACTIVE_STATUSES.has(run.status)) return '';
		if (run.status === 'queued') return $i18n.t('Waiting for an Agent worker');
		if (run.lease_expires_at && run.lease_expires_at < Date.now()) {
			return $i18n.t('Worker lease expired; recovery is pending');
		}
		if (run.lease_expires_at) return $i18n.t('Worker connected');
		return $i18n.t('Waiting for worker recovery');
	};

	const clearPollTimer = () => {
		if (pollTimer) clearTimeout(pollTimer);
		pollTimer = null;
	};

	const schedulePoll = () => {
		clearPollTimer();
		if (destroyed || !chatId) return;
		if (awaitingRun && Date.now() - awaitingRunSince >= 60_000) awaitingRun = false;
		const delay =
			runs.some((run) => ACTIVE_STATUSES.has(run.status)) || awaitingRun ? 2000 : 12_000;
		pollTimer = setTimeout(() => void refresh(), delay);
	};

	const resetState = () => {
		requestController?.abort();
		workspaceController?.abort();
		cancelController?.abort();
		clearPollTimer();
		requestController = null;
		workspaceController = null;
		cancelController = null;
		refreshInFlight = false;
		pendingRefresh = null;
		cancellingRunId = '';
		session = null;
		runs = [];
		selectedRunId = '';
		selectedRun = null;
		jobs = [];
		events = [];
		nextEventSeq = -1;
		workspace = null;
		error = '';
		workspaceError = '';
		workspaceLoading = false;
		awaitingRun = false;
		awaitingRunSince = 0;
		loading = true;
		followLatest = true;
	};

	const loadChat = async (targetChatId: string) => {
		loadedChatId = targetChatId;
		generation += 1;
		resetState();
		await refresh({ includeWorkspace: true, resetEvents: true, force: true });
	};

	const refreshWorkspace = async (requestGeneration: number) => {
		if (workspaceLoading) return;
		workspaceLoading = true;
		const controller = new AbortController();
		workspaceController = controller;
		try {
			const result = await getAgentWorkspace(localStorage.token, controller.signal);
			if (requestGeneration === generation && !destroyed) {
				workspace = result;
				workspaceError = '';
			}
		} catch (value) {
			if (controller.signal.aborted) return;
			if (requestGeneration === generation && !destroyed) workspaceError = errorMessage(value);
		} finally {
			if (workspaceController === controller) workspaceLoading = false;
		}
	};

	const mergeRefreshOptions = (
		current: RefreshOptions | null,
		incoming: RefreshOptions
	): RefreshOptions => ({
		includeWorkspace: Boolean(current?.includeWorkspace || incoming.includeWorkspace),
		resetEvents: Boolean(current?.resetEvents || incoming.resetEvents),
		force: Boolean(current?.force || incoming.force)
	});

	const refreshEvents = async (
		currentSession: AgentSession,
		initialPage: AgentEventPage,
		controller: AbortController,
		requestGeneration: number,
		reset: boolean
	) => {
		let page = initialPage;
		let replaceEvents = reset;
		for (let pageNumber = 0; pageNumber < MAX_EVENT_DRAIN_PAGES; pageNumber += 1) {
			if (requestGeneration !== generation || controller.signal.aborted || destroyed) return;
			const previousSeq = nextEventSeq;
			const bySequence = new Map<number, AgentEvent>();
			for (const event of replaceEvents ? page.items : [...events, ...page.items]) {
				bySequence.set(event.seq, event);
			}
			events = [...bySequence.values()].sort((a, b) => a.seq - b.seq).slice(-EVENT_WINDOW_SIZE);
			nextEventSeq = Math.max(page.next_seq, events.at(-1)?.seq ?? previousSeq);
			if (!page.has_more) return;
			if (pageNumber === MAX_EVENT_DRAIN_PAGES - 1 || nextEventSeq <= previousSeq) {
				pendingRefresh = mergeRefreshOptions(pendingRefresh, {});
				return;
			}
			page = await getAgentEvents(localStorage.token, currentSession.id, {
				afterSeq: nextEventSeq,
				limit: EVENT_WINDOW_SIZE,
				summary: true,
				signal: controller.signal
			});
			replaceEvents = false;
		}
	};

	const refresh = async (options: RefreshOptions = {}) => {
		if (!chatId || destroyed) return;
		if (refreshInFlight) {
			pendingRefresh = mergeRefreshOptions(pendingRefresh, options);
			if (options.force) requestController?.abort();
			return;
		}

		refreshInFlight = true;
		refreshing = !loading;
		clearPollTimer();
		requestController?.abort();
		const controller = new AbortController();
		requestController = controller;
		const requestGeneration = generation;
		const targetChatId = chatId;
		const requestedRunId = followLatest ? undefined : selectedRunId || undefined;

		try {
			const result = await getAgentPanel(localStorage.token, {
				chatId: targetChatId,
				selectedRunId: requestedRunId,
				eventAfterSeq: nextEventSeq,
				eventTail: options.resetEvents ?? false,
				eventLimit: EVENT_WINDOW_SIZE,
				signal: controller.signal
			});
			if (requestGeneration !== generation || targetChatId !== chatId || destroyed) return;

			runs = result.runs;
			session = result.session;
			selectedRun = result.selected_run;
			selectedRunId = result.selected_run?.id ?? '';
			jobs = result.jobs;
			error = '';
			if (result.session) {
				await refreshEvents(
					result.session,
					result.events,
					controller,
					requestGeneration,
					options.resetEvents ?? false
				);
			} else {
				events = [];
				nextEventSeq = -1;
			}
			if (options.includeWorkspace || (!workspace && !workspaceLoading)) {
				void refreshWorkspace(requestGeneration);
			}
		} catch (value) {
			if (!controller.signal.aborted && requestGeneration === generation && !destroyed) {
				error = errorMessage(value);
			}
		} finally {
			if (requestGeneration === generation && !destroyed) {
				if (requestController === controller) requestController = null;
				loading = false;
				refreshing = false;
				refreshInFlight = false;
				if (pendingRefresh) {
					const queuedOptions = pendingRefresh;
					pendingRefresh = null;
					void refresh(queuedOptions);
				} else {
					schedulePoll();
				}
			}
		}
	};

	const selectRun = async (runId: string) => {
		if (runId === selectedRunId) return;
		selectedRunId = runId;
		followLatest = runId === (session?.current_run_id ?? runs[0]?.id ?? '');
		selectedRun = null;
		jobs = [];
		await refresh({ force: true });
	};

	const cancel = async () => {
		if (!selectedRun || !ACTIVE_STATUSES.has(selectedRun.status) || cancelling) return;
		const runId = selectedRun.id;
		const requestGeneration = generation;
		const targetChatId = chatId;
		const controller = new AbortController();
		cancelController?.abort();
		cancelController = controller;
		cancellingRunId = runId;
		try {
			const updated = await cancelAgentRun(localStorage.token, runId, controller.signal);
			if (
				requestGeneration !== generation ||
				targetChatId !== chatId ||
				selectedRunId !== runId ||
				destroyed
			)
				return;
			selectedRun = selectedRun ? { ...selectedRun, ...updated } : null;
			runs = runs.map((run) => (run.id === updated.id ? updated : run));
			toast.success($i18n.t('Agent cancellation requested'));
			await refresh();
		} catch (value) {
			if (
				!controller.signal.aborted &&
				requestGeneration === generation &&
				targetChatId === chatId
			) {
				toast.error(errorMessage(value));
			}
		} finally {
			if (cancelController === controller) cancelController = null;
			if (cancellingRunId === runId) cancellingRunId = '';
		}
	};
	const manualRefresh = async () => {
		await refresh({ includeWorkspace: true });
	};

	const onChatStart = () => {
		awaitingRun = true;
		awaitingRunSince = Date.now();
		followLatest = true;
		clearPollTimer();
		pollTimer = setTimeout(() => void refresh(), 300);
	};

	const onChatFinish = () => {
		awaitingRun = false;
		awaitingRunSince = 0;
		void refresh({ includeWorkspace: true });
	};

	onMount(() => {
		mounted = true;
		eventTarget?.addEventListener('chat:start', onChatStart);
		eventTarget?.addEventListener('chat:finish', onChatFinish);
		if (chatId) void loadChat(chatId);
	});

	onDestroy(() => {
		destroyed = true;
		requestController?.abort();
		workspaceController?.abort();
		cancelController?.abort();
		clearPollTimer();
		eventTarget?.removeEventListener('chat:start', onChatStart);
		eventTarget?.removeEventListener('chat:finish', onChatFinish);
	});
</script>

<div class="h-full min-h-0 overflow-y-auto px-3 pb-5 text-gray-900 dark:text-gray-100">
	<div
		class="sticky top-0 z-10 -mx-1 flex items-center justify-between bg-white px-1 py-2 dark:bg-gray-850"
	>
		<div class="flex min-w-0 items-center gap-2">
			<Bolt className="size-4 shrink-0 text-gray-500 dark:text-gray-400" />
			<div class="min-w-0">
				<div class="truncate text-sm font-medium">{$i18n.t('Agent runtime')}</div>
				{#if session}
					<div class="truncate text-[11px] text-gray-500 dark:text-gray-400">
						{session.protocol} · {statusLabel(session.status)}
					</div>
				{/if}
			</div>
		</div>
		<Tooltip content={$i18n.t('Refresh')}>
			<button
				class="flex size-7 items-center justify-center rounded-md text-gray-500 transition hover:bg-gray-100 hover:text-gray-800 disabled:opacity-50 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-gray-200"
				aria-label={$i18n.t('Refresh')}
				disabled={refreshing}
				on:click={manualRefresh}
			>
				<Refresh className="size-4 {refreshing ? 'animate-spin' : ''}" />
			</button>
		</Tooltip>
	</div>

	{#if loading}
		<div class="flex min-h-40 items-center justify-center text-gray-500">
			<Spinner className="size-5" />
		</div>
	{:else}
		{#if error}
			<div
				class="mb-3 border-l-2 border-red-500 bg-red-50 px-3 py-2 text-xs text-red-700 dark:bg-red-950/30 dark:text-red-300"
			>
				<div class="font-medium">{$i18n.t('Agent runtime unavailable')}</div>
				<div class="mt-0.5 break-words opacity-90">{error}</div>
			</div>
		{/if}

		{#if !session && runs.length === 0 && !error}
			<div class="py-8 text-center text-sm text-gray-500 dark:text-gray-400">
				<ClockRotateRight className="mx-auto mb-2 size-5" />
				<div>{$i18n.t('No Agent activity for this chat yet')}</div>
			</div>
		{/if}

		{#if selectedRun}
			<section class="border-b border-gray-100 pb-4 dark:border-gray-800">
				<div class="flex items-start justify-between gap-3">
					<div class="min-w-0">
						<div class="flex items-center gap-2 text-sm font-medium">
							<span class="size-2 shrink-0 rounded-full {statusDotClass(selectedRun.status)}"
							></span>
							<span>{statusLabel(selectedRun.status)}</span>
							{#if isSelectedRunActive}
								<span class="text-xs font-normal text-gray-500 dark:text-gray-400">
									{$i18n.t('Turn')}
									{selectedRun.current_turn} · {$i18n.t('Step')}
									{selectedRun.current_step}
								</span>
							{/if}
						</div>
						<div class="mt-1 truncate text-xs text-gray-500 dark:text-gray-400">
							{selectedRun.model_id} · {selectedRun.protocol}
						</div>
					</div>
					{#if isSelectedRunActive}
						<button
							class="flex shrink-0 items-center gap-1 rounded-md border border-gray-200 px-2 py-1 text-xs text-gray-700 transition hover:bg-gray-50 disabled:opacity-50 dark:border-gray-700 dark:text-gray-200 dark:hover:bg-gray-800"
							disabled={cancelling || selectedRun.cancel_requested}
							on:click={cancel}
						>
							{#if cancelling}
								<Spinner className="size-3" />
							{:else}
								<XMark className="size-3" />
							{/if}
							{$i18n.t('Cancel')}
						</button>
					{/if}
				</div>

				{#if leaseState(selectedRun)}
					<div
						class="mt-2 text-xs {selectedRun.lease_expires_at &&
						selectedRun.lease_expires_at < Date.now()
							? 'text-amber-600 dark:text-amber-400'
							: 'text-gray-500 dark:text-gray-400'}"
					>
						{leaseState(selectedRun)}
					</div>
				{/if}

				{#if runError(selectedRun)}
					<div
						class="mt-2 break-words border-l-2 border-red-500 pl-2 text-xs text-red-700 dark:text-red-300"
					>
						{runError(selectedRun)}
					</div>
				{/if}
			</section>

			<section class="border-b border-gray-100 py-4 dark:border-gray-800">
				<div class="mb-2 text-xs font-medium text-gray-700 dark:text-gray-300">
					{$i18n.t('Token usage')}
				</div>
				<div class="grid grid-cols-2 gap-x-4 gap-y-2 text-xs">
					<div class="flex justify-between gap-2">
						<span class="text-gray-500 dark:text-gray-400">{$i18n.t('Input')}</span>
						<span class="tabular-nums">{formatTokens(selectedRun.usage.uncached_input_tokens)}</span
						>
					</div>
					<div class="flex justify-between gap-2">
						<span class="text-gray-500 dark:text-gray-400">{$i18n.t('Output')}</span>
						<span class="tabular-nums">{formatTokens(selectedRun.usage.output_tokens)}</span>
					</div>
					<div class="flex justify-between gap-2">
						<span class="text-gray-500 dark:text-gray-400">{$i18n.t('Cache read')}</span>
						<span class="tabular-nums">{formatTokens(selectedRun.usage.cache_read_tokens)}</span>
					</div>
					<div class="flex justify-between gap-2">
						<span class="text-gray-500 dark:text-gray-400">{$i18n.t('Cache write')}</span>
						<span class="tabular-nums">{formatTokens(selectedRun.usage.cache_write_tokens)}</span>
					</div>
				</div>
				<div
					class="mt-2 flex justify-between border-t border-gray-100 pt-2 text-xs dark:border-gray-800"
				>
					<span class="font-medium">{$i18n.t('Total')}</span>
					<span class="font-medium tabular-nums"
						>{formatTokens(selectedRun.usage.total_tokens)}</span
					>
				</div>
			</section>
		{/if}

		{#if workspace || workspaceError}
			<section class="border-b border-gray-100 py-4 dark:border-gray-800">
				<div class="mb-2 flex items-center justify-between gap-3">
					<div class="text-xs font-medium text-gray-700 dark:text-gray-300">
						{$i18n.t('Private workspace')}
					</div>
					{#if workspace}
						<div class="text-[11px] text-gray-500 dark:text-gray-400">
							{workspace.hard_quota ? $i18n.t('Quota enforced') : $i18n.t('Quota tracked')}
						</div>
					{/if}
				</div>
				{#if workspace}
					<div class="h-1.5 overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800">
						<div
							class="h-full rounded-full {workspacePercent >= 90
								? 'bg-amber-500'
								: 'bg-gray-500 dark:bg-gray-400'}"
							style={`width: ${workspacePercent}%`}
						></div>
					</div>
					<div class="mt-1.5 flex justify-between text-[11px] text-gray-500 dark:text-gray-400">
						<span>{formatBytes(workspace.used_bytes)} {$i18n.t('used')}</span>
						<span>{formatBytes(workspace.quota_bytes)}</span>
					</div>
					<div class="mt-2 text-[11px] text-gray-500 dark:text-gray-400">
						{workspace.limits.cpu_cores} CPU · {formatBytes(workspace.limits.memory_bytes)} RAM ·
						{workspace.limits.max_concurrent_jobs}
						{$i18n.t('concurrent jobs')}
					</div>
					{#if workspace.pool}
						<div class="mt-1 text-[11px] text-gray-500 dark:text-gray-400">
							{$i18n.t('Workspace pool')} · {formatBytes(workspace.pool.used_bytes)} / {formatBytes(
								workspace.pool.total_bytes
							)}
						</div>
					{/if}
				{:else}
					<div class="break-words text-xs text-amber-600 dark:text-amber-400">{workspaceError}</div>
				{/if}
			</section>
		{/if}

		{#if jobs.length > 0}
			<section class="border-b border-gray-100 py-4 dark:border-gray-800">
				<div
					class="mb-2 flex items-center gap-1.5 text-xs font-medium text-gray-700 dark:text-gray-300"
				>
					<QueueList className="size-3.5" />
					{$i18n.t('Jobs')}
				</div>
				<div class="divide-y divide-gray-100 dark:divide-gray-800">
					{#each jobs.slice(0, 8) as job (job.id)}
						<div class="py-2 first:pt-0 last:pb-0">
							<div class="flex min-w-0 items-center justify-between gap-3 text-xs">
								<div class="flex min-w-0 items-center gap-2">
									<span class="size-1.5 shrink-0 rounded-full {statusDotClass(job.status)}"></span>
									<span class="truncate">{job.label}</span>
								</div>
								<span class="shrink-0 text-[11px] text-gray-500 dark:text-gray-400">
									{statusLabel(job.status)}
								</span>
							</div>
							{#if job.progress !== null}
								<div class="mt-1.5 h-1 overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800">
									<div
										class="h-full rounded-full bg-blue-500"
										style={`width: ${Math.min(100, Math.max(0, job.progress))}%`}
									></div>
								</div>
							{/if}
							{#if job.error}
								<div class="mt-1 break-words text-[11px] text-red-600 dark:text-red-400">
									{errorMessage(job.error)}
								</div>
							{/if}
						</div>
					{/each}
				</div>
			</section>
		{/if}

		{#if selectedRun && trajectory.length > 0}
			<section class="border-b border-gray-100 py-4 dark:border-gray-800">
				<div class="mb-3 text-xs font-medium text-gray-700 dark:text-gray-300">
					{$i18n.t('Trajectory')}
				</div>
				<div class="space-y-3">
					{#each trajectory as event (event.event_id)}
						{#if event.type === 'tool.called'}
							{@const called = dataRecord(event.data)}
							{@const resultEvent = matchingToolResult(event)}
							{@const result = resultEvent ? dataRecord(resultEvent.data) : null}
							<ToolCallDisplay
								id={`agent-event-${event.event_id}`}
								attributes={{
									id: String(called.call_id ?? ''),
									name: String(called.name ?? $i18n.t('Tool')),
									arguments: stringify(called.arguments ?? '{}'),
									result: result ? stringify(result.result ?? result.error ?? '') : '',
									done: result ? 'true' : 'false'
								}}
								buttonClassName="w-full text-xs text-gray-600 hover:text-gray-900 dark:text-gray-400 dark:hover:text-gray-100 transition"
							/>
						{:else}
							<div class="flex gap-2.5 text-xs">
								<div class="pt-1.5">
									{#if event.type === 'run.completed'}
										<CheckCircle className="size-3.5 text-emerald-500" strokeWidth="2" />
									{:else}
										<span
											class="block size-1.5 rounded-full {event.type.includes('failed')
												? 'bg-red-500'
												: 'bg-gray-400 dark:bg-gray-500'}"
										></span>
									{/if}
								</div>
								<div class="min-w-0 flex-1">
									<div class="flex items-start justify-between gap-2">
										<span class="break-words">{eventLabel(event)}</span>
										<span class="shrink-0 text-[10px] text-gray-400 dark:text-gray-500">
											{formatTime(event.created_at)}
										</span>
									</div>
									{#if eventDetail(event)}
										<div class="mt-0.5 break-words text-[11px] text-gray-500 dark:text-gray-400">
											{eventDetail(event)}
										</div>
									{/if}
								</div>
							</div>
						{/if}
					{/each}
				</div>
			</section>
		{/if}

		{#if recentRuns.length > 0}
			<section class="py-4">
				<div class="mb-2 text-xs font-medium text-gray-700 dark:text-gray-300">
					{$i18n.t('Recent runs')}
				</div>
				<div class="divide-y divide-gray-100 dark:divide-gray-800">
					{#each recentRuns as run (run.id)}
						<button
							class="flex w-full items-center gap-2 py-2 text-left text-xs transition first:pt-0 last:pb-0 hover:text-black dark:hover:text-white {selectedRunId ===
							run.id
								? 'text-gray-900 dark:text-gray-100'
								: 'text-gray-500 dark:text-gray-400'}"
							on:click={() => selectRun(run.id)}
						>
							<span class="size-1.5 shrink-0 rounded-full {statusDotClass(run.status)}"></span>
							<span class="min-w-0 flex-1 truncate">{run.model_id}</span>
							<span class="shrink-0">{statusLabel(run.status)}</span>
							<span class="w-16 shrink-0 text-right text-[10px] text-gray-400 dark:text-gray-500">
								{formatTime(run.created_at)}
							</span>
						</button>
					{/each}
				</div>
			</section>
		{/if}
	{/if}
</div>
