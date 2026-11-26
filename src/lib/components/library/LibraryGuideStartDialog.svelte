<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, onDestroy, onMount } from 'svelte';
	import { getModels } from '$lib/apis';
	import {
		createLibraryJob, estimateGuide, getLibrarySettings, saveLibrarySettings,
		type LibraryGuideQuote, type LibrarySettings
	} from '$lib/apis/library';
	import { formatCredit, formatCreditEstimate } from '$lib/utils/subscription';
	import { libraryTaskError } from '$lib/utils/library';
	import Selector from '$lib/components/common/Selector.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Info from '$lib/components/icons/InfoCircle.svelte';
	import Sparkles from '$lib/components/icons/Sparkles.svelte';
	import X from '$lib/components/icons/XMark.svelte';
	import LibraryBudgetDialog, { overBudget } from './LibraryBudgetDialog.svelte';
	import LibraryGuideModelFields, { guideModelOptions, savedGuideReasoningEffort } from './LibraryGuideModelFields.svelte';
	const i18n = getContext<Writable<I18n>>('i18n');

	export let paperIds: string[];
	/** Only these pages (zero-based), e.g. the pages a run did not finish. */
	export let pageIndices: number[] | null = null;
	export let subtitle = '';
	export let onClose: () => void;
	export let onStarted: (settings: LibrarySettings) => Promise<void> | void = () => {};

	// One paper lists the term tables of its own groups; several papers list all of them.
	const paperId = paperIds.length === 1 ? paperIds[0] : undefined;
	let settings: LibrarySettings | null = null;
	let models: ReturnType<typeof guideModelOptions> = [];
	let model = '';
	let reasoningEffort: string | null = null;
	let language = 'zh-CN';
	let mode: 'parallel' | 'serial' = localStorage.getItem('libraryGuideMode') === 'serial' ? 'serial' : 'parallel';
	let personal = true;
	let tablesOff = new Set<string>();
	type Quote = LibraryGuideQuote & { paperId: string };
	let estimates: Quote[] = [];
	let estimating = false;
	let controller: AbortController | null = null;
	let starting = false;
	let error = '';
	let quoteError = '';
	let showBudget = false;
	const credit = (value: number) => `${formatCreditEstimate(value)} ${$i18n.t('Credit')}`;
	const message = (reason: unknown) => $i18n.t(reason instanceof Error && 'status' in reason
		? reason.message : libraryTaskError(reason instanceof Error ? reason.message : String(reason)));
	const tableKey = (groupId: string, tableId: string) => `${groupId}:${tableId}`;
	function toggleTable(key: string) {
		tablesOff.has(key) ? tablesOff.delete(key) : tablesOff.add(key);
		tablesOff = tablesOff;
	}

	onMount(async () => {
		try {
			const [value, catalog] = await Promise.all([getLibrarySettings(localStorage.token, paperId), getModels(localStorage.token)]);
			models = guideModelOptions(catalog);
			settings = value;
			model = [value.translation_model_id, value.default_guide_model_id].find((id) => id && models.some((item) => item.value === id)) ?? models[0]?.value ?? '';
			reasoningEffort = savedGuideReasoningEffort(value, model);
			language = value.target_language || 'zh-CN';
			tablesOff = new Set(value.glossary_tables_off ?? []);
			personal = value.personal_glossary ?? true;
		} catch (reason) { error = message(reason); }
	});

	$: void estimate(paperIds, model, reasoningEffort, language, tablesOff, personal, pageIndices);
	async function estimate(ids: string[], id: string, effort: string | null, target: string, off: Set<string>, usePersonal: boolean, indices: number[] | null) {
		controller?.abort();
		estimates = [];
		quoteError = '';
		if (!id) { estimating = false; return; }
		const request = new AbortController(); controller = request;
		estimating = true;
		const results: Quote[] = [];
		const options = { model_id: id, reasoning_effort: effort, target_language: target, glossary_tables_off: [...off], personal_glossary: usePersonal, page_indices: indices };
		for (let index = 0; index < ids.length && !request.signal.aborted; index += 6) {
			results.push(...(await Promise.all(ids.slice(index, index + 6)
				.map((paperId) => estimateGuide(localStorage.token, paperId, options, request.signal)
					.then((value) => ({ ...value, paperId })).catch((reason) => {
						if (!request.signal.aborted) quoteError = message(reason);
						return null;
					}))))
				.filter((item): item is Quote => item !== null));
		}
		if (request.signal.aborted) return;
		estimates = results; estimating = false;
	}
	$: priced = estimates.filter((item) => item.estimate.available);
	$: pages = pageIndices?.length ?? estimates.reduce((sum, item) => sum + (item.estimate.pages ?? 0), 0);
	$: reusable = estimates.reduce((sum, item) => sum + (item.estimate.reusable ?? 0), 0);
	$: single = estimates.length === 1 ? estimates[0].estimate : null;
	$: citationRepairs = priced.filter(({ estimate }) => estimate.citation_repair_cost !== undefined).length;
	$: range = !priced.length || priced.length !== paperIds.length ? null
		: { low: priced.reduce((sum, item) => sum + (item.estimate.low ?? 0), 0), high: priced.reduce((sum, item) => sum + (item.estimate.high ?? 0), 0) };
	$: balance = estimates.find((item) => !item.paid_by_name)?.balance ?? null;
	$: payers = [...new Set(estimates.flatMap((item) => item.paid_by_name ? [item.paid_by_name] : []))];
	$: selfHigh = priced.filter((item) => !item.paid_by_name).reduce((sum, item) => sum + (item.estimate.high ?? 0), 0);
	$: sponsoredOver = estimates.some((item) => item.paid_by_name && item.over_budget);
	$: exceedsBalance = sponsoredOver || overBudget(selfHigh, balance);
	$: groupTables = (settings?.group_translation ?? []).flatMap((group) => (group.tables ?? [])
		.map((table) => ({ key: tableKey(group.group_id, table.id), group: group.name, name: table.name, count: Object.keys(table.terms).length })));
	$: personalCount = Object.keys(settings?.glossary ?? {}).length;

	async function start(confirmed = false) {
		if (!settings || !model || starting || quoteError) return;
		if (!confirmed && range && exceedsBalance) { showBudget = true; return; }
		starting = true; error = '';
		try {
			localStorage.setItem('libraryGuideMode', mode);
			const off = [...tablesOff];
			const savedOff = settings.glossary_tables_off ?? [];
			const savedModel = reasoningEffort === null ? (settings.translation_model_id ?? settings.default_guide_model_id) : settings.translation_model_id;
			// The choice becomes the saved default, so the reader and PDF export use this run's translation.
			const changes: Partial<LibrarySettings> = {
				...(model !== savedModel ? { translation_model_id: model } : {}),
				...(reasoningEffort !== (settings.guide_reasoning_effort ?? null) ? { guide_reasoning_effort: reasoningEffort } : {}),
				...(language !== settings.target_language ? { target_language: language } : {}),
				...(off.length !== savedOff.length || off.some((key) => !savedOff.includes(key)) ? { glossary_tables_off: off } : {}),
				...(personal !== (settings.personal_glossary ?? true) ? { personal_glossary: personal } : {})
			};
			const saved = Object.keys(changes).length ? await saveLibrarySettings(localStorage.token, changes, paperId) : settings;
			for (const id of paperIds) {
				const repairBudget = range ? priced.find((quote) => quote.paperId === id)?.estimate.citation_repair_cost : undefined;
				await createLibraryJob(localStorage.token, id, 'guide', model, {
					target_language: language, mode, reasoning_effort: reasoningEffort, glossary_tables_off: off, personal_glossary: personal,
					...(pageIndices ? { page_indices: pageIndices } : {}),
					...(repairBudget === undefined ? {} : { citation_repair_budget: repairBudget })
				});
			}
			await onStarted(saved);
			onClose();
		} catch (reason) { error = message(reason); }
		finally { starting = false; }
	}
	onDestroy(() => controller?.abort());
</script>

<form class="space-y-4 p-5 text-sm" on:submit|preventDefault={() => start()}>
	<div class="flex items-center justify-between gap-3"><h2 class="text-base font-medium">{$i18n.t('AI guide')}</h2><button type="button" class="rounded-lg p-1 hover:bg-gray-100 dark:hover:bg-gray-850" disabled={starting} aria-label={$i18n.t('Close')} on:click={onClose}><X className="size-4" /></button></div>
	{#if subtitle}<p class="-mt-2 truncate text-xs text-gray-500" title={subtitle}>{subtitle}</p>{/if}
	{#if !settings && !error}
		<div class="flex h-40 items-center justify-center"><Spinner className="size-4" /></div>
	{:else if settings}
		<LibraryGuideModelFields {models} bind:model bind:reasoningEffort
			reasoningOptions={settings.guide_reasoning_options} disabled={starting} />
		<div class="space-y-2"><span>{$i18n.t('Target language')}</span><Selector bind:value={language} searchEnabled={false} items={[{ value: 'zh-CN', label: '简体中文' }, { value: 'en', label: 'English' }]} ariaLabel={$i18n.t('Target language')} /></div>
		{#if personalCount || groupTables.length}
			<fieldset class="space-y-2"><legend class="mb-2">{$i18n.t('Term tables')}</legend>
				<div class="max-h-44 overflow-y-auto rounded-xl bg-gray-50 py-1 dark:bg-gray-850">
					{#if personalCount}
						<label class="flex h-9 cursor-pointer items-center gap-2.5 px-3 text-xs">
							<input type="checkbox" class="size-3.5 accent-gray-900 dark:accent-white" bind:checked={personal} />
							<span class="min-w-0 flex-1 truncate" class:text-gray-400={!personal}>{$i18n.t('My glossary')}</span>
							<span class="tabular-nums text-gray-400">{personalCount}</span>
						</label>
					{/if}
					{#each groupTables as table (table.key)}
						<label class="flex h-9 cursor-pointer items-center gap-2.5 px-3 text-xs">
							<input type="checkbox" class="size-3.5 accent-gray-900 dark:accent-white" checked={!tablesOff.has(table.key)} on:change={() => toggleTable(table.key)} />
							<span class="min-w-0 flex-1 truncate" class:text-gray-400={tablesOff.has(table.key)} title="{table.group} · {table.name || $i18n.t('Group glossary')}">{table.name || $i18n.t('Group glossary')}<span class="ml-1.5 text-gray-400">{table.group}</span></span>
							<span class="tabular-nums text-gray-400">{table.count}</span>
						</label>
					{/each}
				</div>
			</fieldset>
		{/if}
		<SegmentedControl>
			<Tooltip content={$i18n.t('Parallel: four pages at a time, fastest. A sentence split across two pages is handled by each page separately, so the join is occasionally less smooth.')}><button type="button" aria-pressed={mode === 'parallel'} on:click={() => mode = 'parallel'}>{$i18n.t('Parallel')}</button></Tooltip>
			<Tooltip content={$i18n.t('Serial: one page after another, each continuing from the end of the previous page, so sentences across pages read better. Takes about three to four times longer; the cost is about the same.')}><button type="button" aria-pressed={mode === 'serial'} on:click={() => mode = 'serial'}>{$i18n.t('Serial')}</button></Tooltip>
		</SegmentedControl>
		<div class="min-h-[4.5rem] rounded-xl bg-gray-50 p-3 text-xs dark:bg-gray-850" aria-busy={estimating}>
			{#if estimating && !estimates.length}<div class="flex h-12 items-center justify-center"><Spinner className="size-3.5" /></div>
			{:else if range}
				<div class="flex items-baseline justify-between"><span class="font-medium text-gray-900 dark:text-gray-100">{$i18n.t('Estimated cost')}</span><span class="text-sm font-medium tabular-nums text-gray-900 dark:text-gray-100">{formatCreditEstimate(range.low, range.high)} {$i18n.t('Credit')}</span></div>
				<p class="mt-1.5 text-gray-500">{$i18n.t('{{count}} pages', { count: pages })}{#if reusable} · {$i18n.t('{{count}} reused free', { count: reusable })}{/if}{#if single?.page_cost} · {$i18n.t('about {{cost}} per page', { cost: credit(single.page_cost) })}{/if}</p>
				{#if citationRepairs}<p class="mt-1 text-gray-500">{$i18n.t('Includes up to {{count}} citation translation repairs', { count: citationRepairs })}</p>{/if}
				{#if overBudget(selfHigh, balance)}<p class="mt-1 text-amber-600 dark:text-amber-400">{$i18n.t('Balance {{balance}}', { balance: `${formatCredit(balance)} ${$i18n.t('Credit')}` })}</p>
				{:else}<p class="mt-1 flex items-center gap-1 text-gray-400">{$i18n.t(single?.samples ? 'Based on what this model actually cost recently' : 'Based on the model’s published price')}
					{#if single?.paper_cost}<Tooltip content={$i18n.t('Record, summary and graph about {{paper}}.', { paper: credit(single.paper_cost) })}><Info className="size-3.5" /></Tooltip>{/if}</p>{/if}
			{:else}<p class="text-gray-500">{$i18n.t('{{count}} pages', { count: pages })} · {$i18n.t('No price is available for this model yet. The cost is shown here when the run finishes.')}</p>{/if}
			{#each payers as name}<p class="mt-1 text-gray-500">{$i18n.t('Paid by PI {{name}} for the group', { name })}</p>{/each}
		</div>
	{/if}
	{#if error}<p class="text-xs text-red-500" role="alert">{error}</p>{/if}
	{#if quoteError}<p class="text-xs text-red-500" role="alert">{quoteError}</p>{/if}
	<div class="flex justify-end gap-2"><button type="button" class="rounded-lg px-3 py-2 hover:bg-gray-100 dark:hover:bg-gray-850" disabled={starting} on:click={onClose}>{$i18n.t('Cancel')}</button><button type="submit" class="flex items-center gap-2 rounded-lg bg-gray-900 px-3 py-2 text-white disabled:opacity-50 dark:bg-white dark:text-gray-900" disabled={starting || estimating || !settings || !model || !!quoteError}>{#if starting}<Spinner className="size-3.5" />{:else}<Sparkles className="size-3.5" />{/if}{$i18n.t('Start AI guide')}</button></div>
</form>
<LibraryBudgetDialog bind:show={showBudget} low={range?.low ?? null} high={range?.high ?? null} balance={sponsoredOver ? null : balance} onContinue={() => start(true)} />
