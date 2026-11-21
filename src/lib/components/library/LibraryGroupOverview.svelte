<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext } from 'svelte';
	import { toast } from 'svelte-sonner';
	import dayjs from 'dayjs';
	import isoWeek from 'dayjs/plugin/isoWeek';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import Selector from '$lib/components/common/Selector.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import LibraryTagEditor from './LibraryTagEditor.svelte';
	import LibraryOutputTag, { outputRoleLabels } from './LibraryOutputTag.svelte';
	import LibraryGroupAnalysis from './LibraryGroupAnalysis.svelte';
	import LibraryKeywordGraph from './LibraryKeywordGraph.svelte';
	import {
		getGroupRelation, getGroupStats, getOutputStats, saveGroupSettings, type LibraryGroupKeyword,
		type LibraryGroupOutputStats, type LibraryGroupRanked, type LibraryGroupRelation, type LibraryGroupSettings,
		type LibraryGroupShareType, type LibraryGroupStats, type LibraryGroupStatsPeriod, type LibraryGroupTypeSplit
	} from '$lib/apis/library';

	export let groupId: string;
	export let manager = false;
	export let affiliationKeywords: string[] = [];
	export let onKeywordsSaved: (settings: LibraryGroupSettings) => void = () => {};
	export let onOpenShare: ((shareId: string) => void) | undefined = undefined;

	const i18n = getContext<Writable<I18n>>('i18n');
	dayjs.extend(isoWeek);
	const periods = [['1w', 'This week'], ['2w', 'Last 2 weeks'], ['4w', 'Last 4 weeks'], ['all', 'All time'], ['custom_weeks', 'Custom period']] as const;
	const roles = ['led', 'participated'] as const;
	const typeLabels: Record<LibraryGroupShareType, string> = { journalArticle: 'Journal', conferencePaper: 'Conference', preprint: 'Preprint', other: 'Other' };
	const typeColors: Record<LibraryGroupShareType, string> = { journalArticle: 'var(--journal)', conferencePaper: 'var(--conference)', preprint: 'var(--preprint)', other: 'var(--other)' };
	// Labels inside a filled block take white or near-black by the fill's lightness.
	const typeInk: Record<LibraryGroupShareType, string> = { journalArticle: 'text-white', conferencePaper: 'text-white', preprint: 'text-gray-900', other: 'text-gray-900' };
	const positionParts = [['first', 'First author', 'var(--journal)'], ['co_first', 'Co-first author', 'var(--preprint)'],
		['corresponding', 'Corresponding author', 'var(--conference)'], ['other', 'Other position', 'var(--other)']] as const;
	const roleColors = { led: 'var(--led)', participated: 'var(--participated)' } as const;

	let period: LibraryGroupStatsPeriod = '1w';
	let customStart = '';
	let customEnd = '';
	let stats: LibraryGroupStats | null = null;
	let loading = false;
	let failed = false;
	let request = 0;
	let outputYear = '';
	let outputs: LibraryGroupOutputStats | null = null;
	let outputsLoading = false;
	let outputsFailed = false;
	let outputRequest = 0;
	let relation: LibraryGroupRelation | null = null;
	let relationFailed = false;
	let relationRequest = 0;
	let relationScale: 'years' | 'months' = 'years';
	let editingKeywords = false;
	let keywordDraft: string[] = [];
	let savingKeywords = false;
	let outputsVisible = false;
	let relationVisible = false;

	function whenNear(node: HTMLElement, loadSection: () => void) {
		if (typeof IntersectionObserver === 'undefined') {
			loadSection();
			return;
		}
		const observer = new IntersectionObserver(entries => {
			if (entries.some(entry => entry.isIntersecting)) {
				observer.disconnect();
				loadSection();
			}
		}, { rootMargin: '150px 0px' });
		observer.observe(node);
		return { destroy: () => observer.disconnect() };
	}

	function weekValue(date: string) {
		const day = dayjs(date);
		return `${day.isoWeekYear()}-W${String(day.isoWeek()).padStart(2, '0')}`;
	}

	function choosePeriod(value: LibraryGroupStatsPeriod) {
		// A custom range starts from the dates on screen.
		if (value === 'custom_weeks' && !customStart) {
			const today = new Date(Date.now() + 8 * 3600_000).toISOString().slice(0, 10);
			customStart = weekValue(stats?.range.start_date ?? today);
			customEnd = weekValue(stats?.range.end_date ?? today);
		}
		period = value;
	}

	async function load(id: string, value: LibraryGroupStatsPeriod, start: string, end: string) {
		const current = ++request;
		if (value === 'custom_weeks' && !(start && end && start <= end)) {
			loading = false; stats = null; failed = false;
			return;
		}
		loading = true;
		failed = false;
		try {
			const result = await getGroupStats(localStorage.token, id, value, { start, end });
			if (current === request) stats = result;
		} catch (error) {
			console.error(error);
			if (current === request) failed = true;
		} finally {
			if (current === request) loading = false;
		}
	}
	async function loadOutputs(id: string, year: string) {
		const current = ++outputRequest;
		outputsLoading = true;
		outputsFailed = false;
		try {
			const result = await getOutputStats(localStorage.token, id, year ? Number(year) : null);
			if (current === outputRequest) outputs = result;
		} catch {
			if (current === outputRequest) outputsFailed = true;
		} finally {
			if (current === outputRequest) outputsLoading = false;
		}
	}
	async function loadRelation(id: string) {
		const current = ++relationRequest;
		relationFailed = false;
		relation = null;
		try {
			const result = await getGroupRelation(localStorage.token, id);
			if (current === relationRequest) relation = result;
		} catch {
			if (current === relationRequest) relationFailed = true;
		}
	}

	$: void load(groupId, period, customStart, customEnd);
	$: if (outputsVisible) void loadOutputs(groupId, outputYear);
	$: if (relationVisible) void loadRelation(groupId);

	async function saveKeywords() {
		savingKeywords = true;
		try {
			const settings = await saveGroupSettings(localStorage.token, groupId, { affiliation_keywords: keywordDraft });
			onKeywordsSaved(settings);
			editingKeywords = false;
			void loadOutputs(groupId, outputYear);
		} catch (reason) {
			toast.error($i18n.t(reason instanceof Error ? reason.message : String(reason)));
		} finally {
			savingKeywords = false;
		}
	}
	function editKeywords(next: string[]) {
		if (next.length > 10) toast.error($i18n.t('Use up to 10 affiliation keywords.'));
		else keywordDraft = next;
	}

	const zh = () => $i18n.language?.startsWith('zh');
	const keywordLabel = (item: Pick<LibraryGroupKeyword, 'name' | 'translation'>) => item.translation && zh() ? item.translation : item.name;
	const yearLabel = (label: string) => (label === 'earlier' ? $i18n.t('Earlier') : label);
	const percent = (share: number) => (share > 0 && share < 0.01 ? '<1%' : `${Math.round(share * 100)}%`);
	const ratio = (count: number, total: number) => (total ? count / total : 0);
	const peak = (...values: number[]) => Math.max(1, ...values);
	const roleParts = (row: { led: number; participated: number }) =>
		roles.map((role) => ({ name: $i18n.t(outputRoleLabels[role]), value: row[role], color: roleColors[role] }));

	$: rangeStart = stats?.range.start_date ?? '';
	$: rangeEnd = stats?.range.end_date ?? '';
	$: venuePeak = peak(...[...(stats?.journals ?? []), ...(stats?.conferences ?? [])].map((item) => item.count));
	$: yearRows = (stats?.years ?? []).map((row) => ({ label: yearLabel(row.label), title: `${yearLabel(row.label)} · ${row.count} · ${percent(row.share)}`,
		parts: [{ name: $i18n.t('Papers shared'), value: row.count, color: 'var(--papers)' }] }));
	$: weekly = Boolean(stats?.weekly?.length);
	$: trend = weekly ? stats!.weekly!.map(week => ({ label: `${week.start} – ${week.end}`, count: week.shares }))
		: (stats?.daily ?? []).map(day => ({ label: day.date, count: day.shares }));
	$: trendPeak = peak(...trend.map((item) => item.count));
	$: yearItems = [{ value: '', label: $i18n.t('All years') }, ...(outputs?.years ?? []).map((year) => ({ value: String(year), label: String(year) }))];
	$: outputRows = outputs ? (outputs.year
		? outputs.by_month.map((row) => ({ label: String(row.month), title: `${outputs?.year}-${String(row.month).padStart(2, '0')}`, parts: roleParts(row) }))
		: outputs.by_year.map((row) => ({ label: yearLabel(row.label), title: yearLabel(row.label), parts: roleParts(row) }))) : [];
	$: outputPeak = peak(...outputRows.map((row) => row.parts.reduce((sum, part) => sum + part.value, 0)));
	$: rolePeak = outputs ? peak(...roles.flatMap((role) => (['venues', 'institutions', 'keywords'] as const).flatMap((field) =>
		(outputs!.by_role[role][field] ?? []).map((item) => item.count)))) : 1;
	$: relationRows = relation ? (relationScale === 'years' ? relation.years.map((row) => ({ label: String(row.year), title: String(row.year), row }))
		: relation.months.map((row) => ({ label: row.month.slice(2), title: row.month, row }))).map(({ label, title, row }) => ({
		label, title, parts: [{ name: $i18n.t('Shared papers'), value: row.shares, color: 'var(--shared)' }, { name: $i18n.t('Group papers'), value: row.outputs, color: 'var(--led)' }]
	})) : [];
	$: relationPeak = peak(...relationRows.flatMap((row) => row.parts.map((part) => part.value)));
</script>

{#snippet retrySection(retry: () => void)}
	<div class="flex min-h-40 flex-col items-center justify-center gap-2 text-sm text-gray-500">
		<span role="status">{$i18n.t('Could not load this section')}</span>
		<button type="button" class="rounded-lg px-3 py-1 text-xs text-blue-600 hover:bg-blue-500/10 dark:text-blue-400" on:click={retry}>{$i18n.t('Retry')}</button>
	</div>
{/snippet}

<!-- Ranked horizontal bars: one series on a shared scale, the count and share at the tip. -->
{#snippet bars(title: string, items: { name: string; count: number; share?: number }[], color: string, scale: number, empty: string)}
	<div class="overview-card rounded-xl border border-gray-100 p-3 dark:border-gray-850">
		<h4 class="text-xs font-medium text-gray-500">{title}</h4>
		<ol class="mt-3 min-h-0 flex-1 space-y-2 overflow-y-auto">
			{#each items as item, index (index)}
				<li class="grid h-4 grid-cols-[minmax(0,2fr)_minmax(0,3fr)_4.5rem] items-center gap-2 text-xs">
					<span class="truncate text-gray-800 dark:text-gray-200" title={item.name}>{item.name}</span>
					<span class="h-2" aria-hidden="true"><span class="block h-full rounded-r" style:background-color={color} style:width={`${(item.count / scale) * 100}%`}></span></span>
					<span class="text-right tabular-nums text-gray-700 dark:text-gray-300">{item.count}{#if item.share !== undefined}<span class="ml-1.5 inline-block w-8 text-gray-400">{percent(item.share)}</span>{/if}</span>
				</li>
			{:else}
				<li class="flex h-full items-center justify-center text-xs text-gray-400">{empty}</li>
			{/each}
		</ol>
	</div>
{/snippet}
<!-- Columns from one baseline: stacked parts with 2px gaps, or side by side. -->
{#snippet columns(rows: { label: string; title: string; parts: { name: string; value: number; color: string }[] }[], scale: number, grouped: boolean, label: string)}
	<ol class="mt-3 flex h-36 items-end gap-1.5 text-center text-xs tabular-nums" aria-label={label}>
		{#each rows as row (row.title)}
			{@const total = row.parts.reduce((sum, part) => sum + part.value, 0)}
			<li class="min-w-0 max-w-14 flex-1">
				<Tooltip className="block" content={`${row.title} · ${row.parts.map((part) => `${part.name} ${part.value}`).join(' · ')}`} allowHTML={false}>
					{#if grouped}
						<div class="mx-auto flex h-28 max-w-10 items-end gap-[2px]" aria-hidden="true">
							{#each row.parts as part (part.name)}
								<div class="flex h-full min-w-0 flex-1 flex-col justify-end">
									<span class="text-[10px] text-gray-500">{part.value || ''}</span>
									<span class="block w-full rounded-t" style:background-color={part.color} style:height={`${(part.value / scale) * 80}%`}></span>
								</div>
							{/each}
						</div>
					{:else}
						<div class="h-4 text-gray-700 dark:text-gray-300">{total || ''}</div>
						<div class="mx-auto flex h-24 max-w-6 flex-col-reverse gap-[2px]" aria-hidden="true">
							{#each row.parts as part (part.name)}{#if part.value}<span class="block w-full rounded-t" style:background-color={part.color} style:height={`${(part.value / scale) * 100}%`}></span>{/if}{/each}
						</div>
					{/if}
					<div class="mt-1 truncate border-t border-gray-200 pt-1 text-gray-500 dark:border-gray-700">{row.label}</div>
				</Tooltip>
			</li>
		{:else}
			<li class="flex h-full flex-1 items-center justify-center text-gray-400">{$i18n.t('No papers yet.')}</li>
		{/each}
	</ol>
{/snippet}
<!-- A whole split into parts: each part's share inside when it fits, counts in the legend. -->
{#snippet split(types: LibraryGroupTypeSplit, label: string, compact: boolean)}
	<div class="flex {compact ? 'h-5' : 'h-7'} gap-[2px]" role="img" aria-label={`${label}: ${types.map((item) => `${$i18n.t(typeLabels[item.type])} ${item.count} (${percent(item.share)})`).join(', ')}`}>
		{#each types.filter((item) => item.count) as item (item.type)}
			<div class="h-full min-w-0" style:flex={`${item.count} 1 0`}>
				<Tooltip className="block h-full" content={`${$i18n.t(typeLabels[item.type])} · ${item.count} · ${percent(item.share)}`}>
					<span class="flex h-full items-center rounded px-1.5 text-[11px] font-medium {typeInk[item.type]}" style:background-color={typeColors[item.type]}>{item.share >= 0.12 ? percent(item.share) : ''}</span>
				</Tooltip>
			</div>
		{:else}
			<span class="h-full flex-1 rounded bg-gray-100 dark:bg-gray-850"></span>
		{/each}
	</div>
{/snippet}
{#snippet typeLegend(types: LibraryGroupTypeSplit)}
	<ul class="mt-3 grid grid-cols-2 gap-x-4 gap-y-1.5 text-xs">
		{#each types as item (item.type)}
			<li class="flex items-center gap-1.5">
				<span class="size-2.5 shrink-0 rounded-sm" style:background-color={typeColors[item.type]}></span>
				<span class="text-gray-700 dark:text-gray-300">{$i18n.t(typeLabels[item.type])}</span>
				<span class="ml-auto tabular-nums text-gray-700 dark:text-gray-300">{item.count}</span>
				<span class="w-9 text-right tabular-nums text-gray-400">{percent(item.share)}</span>
			</li>
		{/each}
	</ul>
{/snippet}
{#snippet legend(items: [string, string][])}
	<ul class="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-gray-500">
		{#each items as [label, color] (label)}<li class="flex items-center gap-1.5"><span class="size-2.5 rounded-sm" style:background-color={color}></span>{label}</li>{/each}
	</ul>
{/snippet}
{#snippet ranked(title: string, items: LibraryGroupRanked[], color: string)}
	<div>
		<h5 class="mb-1.5 text-xs text-gray-500">{title}</h5>
		<ol class="min-h-[6.5rem] space-y-1.5">
			{#each items as item (item.name)}
				<li class="grid h-4 grid-cols-[minmax(0,2fr)_minmax(0,2fr)_1.5rem] items-center gap-2 text-xs">
					<span class="truncate text-gray-800 dark:text-gray-200" title={item.name}>{item.name}</span>
					<span class="h-2" aria-hidden="true"><span class="block h-full rounded-r" style:background-color={color} style:width={`${(item.count / rolePeak) * 100}%`}></span></span>
					<span class="text-right tabular-nums text-gray-700 dark:text-gray-300">{item.count}</span>
				</li>
			{:else}<li class="text-xs text-gray-400">–</li>{/each}
		</ol>
	</div>
{/snippet}

<div class="overview w-full space-y-10 text-sm">
	<LibraryGroupAnalysis {groupId} {manager} />

	<section class="space-y-4" aria-labelledby="group-sharing">
		<div class="flex flex-wrap items-center gap-x-3 gap-y-2">
			<h3 id="group-sharing" class="text-base font-semibold">{$i18n.t('Sharing')}</h3>
			<SegmentedControl busy={loading}>
				{#each periods as [value, label] (value)}
					<button type="button" aria-pressed={period === value} on:click={() => choosePeriod(value)}>{$i18n.t(label)}</button>
				{/each}
			</SegmentedControl>
			<!-- The dates always show; only a custom range can be edited. -->
			<div class="flex items-center gap-1.5 text-xs text-gray-500 tabular-nums">
				{#if period === 'custom_weeks'}
					<input type="week" bind:value={customStart} max={customEnd || undefined} aria-label={$i18n.t('Start week')} class="w-32 rounded-lg bg-gray-50 px-2 py-1 text-gray-700 outline-none dark:bg-gray-850 dark:text-gray-200" />
					<span>–</span>
					<input type="week" bind:value={customEnd} min={customStart || undefined} aria-label={$i18n.t('End week')} class="w-32 rounded-lg bg-gray-50 px-2 py-1 text-gray-700 outline-none dark:bg-gray-850 dark:text-gray-200" />
				{:else}
					<input type="date" value={rangeStart} disabled aria-label={$i18n.t('From')} class="w-32 rounded-lg bg-transparent px-2 py-1 text-gray-500" />
					<span>–</span>
					<input type="date" value={rangeEnd} disabled aria-label={$i18n.t('To')} class="w-32 rounded-lg bg-transparent px-2 py-1 text-gray-500" />
				{/if}
			</div>
			<span class="size-3.5">{#if loading}<Spinner className="size-3.5" />{/if}</span>
		</div>
		{#if period === 'custom_weeks' && !(customStart && customEnd && customStart <= customEnd)}
			<p class="py-3 text-xs text-gray-500">{$i18n.t('Choose a valid week range')}</p>
		{:else if failed || !stats}
			<div class="flex min-h-[36rem] items-center justify-center">
				{#if failed}
					<div class="flex flex-col items-center gap-2 text-sm text-gray-500">
						{$i18n.t('Could not load the overview')}
						<button type="button" class="rounded-lg px-3 py-1 text-xs font-medium text-blue-600 hover:bg-blue-500/10 dark:text-blue-400" on:click={() => load(groupId, period, customStart, customEnd)}>{$i18n.t('Retry')}</button>
					</div>
				{:else}<Spinner />{/if}
			</div>
		{:else}
			<div class="space-y-4 transition-opacity" class:opacity-60={loading}>
				<div class="grid gap-4 lg:grid-cols-2">
					<div class="overview-card overflow-y-auto rounded-xl border border-gray-100 p-3 dark:border-gray-850">
						<div class="flex items-baseline gap-4">
							<div><span class="text-2xl font-semibold tabular-nums">{stats.shares}</span><span class="ml-1 text-xs text-gray-500">{$i18n.t('papers shared')}</span></div>
							<div><span class="text-2xl font-semibold tabular-nums">{stats.sharers}</span><span class="ml-1 text-xs text-gray-500">{$i18n.t('members shared')}</span></div>
						</div>
						<h4 class="mb-2 mt-5 text-xs font-medium text-gray-500">{$i18n.t('Venue type')}</h4>
						{@render split(stats.types, $i18n.t('Venue type'), false)}
						{@render typeLegend(stats.types)}
					</div>
					<div class="overview-card rounded-xl border border-gray-100 p-3 dark:border-gray-850">
						<h4 class="text-xs font-medium text-gray-500">{$i18n.t(weekly ? 'Shares per week' : 'Shares per day')}</h4>
						<ol class="mt-3 flex min-h-0 flex-1 items-end gap-[2px]" aria-label={$i18n.t(weekly ? 'Shares per week' : 'Shares per day')}>
							{#each trend as item (item.label)}
								<li class="h-full min-w-0 flex-1">
									<Tooltip className="flex h-full items-end" content={`${item.label} · ${item.count}`} allowHTML={false}>
										<span class="mx-auto block w-3/4 max-w-7 rounded-t {item.count ? '' : 'bg-gray-100 dark:bg-gray-850'}" style:background-color={item.count ? 'var(--papers)' : undefined} style:height={item.count ? `${(item.count / trendPeak) * 90}%` : '2px'}></span>
									</Tooltip>
								</li>
							{/each}
						</ol>
						<div class="mt-1 flex justify-between text-[10px] tabular-nums text-gray-400"><span>{stats.range.start_date.slice(5)}</span><span>{stats.range.end_date.slice(5)}</span></div>
					</div>
				</div>
				<div class="grid gap-4 lg:grid-cols-2">
					{@render bars($i18n.t('Top journals'), stats.journals, 'var(--journal)', venuePeak, $i18n.t('No journal papers in this period.'))}
					{@render bars($i18n.t('Top conferences'), stats.conferences, 'var(--conference)', venuePeak, $i18n.t('No conference papers in this period.'))}
				</div>
				<div class="grid gap-4 lg:grid-cols-2">
					<div class="rounded-xl border border-gray-100 p-3 dark:border-gray-850">
						<h4 class="text-xs font-medium text-gray-500">{$i18n.t('Publication years')}</h4>
						{@render columns(yearRows, peak(...stats.years.map((row) => row.count)), false, $i18n.t('Publication years'))}
					</div>
					<div class="overview-card rounded-xl border border-gray-100 p-3 dark:border-gray-850">
						<h4 class="text-xs font-medium text-gray-500">{$i18n.t('Keyword co-occurrence')}</h4>
						{#if stats.keywords.length}<LibraryKeywordGraph keywords={stats.keywords} edges={stats.keyword_edges ?? []} />
						{:else}<div class="flex min-h-0 flex-1 items-center justify-center text-xs text-gray-400">{$i18n.t('No keyword relationships yet.')}</div>{/if}
					</div>
				</div>
			</div>
		{/if}
	</section>

	<section use:whenNear={() => (outputsVisible = true)} class="space-y-4 border-t border-gray-100 pt-6 dark:border-gray-850" aria-labelledby="group-outputs">
		<div class="flex flex-wrap items-center gap-x-3 gap-y-2">
			<h3 id="group-outputs" class="text-base font-semibold">{$i18n.t('Group papers')}</h3>
			<div class="w-32"><Selector bind:value={outputYear} items={yearItems} searchEnabled={false} triggerClassName="!rounded-lg !px-2.5 [&>*]:!text-xs" ariaLabel={$i18n.t('Publication year')} placeholder={$i18n.t('All years')} /></div>
			<span class="size-3.5">{#if outputsLoading}<Spinner className="size-3.5" />{/if}</span>
			<div class="ml-auto flex min-h-7 min-w-0 flex-wrap items-center gap-1.5 text-xs text-gray-500">
				{#if editingKeywords}
					<div class="w-72"><LibraryTagEditor values={keywordDraft} disabled={savingKeywords} onChange={editKeywords} /></div>
					<button type="button" class="rounded-lg px-2.5 py-1 hover:bg-gray-100 dark:hover:bg-gray-850" on:click={() => (editingKeywords = false)}>{$i18n.t('Cancel')}</button>
					<button type="button" class="flex items-center gap-1.5 rounded-lg bg-gray-900 px-2.5 py-1 text-white disabled:opacity-50 dark:bg-white dark:text-gray-900" disabled={savingKeywords} on:click={saveKeywords}>{#if savingKeywords}<Spinner className="size-3" />{/if}{$i18n.t('Save')}</button>
				{:else}
					<Tooltip content={$i18n.t('Adding a group paper preselects the authors whose affiliation contains one of these keywords. Co-author affiliations without them count as collaborating institutions.')}><span>{$i18n.t('Affiliation keywords')}</span></Tooltip>
					{#each affiliationKeywords as keyword (keyword)}<span class="rounded-md bg-gray-100 px-1.5 py-0.5 text-gray-700 dark:bg-gray-850 dark:text-gray-300">{keyword}</span>{:else}<span>–</span>{/each}
					{#if manager}<button type="button" class="rounded-lg px-2 py-0.5 text-blue-600 hover:bg-blue-500/10 dark:text-blue-400" on:click={() => { keywordDraft = [...affiliationKeywords]; editingKeywords = true; }}>{$i18n.t('Edit')}</button>{/if}
				{/if}
			</div>
		</div>
		{#if outputsFailed}
			{@render retrySection(() => loadOutputs(groupId, outputYear))}
		{:else if !outputs}
			<div class="flex min-h-40 items-center justify-center"><Spinner /></div>
		{:else if !outputs.total}
			<div class="flex min-h-24 items-center justify-center rounded-xl border border-dashed border-gray-200 px-4 text-center text-xs text-gray-500 dark:border-gray-800">
				<p>{$i18n.t('No group papers yet. Add the group’s own publications from the Papers tab.')}</p>
			</div>
		{:else}
			<div class="space-y-4 transition-opacity" class:opacity-60={outputsLoading}>
				<div class="flex flex-wrap items-baseline gap-x-6 gap-y-1">
					<div><span class="text-2xl font-semibold tabular-nums">{outputs.total}</span><span class="ml-1 text-xs text-gray-500">{$i18n.t('Group papers')}</span></div>
					{#each roles as role (role)}
						<div class="flex items-baseline gap-1.5"><span class="size-2.5 self-center rounded-sm" style:background-color={roleColors[role]}></span><span class="text-xs text-gray-500">{$i18n.t(outputRoleLabels[role])}</span><span class="text-lg font-semibold tabular-nums">{outputs[role]}</span><span class="text-xs tabular-nums text-gray-400">{percent(ratio(outputs[role], outputs.total))}</span></div>
					{/each}
					<div class="ml-auto text-xs tabular-nums text-gray-500">{$i18n.t('Translated')} {outputs.coverage.translated}/{outputs.total} · {$i18n.t('AI guide')} {outputs.coverage.guided}/{outputs.total}</div>
				</div>
				<div class="rounded-xl border border-gray-100 p-3 dark:border-gray-850">
					<div class="flex flex-wrap items-center justify-between gap-2">
						<h4 class="text-xs font-medium text-gray-500">{outputs.year ? $i18n.t('By month') : $i18n.t('By year')}</h4>
						{@render legend(roles.map((role) => [$i18n.t(outputRoleLabels[role]), roleColors[role]]))}
					</div>
					{@render columns(outputRows, outputPeak, false, outputs.year ? $i18n.t('By month') : $i18n.t('By year'))}
				</div>
				<div class="grid gap-4 md:grid-cols-2">
					{#each roles as role (role)}
						{@const side = outputs.by_role[role]}
						{@const placed = Object.values(side.positions).reduce((sum, value) => sum + value, 0)}
						<div class="space-y-4 rounded-xl border border-gray-100 p-3 dark:border-gray-850">
							<div class="flex items-center gap-2"><LibraryOutputTag {role} /><span class="text-sm font-medium tabular-nums">{side.total}</span></div>
							<div>
								<h5 class="mb-1.5 text-xs text-gray-500">{$i18n.t('Venue type')}</h5>
								{@render split(side.types, $i18n.t(outputRoleLabels[role]), true)}
							</div>
							<div>
								<h5 class="mb-1.5 text-xs text-gray-500">{$i18n.t('Member author positions')}</h5>
								<Tooltip className="flex h-5 gap-[2px]" content={positionParts.map(([key, label]) => `${$i18n.t(label)} ${side.positions[key]}`).join(' · ')}>
									{#each positionParts as [key, , color] (key)}
										{#if side.positions[key]}<span class="flex h-full items-center rounded px-1 text-[11px] font-medium {key === 'first' || key === 'corresponding' ? 'text-white' : 'text-gray-900'}" style:flex={`${side.positions[key]} 1 0`} style:background-color={color}>{side.positions[key] / placed >= 0.15 ? side.positions[key] : ''}</span>{/if}
									{:else}<span class="h-full flex-1 rounded bg-gray-100 dark:bg-gray-850"></span>{/each}
								</Tooltip>
								<div class="mt-1.5">{@render legend(positionParts.map(([, label, color]) => [$i18n.t(label), color]))}</div>
							</div>
							{@render ranked($i18n.t('Venues'), side.venues, roleColors[role])}
							{@render ranked($i18n.t('Collaborating institutions'), side.institutions, roleColors[role])}
							{@render ranked($i18n.t('Keywords'), side.keywords, roleColors[role])}
						</div>
					{/each}
				</div>
				<div class="grid gap-4 lg:grid-cols-2">
					<div class="rounded-xl border border-gray-100 p-3 dark:border-gray-850">
						<h4 class="text-xs font-medium text-gray-500">{$i18n.t('Member authors')}</h4>
						<div class="mt-1 max-h-64 overflow-auto">
							<table class="w-full text-left text-sm">
								<thead class="sticky top-0 bg-white text-xs text-gray-500 dark:bg-gray-900">
									<tr class="border-b border-gray-100 dark:border-gray-850">
										<th class="py-2 pr-3 font-medium">{$i18n.t('Name')}</th>
										<th class="w-16 py-2 pr-3 text-right font-medium">{$i18n.t(outputRoleLabels.led)}</th>
										<th class="w-16 py-2 pr-3 text-right font-medium">{$i18n.t(outputRoleLabels.participated)}</th>
										<th class="w-20 py-2 pr-3 text-right font-medium">{$i18n.t('First author')}</th>
										<th class="w-20 py-2 text-right font-medium">{$i18n.t('Corresponding author')}</th>
									</tr>
								</thead>
								<tbody>
									{#each outputs.authors as person (person.name)}
										<tr class="border-b border-gray-50 tabular-nums dark:border-gray-850/60">
											<td class="max-w-40 truncate py-1.5 pr-3 font-medium" title={person.name}>{person.name}</td>
											<td class="py-1.5 pr-3 text-right">{person.led}</td>
											<td class="py-1.5 pr-3 text-right">{person.participated}</td>
											<td class="py-1.5 pr-3 text-right text-gray-500">{person.first}</td>
											<td class="py-1.5 text-right text-gray-500">{person.corresponding}</td>
										</tr>
									{:else}
										<tr><td colspan="5" class="py-6 text-center text-xs text-gray-400">{$i18n.t('Mark which authors are group members when adding a group paper.')}</td></tr>
									{/each}
								</tbody>
							</table>
						</div>
					</div>
					<div class="rounded-xl border border-gray-100 p-3 dark:border-gray-850">
						<h4 class="text-xs font-medium text-gray-500">{$i18n.t('Latest group papers')}</h4>
						<ol class="mt-2 max-h-64 overflow-auto">
							{#each outputs.latest as paper (paper.share_id)}
								<li>
									<button type="button" class="flex w-full items-baseline gap-3 rounded-lg px-1.5 py-1.5 text-left hover:bg-gray-50 disabled:hover:bg-transparent dark:hover:bg-gray-850" disabled={!onOpenShare} on:click={() => onOpenShare?.(paper.share_id)}>
										<LibraryOutputTag role={paper.role} authors={paper.member_authors} />
										<span class="min-w-0 flex-1 truncate" title={paper.title}>{paper.title}</span>
										<span class="max-w-[40%] shrink-0 truncate text-xs text-gray-500 tabular-nums">{[paper.venue, paper.published].filter(Boolean).join(' · ')}</span>
									</button>
								</li>
							{/each}
						</ol>
					</div>
				</div>
			</div>
		{/if}
	</section>

	<section use:whenNear={() => (relationVisible = true)} class="space-y-4 border-t border-gray-100 pt-6 dark:border-gray-850" aria-labelledby="group-relation">
		<h3 id="group-relation" class="text-base font-semibold">{$i18n.t('Sharing and our papers')}</h3>
		{#if relationFailed}
			{@render retrySection(() => loadRelation(groupId))}
		{:else if !relation}
			<div class="flex min-h-40 items-center justify-center"><Spinner /></div>
		{:else}
			<div class="rounded-xl border border-gray-100 p-3 dark:border-gray-850">
				<div class="flex flex-wrap items-center justify-between gap-2">
					<SegmentedControl>
						<button type="button" aria-pressed={relationScale === 'years'} on:click={() => (relationScale = 'years')}>{$i18n.t('By year')}</button>
						<button type="button" aria-pressed={relationScale === 'months'} on:click={() => (relationScale = 'months')}>{$i18n.t('Last 12 months')}</button>
					</SegmentedControl>
					{@render legend([[$i18n.t('Shared papers'), 'var(--shared)'], [$i18n.t('Group papers'), 'var(--led)']])}
				</div>
				<div class="max-w-full overflow-x-auto" class:relation-months={relationScale === 'months'}>
					{@render columns(relationRows, relationPeak, true, $i18n.t('Sharing and our papers'))}
				</div>
			</div>
			<div class="grid gap-4 lg:grid-cols-3">
				{#each [['Keywords in both collections', relation.overlap, 'Keywords found in both shared papers and group publications.'], ['Keywords rare in shared papers', relation.unread, 'Keywords in group publications that appear in at most one shared paper.']] as const as [title, items, hint] (title)}
					<div class="overview-card rounded-xl border border-gray-100 p-3 dark:border-gray-850">
						<Tooltip content={$i18n.t(hint)}><h4 class="text-xs font-medium text-gray-500">{$i18n.t(title)}</h4></Tooltip>
						{#if items.length}
							<div class="mt-3 grid grid-cols-[minmax(0,1fr)_3rem_3rem] gap-x-2 text-xs text-gray-400"><span></span><span class="text-right">{$i18n.t('Shared')}</span><span class="text-right">{$i18n.t('Ours')}</span></div>
							<ol class="mt-1 min-h-0 flex-1 space-y-1.5 overflow-y-auto text-xs">
								{#each items as item (item.name)}
									<li class="grid grid-cols-[minmax(0,1fr)_3rem_3rem] gap-x-2 tabular-nums">
										<span class="truncate text-gray-800 dark:text-gray-200" title={item.name}>{keywordLabel(item)}</span>
										<span class="text-right text-gray-600 dark:text-gray-300">{item.shared}</span>
										<span class="text-right text-gray-600 dark:text-gray-300">{item.ours}</span>
									</li>
								{/each}
							</ol>
						{:else}
							<p class="flex h-40 items-center justify-center text-xs text-gray-400">{$i18n.t('None yet.')}</p>
						{/if}
					</div>
				{/each}
				<div class="overview-card rounded-xl border border-gray-100 p-3 dark:border-gray-850">
					<h4 class="text-xs font-medium text-gray-500">{$i18n.t('Cited shared papers')}</h4>
					{#if relation.cited.length}
						<ol class="mt-2 min-h-0 flex-1 space-y-1 overflow-y-auto">
							{#each relation.cited as paper (paper.share_id)}
								<li>
									<button type="button" class="flex w-full items-baseline gap-3 rounded-lg px-1.5 py-1.5 text-left hover:bg-gray-50 disabled:hover:bg-transparent dark:hover:bg-gray-850" disabled={!onOpenShare} on:click={() => onOpenShare?.(paper.share_id)}>
										<span class="min-w-0 flex-1 truncate" title={paper.title}>{paper.title}</span>
										<span class="shrink-0 text-xs text-gray-500 tabular-nums">{$i18n.t('Cited by {{count}}', { count: paper.outputs })}</span>
									</button>
								</li>
							{/each}
						</ol>
					{:else}
						<p class="flex h-40 items-center justify-center px-2 text-center text-xs text-gray-400">{$i18n.t('No matching citations yet.')}</p>
					{/if}
				</div>
			</div>
		{/if}
	</section>
</div>

<style>
	.overview-card { display: flex; flex-direction: column; height: 12.5rem; min-width: 0; }
	.relation-months > ol { min-width: max(100%, 32rem); }
	/* Categorical series, validated for colour-vision deficiency on both surfaces. Group papers and
	   "led" share the blue of the Ours tag; participated and shared papers take the neutral. */
	.overview {
		--journal: #2a78d6;
		--conference: #eb6834;
		--preprint: #1baf7a;
		--other: #9ca3af;
		--led: #2a78d6;
		--participated: #9ca3af;
		--shared: #9ca3af;
		--papers: #428984;
	}
	:global(.dark) .overview {
		--journal: #3987e5;
		--conference: #d95926;
		--preprint: #199e70;
		--other: #6b7280;
		--led: #3987e5;
		--participated: #6b7280;
		--shared: #6b7280;
		--papers: #78b9b3;
	}
</style>
