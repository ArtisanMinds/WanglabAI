<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import { toast } from 'svelte-sonner';
	import { getModelsConfig, setModelsConfig } from '$lib/apis/configs';
	import { invalidateModelsCache } from '$lib/apis';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Switch from '$lib/components/common/Switch.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import IconButton from '$lib/components/common/IconButton.svelte';
	import ConnectionCard from './ConnectionCard.svelte';
	import Pencil from '$lib/components/icons/Pencil.svelte';
	import Search from '$lib/components/icons/Search.svelte';
	import GlobeAlt from '$lib/components/icons/GlobeAlt.svelte';

	type WebTools = {
		connection_ref: string;
		search: { enabled: boolean; result_count: number; timeout_seconds: number };
		fetch: { enabled: boolean };
	};
	const i18n = getContext('i18n');
	const tools = ['search', 'fetch'] as const;
	const inputClass =
		'w-full min-w-0 rounded-lg border border-gray-200 bg-transparent px-2.5 py-2 text-sm text-gray-900 outline-hidden focus:border-gray-400 dark:border-gray-700 dark:text-gray-100 dark:focus:border-gray-500';
	let prices: Record<string, { mode: string; request?: number }> = {};
	let priceLoadRevision = 0;
	async function loadPrices(ref: string) {
		const revision = ++priceLoadRevision;
		prices = {};
		if (!ref) { prices = {}; return; }
		try { const response = await fetch(`${WEBUI_API_BASE_URL}/configs/models/web-tools/prices?connection_ref=${encodeURIComponent(ref)}`, { headers: { Authorization: `Bearer ${localStorage.token}` } });
			if (response.ok && revision === priceLoadRevision) prices = (await response.json()).prices;
		} catch { if (revision === priceLoadRevision) prices = {}; }
	}
	$: if (editing) void loadPrices(draft.connection_ref);
	let connections: { ref: string; label: string }[] = [];
	let initialBilling: Record<string, unknown> | null = null;
	let savedTools: WebTools = {
		connection_ref: '', search: { enabled: false, result_count: 8, timeout_seconds: 45 }, fetch: { enabled: true }
	};
	let draft = structuredClone(savedTools);
	let editing = false;
	let loading = true;
	let saving = false;
	let error = '';
	$: enabled = savedTools.search.enabled || savedTools.fetch.enabled;
	$: connectionLabel = connections.find(({ ref }) => ref === savedTools.connection_ref)?.label;

	const applyConfig = (settings: Awaited<ReturnType<typeof getModelsConfig>>) => {
		connections = settings.WEB_TOOL_CONNECTIONS ?? [];
		initialBilling = structuredClone(settings.MODEL_BILLING);
		savedTools = structuredClone(settings.MODEL_BILLING.web_tools ?? savedTools);
		savedTools.search = { result_count: 8, timeout_seconds: 45, ...savedTools.search };
		draft = structuredClone(savedTools);
	};

	export const refreshConnections = async () => {
		const settings = await getModelsConfig(localStorage.token);
		connections = settings.WEB_TOOL_CONNECTIONS ?? [];
		if (!editing) applyConfig(settings);
	};

	onMount(async () => {
		try {
			applyConfig(await getModelsConfig(localStorage.token));
		} catch (reason) {
			error = String(reason);
		} finally {
			loading = false;
		}
	});

	const edit = () => {
		draft = structuredClone(savedTools);
		if (!draft.connection_ref && connections.length === 1) draft.connection_ref = connections[0].ref;
		error = '';
		editing = true;
	};

	const save = async () => {
		if (saving || !initialBilling) return;
		saving = true;
		error = '';
		try {
			const latest = await getModelsConfig(localStorage.token);
			const settings = await setModelsConfig(localStorage.token, {
				DEFAULT_MODELS: latest.DEFAULT_MODELS,
				DEFAULT_PINNED_MODELS: latest.DEFAULT_PINNED_MODELS,
				MODEL_ORDER_LIST: latest.MODEL_ORDER_LIST,
				MODEL_GROUPS: latest.MODEL_GROUPS,
				DEFAULT_MODEL_METADATA: latest.DEFAULT_MODEL_METADATA,
				DEFAULT_MODEL_PARAMS: latest.DEFAULT_MODEL_PARAMS,
				MODEL_GROUP_RENAMES: {},
				MODEL_BILLING: { ...latest.MODEL_BILLING, web_tools: structuredClone(draft) },
				EXPECTED_MODEL_BILLING: initialBilling
			});
			if (!settings) throw new Error($i18n.t('Failed to save models configuration'));
			applyConfig(settings);
			invalidateModelsCache();
			editing = false;
			toast.success($i18n.t('Connections settings updated'));
		} catch (reason) {
			error = typeof reason === 'string' ? $i18n.t(reason) : String(reason);
			toast.error(error);
		} finally {
			saving = false;
		}
	};
</script>

<ConnectionCard data-web-tool-connection>
	<div class="flex min-w-0 items-center gap-2">
		<button type="button" class="min-w-0 flex-1 text-start" aria-expanded={editing}
			aria-label={`${$i18n.t('Edit Connection')}: Search`} disabled={loading || !initialBilling || saving}
			on:click={() => { if (editing) editing = false; else edit(); }}>
			<div class="flex min-w-0 items-center gap-2">
				<Search className="size-4 text-gray-500" />
				<span class="truncate text-sm font-medium">Search</span>
				<span class="size-2 shrink-0 rounded-full" class:bg-emerald-500={enabled}
					class:bg-gray-400={!enabled} aria-hidden="true"></span>
			</div>
			{#if !editing && !loading}
				<div class="mt-0.5 truncate text-xs text-gray-500" title={connectionLabel ?? ''}>
					{connectionLabel || $i18n.t('Select a connection')}
				</div>
			{/if}
		</button>
		{#if loading}<Spinner className="size-4" />
		{:else if !editing}
			<IconButton label={$i18n.t('Edit Connection')} disabled={!initialBilling} on:click={edit}>
				<Pencil className="size-4" />
			</IconButton>
		{/if}
	</div>
	{#if editing}
		<form class="mt-3 border-t border-gray-100 pt-3 dark:border-gray-800" on:submit|preventDefault={save}>
			<fieldset disabled={saving} class="min-w-0 space-y-3">
				<label class="flex min-w-0 flex-col gap-1.5 text-xs text-gray-500 dark:text-gray-400">
					<span>{$i18n.t('Connection')}</span>
					<Tooltip content={$i18n.t('Reuses this connection and its saved API key.')}>
						<select class={inputClass} bind:value={draft.connection_ref}
							required={draft.search.enabled || (draft.fetch.enabled && connections.length > 0)}>
							<option value="">{$i18n.t('Select a connection')}</option>
							{#each connections as connection (connection.ref)}
								<option value={connection.ref}>{connection.label}</option>
							{/each}
						</select>
					</Tooltip>
				</label>
				{#each tools as tool}
					<div class="settings-hover-row flex items-center justify-between gap-3 text-sm">
						<label id={`web-tool-${tool}`} for={`web-tool-${tool}-enabled`} class="flex items-center gap-2">
							{#if tool === 'search'}<Search className="size-4 text-gray-500" />
							{:else}<GlobeAlt className="size-4 text-gray-500" />{/if}
							<span>{tool === 'search' ? 'web_search' : 'web_fetch'}</span>
						</label>
						<Tooltip content={$i18n.t('Prices follow New API')}>
							<span class="ml-auto text-xs tabular-nums text-gray-500">{prices[tool]?.mode === 'request' ? `${prices[tool].request} / ${$i18n.t('per request')}` : $i18n.t('Price unavailable')}</span>
						</Tooltip>
						<Switch id={`web-tool-${tool}-enabled`} ariaLabelledbyId={`web-tool-${tool}`}
							bind:state={draft[tool].enabled} />
					</div>
					{#if tool === 'search'}
						<div class="grid grid-cols-2 gap-3">
							<label class="flex min-w-0 flex-col gap-1.5 text-xs text-gray-500 dark:text-gray-400">
								<Tooltip content={$i18n.t('Maximum results for each query. The model may request fewer.')}><span>{$i18n.t('Results per search')}</span></Tooltip>
								<input class={inputClass} type="number" min="1" max="20" step="1" required bind:value={draft.search.result_count} />
							</label>
							<label class="flex min-w-0 flex-col gap-1.5 text-xs text-gray-500 dark:text-gray-400">
								<Tooltip content={$i18n.t('Maximum waiting time for each search request.')}><span>{$i18n.t('Search timeout (seconds)')}</span></Tooltip>
								<input class={inputClass} type="number" min="5" max="180" step="1" required bind:value={draft.search.timeout_seconds} />
							</label>
						</div>
					{/if}
				{/each}
				{#if error}<div class="text-xs text-red-500" role="alert">{error}</div>{/if}
				<div class="flex justify-end gap-2 pt-1">
					<button type="button" class="rounded-lg px-3 py-2 text-sm hover:bg-gray-100 dark:hover:bg-gray-800"
						on:click={() => { editing = false; }}>{$i18n.t('Cancel')}</button>
					<button type="submit" class="flex items-center gap-2 rounded-lg bg-black px-3 py-2 text-sm text-white disabled:opacity-50 dark:bg-white dark:text-black">
						{#if saving}<Spinner className="size-4" />{/if}{$i18n.t('Apply')}
					</button>
				</div>
			</fieldset>
		</form>
	{:else if error}<div class="mt-2 text-xs text-red-500" role="alert">{error}</div>{/if}
</ConnectionCard>
