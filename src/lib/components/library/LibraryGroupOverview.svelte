<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext } from 'svelte';
	import { toast } from 'svelte-sonner';
	import LibraryWeekPeriod from './LibraryWeekPeriod.svelte';
	import Selector from '$lib/components/common/Selector.svelte';
	import MultiSelect from '$lib/components/common/MultiSelect.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import Pagination from '$lib/components/common/Pagination.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import LibraryTagEditor from './LibraryTagEditor.svelte';
	import LibraryOutputTag, { outputRoleLabels } from './LibraryOutputTag.svelte';
	import LibraryGroupAnalysis from './LibraryGroupAnalysis.svelte';
	import LibraryKeywordGraph from './LibraryKeywordGraph.svelte';
	import {
		getGroupRelation, getGroupStats, getOutputStats, saveGroupSettings, type LibraryGroupKeyword,
		libraryArticleTypes, type LibraryArticleType,
		type LibraryGroupOutputStats, type LibraryGroupRelation, type LibraryGroupSettings,
		type LibraryGroupShareType, type LibraryGroupStats, type LibraryGroupStatsPeriod, type LibraryGroupTypeSplit
	} from '$lib/apis/library';

	export let groupId: string;
	export let manager = false;
	export let affiliationKeywords: string[] = [];
	export let onKeywordsSaved: (settings: LibraryGroupSettings) => void = () => {};
	export let onOpenShare: ((shareId: string) => void) | undefined = undefined;

	const i18n = getContext<Writable<I18n>>('i18n');
	const roles = ['led', 'participated'] as const;
	const typeLabels: Record<LibraryGroupShareType, string> = { journalArticle: 'Journal', conferencePaper: 'Conference', preprint: 'Preprint', other: 'Other' };
	const typeColors: Record<LibraryGroupShareType, string> = { journalArticle: 'var(--journal)', conferencePaper: 'var(--conference)', preprint: 'var(--preprint)', other: 'var(--other)' };
	// Labels inside a filled block take white or near-black by the fill's lightness.
	const typeInk: Record<LibraryGroupShareType, string> = { journalArticle: 'text-white', conferencePaper: 'text-white', preprint: 'text-gray-900', other: 'text-gray-900' };
	const positionParts = [['first', 'First author', 'var(--journal)'], ['co_first', 'Co-first author', 'var(--preprint)'],
		['corresponding', 'Corresponding author', 'var(--conference)'], ['other', 'Other position', 'var(--other)']] as const;
	const roleColors = { led: 'var(--led)', participated: 'var(--participated)' } as const;
	type Column = {
		label: string; title: string; parts: { name: string; value: number; color: string }[];
		detail?: string; year?: string; total?: number;
	};

	let period: import('$lib/apis/library').WeekPeriod = '1w';
	let customStart = '';
	let customEnd = '';
	let sharingArticleType: LibraryArticleType | '' = '';
	let stats: LibraryGroupStats | null = null;
	let loading = false;
	let failed = false;
	let request = 0;
	let outputYear = '';
	let outputArticleType: LibraryArticleType | '' = '';
	let outputRole: 'led' | 'participated' | '' = '';
	let outputPositions: (typeof positionParts[number][0] | 'unattributed')[] = [];
	let outputPage = 1;
	let previousOutputScope = '';
	let outputs: LibraryGroupOutputStats | null = null;
	let outputsLoading = false;
	let outputsFailed = false;
	let outputRequest = 0;
	let relation: LibraryGroupRelation | null = null;
	let relationFailed = false;
	let relationRequest = 0;
	let editingKeywords = false;
	let keywordDraft: string[] = [];
	let savingKeywords = false;
	let outputsVisible = false;
	let relationVisible = false;
	let analysisVisible = false;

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

	async function load(id: string, value: LibraryGroupStatsPeriod, start: string, end: string, articleType = sharingArticleType) {
		const current = ++request;
		if (value === 'custom_weeks' && !(start && end && start <= end)) {
			loading = false; stats = null; failed = false;
			return;
		}
		loading = true;
		failed = false;
		try {
			const result = await getGroupStats(localStorage.token, id, value, { start, end }, articleType);
			if (current === request) stats = result;
		} catch (error) {
			console.error(error);
			if (current === request) failed = true;
		} finally {
			if (current === request) loading = false;
		}
	}
	async function loadOutputs(id: string, year: string, role = outputRole, position = outputPositions, page = outputPage, articleType = outputArticleType) {
		const current = ++outputRequest;
		outputsLoading = true;
		outputsFailed = false;
		try {
			const result = await getOutputStats(localStorage.token, id, year ? Number(year) : null, { role, position, page, article_type: articleType });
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

	$: void load(groupId, period, customStart, customEnd, sharingArticleType);
	$: outputScope = JSON.stringify([groupId, outputYear, outputRole, outputPositions, outputArticleType]);
	$: if (previousOutputScope !== outputScope) { previousOutputScope = outputScope; outputPage = 1; }
	$: if (outputsVisible) void loadOutputs(groupId, outputYear, outputRole, outputPositions, outputPage, outputArticleType);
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

	const keywordLabel = (item: Pick<LibraryGroupKeyword, 'name' | 'translation'>, language: string) =>
		language?.startsWith('zh') && item.translation ? item.translation : item.name;
	const yearLabel = (label: string) => (label === 'earlier' ? $i18n.t('Earlier') : label);
	const percent = (share: number) => (share > 0 && share < 0.01 ? '<1%' : `${Math.round(share * 100)}%`);
	const ratio = (count: number, total: number) => (total ? count / total : 0);
	const peak = (...values: number[]) => Math.max(1, ...values);
	function togglePosition(position: typeof outputPositions[number]) {
		outputPositions = outputPositions.includes(position) ? outputPositions.filter(item => item !== position) : [...outputPositions, position];
	}

	$: rangeStart = stats?.range.start_date ?? '';
	$: rangeEnd = stats?.range.end_date ?? '';
	$: venuePeak = peak(...[...(stats?.journals ?? []), ...(stats?.conferences ?? [])].map((item) => item.count));
	$: yearRows = (stats?.years ?? []).map((row) => ({ label: yearLabel(row.label), title: `${yearLabel(row.label)} · ${row.count} · ${percent(row.share)}`,
		parts: [{ name: $i18n.t('Shared paper count'), value: row.count, color: 'var(--papers)' }] }));
	$: weekly = Boolean(stats?.weekly?.length);
	$: trend = weekly ? stats!.weekly!.map(week => ({ label: `${week.start} – ${week.end}`, count: week.shares }))
		: (stats?.daily ?? []).map(day => ({ label: day.date, count: day.shares }));
	$: trendPeak = peak(...trend.map((item) => item.count));
	$: yearItems = [{ value: '', label: $i18n.t('All years') }, ...(outputs?.years ?? []).map((year) => ({ value: String(year), label: String(year) }))];
	$: articleTypeItems = [{ value: '', label: $i18n.t('All article types') }, ...Object.entries(libraryArticleTypes).map(([value, label]) => ({ value, label: $i18n.t(label) }))];
	$: outputRows = (outputs?.year ? outputs.by_month : outputs?.by_year ?? []).map((row): Column => {
		const label = 'month' in row ? String(row.month) : yearLabel(row.label);
		const title = 'month' in row ? `${outputs?.year}-${String(row.month).padStart(2, '0')}` : label;
		const parts = positionParts.map(([key, text, color]) => ({ name: $i18n.t(text), value: row.positions[key], color: String(color) }));
		if (row.unattributed) parts.push({ name: $i18n.t('Author position unrecorded'), value: row.unattributed, color: 'var(--other)' });
		return { label, title, total: row.total, parts,
			year: 'label' in row && outputs?.years.includes(Number(row.label)) ? row.label : undefined };
	});
	$: unknownMonths = outputs?.year ? outputs.total - outputs.by_month.reduce((n, row) => n + row.total, 0) : 0;
	$: outputPeak = peak(...outputRows.map((row) => row.parts.reduce((sum, part) => sum + part.value, 0)));
	$: positionRows = outputs ? positionParts.map(([key, label, color]) => ({
		key, name: $i18n.t(label), count: outputs!.positions[key], color
	})) : [];
	$: positionItems = [
		...positionParts.map(([key, label]) => ({ value: key, label: $i18n.t(label) })),
		{ value: 'unattributed', label: $i18n.t('Author position unrecorded') }];
</script>

{#snippet retrySection(retry: () => void)}
	<div class="flex min-h-40 flex-col items-center justify-center gap-2 text-sm text-gray-500">
		<span role="status">{$i18n.t('Could not load this section')}</span>
		<button type="button" class="rounded-lg px-3 py-1 text-xs text-blue-600 hover:bg-blue-500/10 dark:text-blue-400" on:click={retry}>{$i18n.t('Retry')}</button>
	</div>
{/snippet}

<!-- Ranked horizontal bars: one series on a shared scale, the count and share at the tip. -->
{#snippet bars(title: string, items: { name: string; short_name?: string; count: number; share?: number; rank?: number }[], color: string, scale: number, empty: string)}
	<div class="overview-card rounded-xl border border-gray-100 p-3 dark:border-gray-850">
		<h4 class="text-xs font-medium text-gray-500">{title}</h4>
		<ol class="mt-3 min-h-0 flex-1 space-y-2 overflow-y-auto">
			{#each items as item, index (index)}
				<li class="grid min-h-4 grid-cols-[minmax(0,2fr)_minmax(0,3fr)_4.5rem] items-center gap-2 text-xs">
					<span class="truncate text-gray-800 dark:text-gray-200" title={item.name}>{#if item.rank}<span class="mr-2 inline-block min-w-4 text-right tabular-nums text-gray-500">{item.rank}</span>{/if}{item.short_name || item.name || $i18n.t('Unknown user')}</span>
					<span class="h-2" aria-hidden="true"><span class="block h-full rounded-r" style:background-color={color} style:width={`${(item.count / scale) * 100}%`}></span></span>
					<span class="text-right tabular-nums text-gray-700 dark:text-gray-300">{item.count}{#if item.share !== undefined}<span class="ml-1.5 inline-block w-8 text-gray-400">{percent(item.share)}</span>{/if}</span>
				</li>
			{:else}
				<li class="flex h-full items-center justify-center text-xs text-gray-400">{empty}</li>
			{/each}
		</ol>
	</div>
{/snippet}
{#snippet columns(rows: Column[], scale: number, label: string)}
	<ol class="mt-3 flex items-end gap-1 text-center text-xs tabular-nums" aria-label={label}>
		{#each rows as row (row.title)}
			{@const total = row.total ?? row.parts.reduce((sum, part) => sum + part.value, 0)}
			{@const summary = [row.title, ...row.parts.map(part => `${part.name} ${part.value}`), row.detail].filter(Boolean).join(' · ')}
			<li class="min-w-0 flex-1">
				{#snippet columnBody()}
					<span class="flex h-28 w-full flex-col items-center justify-end" aria-hidden="true">
						<span class="text-gray-600 dark:text-gray-300">{total || ''}</span>
						{#each [...row.parts].reverse() as part (part.name)}{#if part.value}<span class="block w-2/3 max-w-8 shrink-0" style:background-color={part.color} style:height={`${part.value / scale * 5.5}rem`}></span>{/if}{/each}
					</span>
					<span class="block border-t border-gray-200 pt-1 text-gray-500 dark:border-gray-700">{row.label}</span>
				{/snippet}
				<Tooltip className="block" content={summary} allowHTML={false} tippyOptions={{ trigger: 'mouseenter focusin' }}>
					{#if row.year}<button type="button" class="block w-full rounded hover:bg-gray-100 focus-visible:outline-blue-500 dark:hover:bg-gray-800" aria-label={summary} on:click={() => (outputYear = row.year!)}>{@render columnBody()}</button>
					{:else}<span class="block" aria-label={summary}>{@render columnBody()}</span>{/if}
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

<div class="overview w-full space-y-10 text-sm">
	<section class="space-y-4" aria-labelledby="group-sharing">
		<div class="flex flex-wrap items-center gap-x-3 gap-y-2">
			<h3 id="group-sharing" class="text-base font-semibold">{$i18n.t('Sharing')}</h3>
			<LibraryWeekPeriod bind:period bind:customStart bind:customEnd {rangeStart} {rangeEnd} busy={loading} />
			<div class="w-36"><Selector bind:value={sharingArticleType} items={articleTypeItems} searchEnabled={false} triggerClassName="!rounded-lg !px-2.5 [&>*]:!text-xs" ariaLabel={$i18n.t('Article type')} /></div>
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
				<div class="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
					<div class="overview-card overflow-y-auto rounded-xl border border-gray-100 p-3 dark:border-gray-850">
						<div class="flex items-baseline gap-4">
							<div><span class="text-2xl font-semibold tabular-nums">{stats.shares}</span><span class="ml-1 text-xs text-gray-500">{$i18n.t('papers shared')}</span></div>
							<div><span class="text-2xl font-semibold tabular-nums">{stats.sharers}</span><span class="ml-1 text-xs text-gray-500">{$i18n.t('members shared')}</span></div>
						</div>
						<h4 class="mb-2 mt-5 text-xs font-medium text-gray-500">{$i18n.t('Venue type')}</h4>
						{@render split(stats.types, $i18n.t('Venue type'), false)}
						{@render typeLegend(stats.types)}
					</div>
					{@render bars($i18n.t('Sharing leaderboard'), stats.sharing_members, 'var(--papers)', stats.sharing_members[0]?.count || 1, $i18n.t('No shares in this period'))}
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
						{@render columns(yearRows, peak(...stats.years.map((row) => row.count)), $i18n.t('Publication years'))}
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
			<div class="w-36"><Selector bind:value={outputArticleType} items={articleTypeItems} searchEnabled={false} triggerClassName="!rounded-lg !px-2.5 [&>*]:!text-xs" ariaLabel={$i18n.t('Article type')} /></div>
			<SegmentedControl busy={outputsLoading}>
				{#each [['', 'All'], ['led', 'Led'], ['participated', 'Participated']] as [value, label]}
					<button type="button" aria-pressed={outputRole === value} on:click={() => { outputRole = value as typeof outputRole; outputPositions = []; }}>{$i18n.t(label)}</button>
				{/each}
			</SegmentedControl>
			<div class="w-44 min-w-0"><MultiSelect value={outputPositions} controlled options={positionItems} clearable
				ariaLabel={$i18n.t('Member author positions')} placeholder={$i18n.t('All author positions')}
				className="h-9 w-full min-w-0 rounded-lg bg-gray-50 px-2.5 text-xs hover:bg-gray-100 dark:bg-gray-850 dark:hover:bg-gray-800"
				contentClassName="[&_button]:text-xs" on:change={(event) => outputPositions = event.detail} /></div>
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
				<p>{$i18n.t(outputRole || outputPositions.length || outputYear || outputArticleType ? 'No results found' : 'No group papers yet. Add the group’s own publications from the Papers tab.')}</p>
			</div>
		{:else}
			<div class="space-y-4 transition-opacity" class:opacity-60={outputsLoading}>
				<div class="flex flex-wrap items-baseline gap-x-6 gap-y-1">
					<div><span class="text-2xl font-semibold tabular-nums">{outputs.total}</span><span class="ml-1 text-xs text-gray-500">{$i18n.t('Group papers')}</span></div>
					{#each roles as role (role)}
						<div class="flex items-baseline gap-1.5"><span class="size-2.5 self-center rounded-sm" style:background-color={roleColors[role]}></span><span class="text-xs text-gray-500">{$i18n.t(outputRoleLabels[role])}</span><span class="text-lg font-semibold tabular-nums">{outputs[role]}</span><span class="text-xs tabular-nums text-gray-400">{percent(ratio(outputs[role], outputs.total))}</span></div>
					{/each}
					<div class="ml-auto text-xs tabular-nums text-gray-500">
						<Tooltip allowHTML={false} tippyOptions={{ trigger: 'mouseenter focusin' }} content={`${$i18n.t('Both complete')} ${outputs.coverage.both} · ${$i18n.t('Translation only')} ${outputs.coverage.translated_only} · ${$i18n.t('AI guide only')} ${outputs.coverage.guided_only} · ${$i18n.t('Neither complete')} ${outputs.coverage.neither}`}>
							<span tabindex="0">{#if outputs.total > (outputs.coverage.not_required ?? 0)}{$i18n.t('Fully translated')} {outputs.coverage.translated}/{outputs.total - (outputs.coverage.not_required ?? 0)} · {/if}{#if outputs.coverage.not_required}{$i18n.t('No translation needed')} {outputs.coverage.not_required} · {/if}{$i18n.t('AI guide')} {outputs.coverage.guided}/{outputs.total}</span>
						</Tooltip>
					</div>
				</div>
				<div class="min-w-0 rounded-xl border border-gray-100 p-3 dark:border-gray-850">
						<div class="flex flex-wrap items-center justify-between gap-2">
							<h4 class="text-xs font-medium text-gray-500">{outputs.year ? $i18n.t('By month') : $i18n.t('By year')}</h4>
							{@render legend(positionParts.map(([, label, color]) => [$i18n.t(label), color]))}
						</div>
						{@render columns(outputRows, outputPeak, outputs.year ? $i18n.t('By month') : $i18n.t('By year'))}
						<dl class="mt-3 flex flex-wrap items-baseline gap-x-4 gap-y-1 border-t border-gray-100 pt-2 text-xs dark:border-gray-800" aria-label={$i18n.t('Member author positions')}>
							{#each positionRows as item (item.key)}<div class="flex gap-1.5"><dt><button type="button" class="rounded px-1 hover:bg-blue-500/10 {outputPositions.includes(item.key) ? 'text-blue-600 dark:text-blue-400' : 'text-gray-500'}" aria-pressed={outputPositions.includes(item.key)} on:click={() => togglePosition(item.key)}>{item.name}</button></dt><dd class="tabular-nums">{item.count}</dd></div>{/each}
							{#if outputs.unattributed}<div class="flex gap-1.5"><dt><button type="button" class="rounded px-1 text-gray-500 hover:bg-blue-500/10" aria-pressed={outputPositions.includes('unattributed')} on:click={() => togglePosition('unattributed')}>{$i18n.t('Author position unrecorded')}</button></dt><dd>{outputs.unattributed}</dd></div>{/if}
							{#if unknownMonths > 0}<div class="flex gap-1.5"><dt class="text-gray-500">{$i18n.t('Month unrecorded')}</dt><dd>{unknownMonths}</dd></div>{/if}
						</dl>
				</div>
				<div class="overview-rankings grid gap-4">
					{@render bars($i18n.t('Venues'), outputs.venues, 'var(--journal)', peak(...outputs.venues.map((item) => item.count)), $i18n.t('None yet.'))}
					{@render bars($i18n.t('Collaborating institutions'), outputs.institutions, 'var(--conference)', peak(...outputs.institutions.map((item) => item.count)), $i18n.t('None yet.'))}
					{@render bars($i18n.t('Keywords'), outputs.keywords.map((item) => ({ ...item, name: keywordLabel(item, $i18n.language) })), 'var(--papers)', peak(...outputs.keywords.map((item) => item.count)), $i18n.t('None yet.'))}
				</div>
				<div class="overview-pair grid gap-4">
					<div class="min-w-0 rounded-xl border border-gray-100 p-3 dark:border-gray-850">
						<h4 class="text-xs font-medium text-gray-500">{$i18n.t('Member authors')}</h4>
						<div class="mt-1 max-h-64 overflow-auto">
							<table class="member-positions w-full text-right text-sm tabular-nums">
								<thead class="sticky top-0 bg-white text-xs text-gray-500 dark:bg-gray-900">
									<tr class="border-b border-gray-100 dark:border-gray-850">
										<th scope="col" rowspan="2" class="text-left">{$i18n.t('Name')}</th>
										<th scope="colgroup" colspan="4" class="text-center">
											<Tooltip className="inline-flex" tippyOptions={{ trigger: 'mouseenter focusin' }} content={$i18n.t('Each paper is counted once: first author, then co-first, corresponding, or other.')}>
												<span tabindex="0">{$i18n.t(outputRoleLabels.led)}</span>
											</Tooltip>
										</th>
										<th scope="col" rowspan="2" class="member-participation">{$i18n.t(outputRoleLabels.participated)}</th>
									</tr>
									<tr class="border-b border-gray-100 dark:border-gray-850">
										{#each ['Total', 'First author', 'Co-first author', 'Corresponding author'] as heading}
											<th scope="col">{$i18n.t(heading)}</th>
										{/each}
									</tr>
								</thead>
								<tbody>
									{#each outputs.authors as person}
										<tr class="border-b border-gray-50 tabular-nums dark:border-gray-850/60">
											<th scope="row" class="text-left font-medium">{person.name}</th>
											<td>{person.led}</td>
											<td class="text-gray-500">{person.first}</td>
											<td class="text-gray-500">{person.co_first}</td>
											<td class="text-gray-500">{person.corresponding}</td>
											<td class="member-participation">{person.participated}</td>
										</tr>
									{:else}
										<tr><td colspan="6" class="py-6 text-center text-xs text-gray-400">{$i18n.t('Mark which authors are group members when adding a group paper.')}</td></tr>
									{/each}
								</tbody>
							</table>
						</div>
					</div>
					<div class="min-w-0 rounded-xl border border-gray-100 p-3 dark:border-gray-850">
						<h4 class="text-xs font-medium text-gray-500">{$i18n.t('Group papers')} · {outputs.total}</h4>
						<ol class="mt-2 max-h-64 overflow-auto">
							{#each outputs.latest as paper (paper.share_id)}
								<li>
									<button type="button" class="grid w-full grid-cols-[minmax(0,1fr)_auto] items-start gap-3 rounded-lg px-1.5 py-2 text-left hover:bg-gray-50 disabled:hover:bg-transparent dark:hover:bg-gray-850" disabled={!onOpenShare} on:click={() => onOpenShare?.(paper.share_id)}>
										<span class="min-w-0">
											<span class="line-clamp-2 break-words text-[13px] font-medium leading-5" title={paper.title}>{paper.title}</span>
											<span class="mt-0.5 flex min-w-0 items-baseline gap-2 text-gray-500 dark:text-gray-400">
												<span class="inline-flex shrink-0 items-center gap-1">
													{#if paper.role}<span class="size-1.5 rounded-sm" style:background-color={roleColors[paper.role]} aria-hidden="true"></span>{/if}
													<LibraryOutputTag role={paper.role} authors={paper.member_authors} />
												</span>
												{#if paper.venue || paper.short_name}
													<Tooltip as="span" className="min-w-0 truncate text-xs" content={paper.venue} allowHTML={false}>{paper.short_name || paper.venue}</Tooltip>
												{/if}
											</span>
											</span>
											{#if paper.published}<time class="whitespace-nowrap text-right text-xs leading-5 text-gray-500 tabular-nums dark:text-gray-400" datetime={paper.published}>{paper.published}</time>{/if}
									</button>
								</li>
							{/each}
						</ol>
						{#if outputs.total > outputs.page_size}<Pagination bind:page={outputPage} count={outputs.total} perPage={outputs.page_size} compact />{/if}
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
			<div class="overview-pair grid gap-4">
				{#each [['Keywords in both collections', relation.overlap, 'Keywords found in both shared papers and group publications.'], ['Keywords rare in shared papers', relation.unread, 'Keywords in group publications that appear in at most one shared paper.']] as const as [title, items, hint] (title)}
					<div class="overview-card rounded-xl border border-gray-100 p-3 dark:border-gray-850">
						<Tooltip content={$i18n.t(hint)}><h4 class="text-xs font-medium text-gray-500">{$i18n.t(title)}</h4></Tooltip>
						{#if items.length}
							<div class="mt-3 min-h-0 flex-1 overflow-y-auto">
								<table class="w-full table-fixed text-xs tabular-nums">
									<thead class="sticky top-0 bg-white text-right text-gray-500 dark:bg-gray-900">
										<tr><th><span class="sr-only">{$i18n.t('Keywords')}</span></th><th class="w-14 font-normal">{$i18n.t('Shared')}</th><th class="w-14 font-normal">{$i18n.t('Ours')}</th></tr>
									</thead>
									<tbody>
										{#each items as item (item.name)}
											<tr><td class="truncate py-1 text-left" title={keywordLabel(item, $i18n.language)}>{keywordLabel(item, $i18n.language)}</td>
												<td class="text-right">{item.shared}</td><td class="text-right">{item.ours}</td></tr>
										{/each}
									</tbody>
								</table>
							</div>
						{:else}
							<p class="flex h-40 items-center justify-center text-xs text-gray-400">{$i18n.t('None yet.')}</p>
						{/if}
					</div>
				{/each}
			</div>
		{/if}
	</section>
	<div use:whenNear={() => (analysisVisible = true)} class="border-t border-gray-100 pt-6 dark:border-gray-850">
		{#if analysisVisible}<LibraryGroupAnalysis {groupId} {manager} />{/if}
	</div>
</div>

<style>
	.member-positions :is(th, td) { padding: .375rem .25rem; }
	.member-positions thead th { font-weight: 500; }
	.member-positions th[scope='row'] { overflow-wrap: anywhere; }
	.member-positions .member-participation { border-inline-start: 1px solid; border-color: inherit; }
	.overview :is(.overflow-auto, .overflow-y-auto) { scrollbar-gutter: stable; padding-inline-end: 0.75rem; }
	.overview-card { display: flex; flex-direction: column; height: 12.5rem; min-width: 0; }
	@container group-overview (min-width: 42rem) {
		.overview-pair { grid-template-columns: repeat(2, minmax(0, 1fr)); }
	}
	@container group-overview (min-width: 48rem) {
		.overview-rankings { grid-template-columns: repeat(3, minmax(0, 1fr)); }
	}
	.overview {
		container: group-overview / inline-size;
		--journal: #2a78d6;
		--conference: #eb6834;
		--preprint: #1baf7a;
		--other: #9ca3af;
		--led: #2a78d6;
		--participated: #9ca3af;
		--papers: #428984;
	}
	:global(.dark) .overview {
		--journal: #3987e5;
		--conference: #d95926;
		--preprint: #199e70;
		--other: #6b7280;
		--led: #3987e5;
		--participated: #6b7280;
		--papers: #78b9b3;
	}
</style>
