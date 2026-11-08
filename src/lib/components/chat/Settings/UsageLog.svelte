<script lang="ts">
	import { getContext, onMount, onDestroy } from 'svelte';
	import { listCreditLog } from '$lib/apis/credit';
	import { toast } from 'svelte-sonner';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import { formatCredit } from '$lib/utils/subscription';
	const i18n = getContext<any>('i18n');
	export let embedded = false;
	let destroyed = false;
	const isZhLang = () =>
		String($i18n.language || '')
			.toLowerCase()
			.startsWith('zh');
	const formatDate = (time: number) => new Date(time * 1000).toLocaleString($i18n.language);
	type Model = {
		id: string;
		name: string;
	};
	type APIParams = {
		model: Model;
	};
	type Usage = Partial<{
		total_price: number;
	}>;
	type LogDetail = {
		desc?: string;
		api_params?: APIParams;
		usage?: Usage;
	};
	type Log = {
		id: string;
		credit: string;
		detail: LogDetail;
		created_at: number;
	};

	const INITIAL_LOG_LIMIT = 12;
	let logRequest = 0;
	let logsLoading = false;
	let logRange: { start: number; end: number } | undefined;

	let page = 1;
	let limit = INITIAL_LOG_LIMIT;
	let hasMore = true;
	let logs: Array<Log> = [];

	const loadLogs = async (append: boolean) => {
		const request = ++logRequest;
		logsLoading = true;
		const data = await listCreditLog(localStorage.token, page, limit, logRange).catch((error) => {
			if (request === logRequest) toast.error(`${error}`);
			return null;
		});
		if (request !== logRequest || destroyed) return;
		logsLoading = false;
		hasMore = data !== null && data.length === limit;
		if (append) {
			logs = [...logs, ...(data ?? [])];
		} else {
			logs = data ?? [];
		}
	};

	const nextLogs = async () => {
		if (logsLoading || !hasMore) return;
		page++;
		await loadLogs(true);
	};

	const localizeCreditDesc = (desc: string): string => {
		const raw = String(desc || '').trim();
		if (!raw) return '';
		if (!isZhLang()) return raw;

		if (raw === 'subscription: subscription_applied') return '订阅：已应用积分';
		if (raw === 'subscription manual balance reset') return '订阅：手动重置积分';
		if (raw === 'subscription: reset card') return '订阅：使用重置卡';
		if (raw.startsWith('subscription expired: clear credit')) {
			return raw.includes('(admin)') ? '订阅过期：清空积分（管理员）' : '订阅过期：清空积分';
		}

		const updatedBy = raw.match(/^updated by (.+)$/);
		if (updatedBy) return `由 ${updatedBy[1]} 更新`;

		return raw;
	};

	const formatDesc = (log: Log): string => {
		const usage: Usage = log?.detail?.usage ?? {};
		if (usage && Object.keys(usage).length > 0) {
			if (usage.total_price !== undefined && usage.total_price !== null) {
				return `-${Math.round(usage.total_price * 1e6) / 1e6}`;
			}
		}
		return localizeCreditDesc(log?.detail?.desc ?? '');
	};

	onMount(() => {
		void loadLogs(false);
	});
	onDestroy(() => {
		destroyed = true;
		logRequest++;
	});
</script>

<div id="tab-usage_log" class="flex min-h-0 flex-col text-sm {embedded ? '' : 'h-full'}">
	<div class="mb-1 text-sm font-medium">{$i18n.t('Usage Log')}</div>
	<div
		class="hidden sm:grid grid-cols-[1.3fr_1fr_0.7fr_1fr] gap-3 px-3 py-1 mb-1.5 text-xs font-medium"
	>
		<div>{$i18n.t('Model')}</div>
		<div>{$i18n.t('Date')}</div>
		<div>{$i18n.t('Credit')}</div>
		<div>{$i18n.t('Description')}</div>
	</div>
	<div class={embedded ? '' : 'min-h-0 flex-1 overflow-y-auto overscroll-contain'} data-usage-log-list>
		{#if logsLoading && logs.length === 0}
			<div class="flex justify-center py-8"><Spinner /></div>
		{:else if logs.length === 0}
			<div class="text-center text-gray-500 text-sm py-8">{$i18n.t('No records')}</div>
		{:else}
			{#each logs as log (log.id)}
				<div
					class="grid grid-cols-2 sm:grid-cols-[1.3fr_1fr_0.7fr_1fr] gap-x-3 gap-y-1 rounded-lg py-2 px-3 hover:bg-gray-50 dark:hover:bg-gray-850"
					data-usage-log-row
				>
					<div class="min-w-0 col-span-2 sm:col-span-1 break-words text-sm">
						{log.detail?.api_params?.model?.name || log.detail?.api_params?.model?.id || '—'}
					</div>
					<div class="text-xs text-gray-500 dark:text-gray-400 col-span-2 sm:col-span-1">
						{formatDate(log.created_at)}
					</div>
					<div class="text-xs tabular-nums break-words">
						<span class="sm:hidden text-gray-500">{$i18n.t('Credit')} </span>{formatCredit(
							log.credit
						)}
					</div>
					<div class="text-xs break-words text-gray-500 dark:text-gray-400">{formatDesc(log)}</div>
				</div>
			{/each}
			{#if hasMore}
				<button
					type="button"
					class="w-full flex justify-center items-center gap-2 rounded-lg py-2 text-xs text-gray-500 hover:bg-gray-50 dark:hover:bg-gray-850 disabled:opacity-50"
					disabled={logsLoading}
					on:click={nextLogs}
				>
					{#if logsLoading}<Spinner className="size-4" />{/if}{$i18n.t('Load More')}
				</button>
			{/if}
		{/if}
	</div>
</div>
