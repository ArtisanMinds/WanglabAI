<script context="module" lang="ts">
	import { writable } from 'svelte/store';
	import type { LibraryAnalysisConditions } from '$lib/apis/library';

	/** Set by `openAnalysis`; the card of that group opens its condition panel prefilled. */
	export const analysisRequest = writable<{ groupId: string; conditions: Partial<LibraryAnalysisConditions> } | null>(null);
	/** For the group graph's "Analyze this": switch to the Overview, then call this with the graph selection. */
	export function openAnalysis(groupId: string, conditions: Partial<LibraryAnalysisConditions>) {
		analysisRequest.set({ groupId, conditions });
	}
</script>

<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, onDestroy } from 'svelte';
	import { goto } from '$app/navigation';
	import { toast } from 'svelte-sonner';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import Modal from '$lib/components/common/Modal.svelte';
	import MultiSelect from '$lib/components/common/MultiSelect.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import Selector from '$lib/components/common/Selector.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Trash from '$lib/components/icons/GarbageBin.svelte';
	import X from '$lib/components/icons/XMark.svelte';
	import LibraryGraph from './LibraryGraph.svelte';
	import LibraryTagFilter from './LibraryTagFilter.svelte';
	import { beijingTime } from './LibraryGroupLog.svelte';
	import { outputRoleLabels } from './LibraryOutputTag.svelte';
	import { models, user } from '$lib/stores';
	import { formatCredit } from '$lib/utils/subscription';
	import {
		deleteGroupAnalysis, getGroupAnalysis, listGroupAnalyses, openGroupShare, previewGroupAnalysis, startGroupAnalysis,
		type LibraryAnalysis, type LibraryAnalysisCarried, type LibraryAnalysisEvidence,
		type LibraryAnalysisFacets, type LibraryAnalysisFinding, type LibraryAnalysisPreview, type LibraryAnalysisRangeKind,
		type LibraryAnalysisSection, type LibraryAnalysisSummary, type LibraryAnalysisWork, type LibraryGraphScope, type LibraryGroupShareType
	} from '$lib/apis/library';

	export let groupId: string;
	export let manager = false;

	const i18n = getContext<Writable<I18n>>('i18n');
	const POLL_MS = 5000;
	const ranges: LibraryAnalysisRangeKind[] = ['all', '3m', '6m', '12m', 'year', 'custom'];
	const typeLabels: Record<LibraryGroupShareType, string> = { journalArticle: 'Journal', conferencePaper: 'Conference', preprint: 'Preprint', other: 'Other' };
	const sectionTitles: Record<string, string> = { trajectory: 'Research trajectory', progress: 'Progress by year', citations: 'References over time',
		led_vs_participated: 'Led and participated', collaboration: 'Collaboration network', reading_vs_publishing: 'Reading and publishing', member_topics: 'Members' };
	const horizonLabels = { near: 'Within 3 months', mid: 'Within a year' };
	const statusLabels: Record<string, string> = { emerging: 'Emerging', continuing: 'Continuing', split: 'Split', merged: 'Merged', fading: 'Fading' };
	const statusClass: Record<string, string> = {
		emerging: 'text-emerald-700 dark:text-emerald-400', continuing: 'text-gray-500', split: 'text-amber-700 dark:text-amber-400',
		merged: 'text-blue-600 dark:text-blue-400', fading: 'text-gray-400 line-through'
	};
	const chipClass = 'max-w-56 truncate rounded-md bg-gray-100 px-1.5 py-0.5 text-xs text-gray-700 hover:bg-gray-200 dark:bg-gray-850 dark:text-gray-300 dark:hover:bg-gray-800';
	const thisYear = Number(beijingTime(Date.now() / 1000).slice(0, 4));

	let items: LibraryAnalysisSummary[] = [];
	let facets: LibraryAnalysisFacets = { tags: [], authors: [], sharers: [] };
	let loaded = false;
	let draft: LibraryAnalysisConditions = blank();
	let showConditions = false;
	let preview: LibraryAnalysisPreview | null = null;
	let previewing = false;
	let previewTimer: ReturnType<typeof setTimeout> | undefined;
	let previewAbort: AbortController | undefined;
	let starting = false;
	let budget: { low: number; high: number; balance: number | null } | null = null;
	let showBudget = false;
	let report: LibraryAnalysis | null = null;
	let showReport = false;
	let graphFocus: { entities?: string[]; paperIds?: string[] } | null = null;
	let showGraph = false;
	let removing: LibraryAnalysisSummary | null = null;
	let confirmRemove = false;
	let poll: ReturnType<typeof setInterval> | undefined;
	let now = Date.now();

	function blank(): LibraryAnalysisConditions {
		return { range: { kind: 'all' }, collection: 'all', role: null, members: [], tags: [], authors: [], types: [], entities: [], community: null };
	}
	$: names = Object.fromEntries(facets.sharers.map((item) => [item.user_id, item.name || $i18n.t('Former member')]));
	$: latest = items[0] ?? null;
	$: running = items.find((item) => item.status === 'running') ?? null;
	$: modelName = (id: string) => $models.find((model) => model.id === id)?.name ?? id;

	function rangeLabel(range: LibraryAnalysisConditions['range']) {
		if (range.kind === 'year') return String(range.year ?? '');
		if (range.kind === 'custom') return `${range.start ?? ''} – ${range.end ?? ''}`;
		if (range.kind === 'all') return $i18n.t('All time');
		return $i18n.t('Last {{count}} months', { count: Number(range.kind.slice(0, -1)) });
	}
	function chips(conditions: LibraryAnalysisConditions) {
		const result = [rangeLabel(conditions.range)];
		if (conditions.collection === 'shared') result.push($i18n.t('Shared papers'));
		if (conditions.collection === 'output') result.push($i18n.t('Group papers'));
		if (conditions.role) result.push($i18n.t(outputRoleLabels[conditions.role]));
		result.push(...(conditions.members ?? []).map((id) => names[id] ?? $i18n.t('Former member')), ...(conditions.tags ?? []),
			...(conditions.authors ?? []), ...(conditions.types ?? []).map((type) => $i18n.t(typeLabels[type])));
		if (conditions.community?.label) result.push(conditions.community.label);
		else result.push(...(conditions.entities ?? []).slice(0, 3));
		return result;
	}
	function errorText(code = '', payer: string) {
		if (code === 'insufficient_credit') return $i18n.t(payer === $user?.id ? 'Insufficient balance. Contact the administrator or use a reset card in Settings → Subscription.' : 'This group request cannot start. Contact the group PI.');
		if (code === 'interrupted') return $i18n.t('The analysis was interrupted. Please retry.');
		return $i18n.t('The analysis failed ({{code}}).', { code });
	}
	const elapsed = (from: number) => `${Math.max(0, Math.floor((now / 1000 - from) / 60))}:${String(Math.max(0, Math.floor(now / 1000 - from) % 60)).padStart(2, '0')}`;

	async function load(withFacets = false) {
		try {
			const result = await listGroupAnalyses(localStorage.token, groupId, withFacets);
			items = result.items;
			if (result.facets) facets = result.facets;
		} catch (reason) {
			console.error(reason);
		} finally {
			loaded = true;
		}
	}
	$: if (groupId) { loaded = false; items = []; void load(true); }
	$: if (running && !poll) poll = setInterval(() => { now = Date.now(); void load(); }, POLL_MS);
	$: if (!running && poll) { clearInterval(poll); poll = undefined; }

	function openConditions(conditions: Partial<LibraryAnalysisConditions> = {}) {
		draft = { ...blank(), ...structuredClone(conditions) };
		preview = null;
		showReport = false;
		showGraph = false;
		showConditions = true;
	}
	const unsubscribe = analysisRequest.subscribe((value) => {
		if (value && value.groupId === groupId) { analysisRequest.set(null); openConditions(value.conditions); }
	});
	onDestroy(() => { unsubscribe(); clearInterval(poll); clearTimeout(previewTimer); previewAbort?.abort(); });

	function refreshPreview(conditions: LibraryAnalysisConditions) {
		clearTimeout(previewTimer);
		if (!showConditions || (conditions.range.kind === 'custom' && !(conditions.range.start && conditions.range.end))) return;
		previewTimer = setTimeout(async () => {
			previewAbort?.abort();
			const controller = previewAbort = new AbortController();
			previewing = true;
			try {
				preview = await previewGroupAnalysis(localStorage.token, groupId, conditions, controller.signal);
			} catch (reason) {
				if (!controller.signal.aborted) { preview = null; toast.error($i18n.t(reason instanceof Error ? reason.message : String(reason))); }
			} finally {
				if (previewAbort === controller) previewing = false;
			}
		}, 300);
	}
	$: refreshPreview(draft);

	function setDraft(patch: Partial<LibraryAnalysisConditions>) {
		draft = { ...draft, ...patch };
	}
	function setRange(kind: LibraryAnalysisRangeKind) {
		setDraft({ range: kind === 'year' ? { kind, year: thisYear } : kind === 'custom' ? { kind, start: draft.range.start ?? null, end: draft.range.end ?? null } : { kind } });
	}

	async function start(confirm = false) {
		if (!confirm && preview?.over_budget) {
			budget = { low: preview.estimate.low ?? 0, high: preview.estimate.high ?? 0, balance: preview.balance };
			showBudget = true;
			return;
		}
		starting = true;
		try {
			const item = await startGroupAnalysis(localStorage.token, groupId, draft, confirm);
			items = [item, ...items.filter((other) => other.id !== item.id)];
			showConditions = false;
			now = Date.now();
			void load();
		} catch (reason) {
			const error = reason as { code?: string; detail?: { estimate?: { low: number; high: number }; balance: number | null } };
			if (error.code === 'over_budget' && error.detail?.estimate) {
				budget = { low: error.detail.estimate.low, high: error.detail.estimate.high, balance: error.detail.balance };
				showBudget = true;
			} else toast.error($i18n.t(reason instanceof Error ? reason.message : String(reason)));
		} finally {
			starting = false;
		}
	}

	async function openReport(item: LibraryAnalysisSummary) {
		try {
			report = await getGroupAnalysis(localStorage.token, groupId, item.id);
			showReport = true;
		} catch (reason) {
			toast.error($i18n.t(reason instanceof Error ? reason.message : String(reason)));
		}
	}
	async function remove() {
		if (!removing) return;
		try {
			await deleteGroupAnalysis(localStorage.token, groupId, removing.id);
			items = items.filter((item) => item.id !== removing?.id);
		} catch (reason) {
			toast.error($i18n.t(reason instanceof Error ? reason.message : String(reason)));
		}
	}
	async function openShare(shareId: string) {
		try {
			const paper = await openGroupShare(localStorage.token, shareId);
			await goto(`/library/papers/${encodeURIComponent(paper.id)}?${new URLSearchParams({ group: groupId, share: shareId })}`);
		} catch (reason) {
			toast.error($i18n.t(reason instanceof Error ? reason.message : String(reason)));
		}
	}

	$: themes = Object.fromEntries((report?.signals?.trajectory.periods ?? []).flatMap((period) => period.themes.map((theme) => [theme.community, theme])));
	$: fading = new Set((report?.signals?.trajectory.transitions ?? []).filter((item) => item.kind === 'fading').flatMap((item) => item.from));
	$: narratives = Object.fromEntries((report?.report?.sections.find((part) => part.key === 'trajectory')?.periods ?? []).map((item) => [item.period, item]));
	$: position = [{ label: 'Strengths', findings: report?.report?.position?.strengths ?? [] },
		{ label: 'Gaps', findings: report?.report?.position?.gaps ?? [] }];
	$: graphScope = graphScopeOf(report?.conditions);
	function graphScopeOf(conditions?: LibraryAnalysisConditions): LibraryGraphScope {
		if (!conditions) return { group_id: groupId };
		return { group_id: groupId, collection: conditions.collection ?? 'all', ...(conditions.role ? { role: conditions.role } : {}),
			...(conditions.tags?.length ? { tags: conditions.tags } : {}),
			...(conditions.members?.length ? { sharer: conditions.members } : {}),
			...(conditions.authors?.length === 1 ? { author: conditions.authors[0] } : {}) };
	}
	function showEvidence(evidence: LibraryAnalysisEvidence) {
		if (evidence.type === 'share') graphFocus = { paperIds: [evidence.id] };
		else if (evidence.type === 'entity') graphFocus = { entities: [evidence.id] };
		else if (evidence.type === 'community' && themes[evidence.id]) graphFocus = { entities: themes[evidence.id].entities };
		else return;
		showGraph = true;
	}
	const title = (shareId: string) => report?.signals?.papers[shareId]?.title ?? shareId;
	const percent = (value: number | null | undefined) => (value === null || value === undefined ? '–' : `${Math.round(value * 100)}%`);
	const workUrl = (work: LibraryAnalysisWork) => (work.work.startsWith('doi:') ? `https://doi.org/${work.work.slice(4)}` : '');
</script>

{#snippet evidenceChips(evidence: LibraryAnalysisEvidence[])}
	<span class="mt-1 flex flex-wrap gap-1">
		{#each evidence as item (item.type + item.id)}
			{#if item.type === 'institution' || item.type === 'member' || item.type === 'work'}
				<span class="max-w-56 truncate rounded-md px-1.5 py-0.5 text-xs text-gray-500 ring-1 ring-gray-200 dark:ring-gray-800" title={item.label}>{item.label}</span>
			{:else}
				<Tooltip content={item.label} className="flex min-w-0"><button type="button" class={chipClass} on:click={() => showEvidence(item)}>{item.label}</button></Tooltip>
			{/if}
		{/each}
	</span>
{/snippet}

{#snippet findingList(findings: LibraryAnalysisFinding[])}
	<ul class="space-y-2.5">
		{#each findings as finding, index (index)}
			<li class="text-sm leading-relaxed text-gray-800 dark:text-gray-200">{#if finding.horizon}<span class="mr-1.5 rounded bg-gray-100 px-1.5 py-0.5 text-xs text-gray-600 dark:bg-gray-850 dark:text-gray-300">{$i18n.t(horizonLabels[finding.horizon])}</span>{/if}{finding.text}{@render evidenceChips(finding.evidence)}</li>
		{/each}
	</ul>
{/snippet}

{#snippet carriedRows(rows: LibraryAnalysisCarried[] | null | undefined, empty: string)}
	{#if rows?.length}
		<ol class="space-y-1.5">
			{#each rows as row (row.from.share_id + row.to.share_id)}
				<li class="grid grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] items-start gap-2 rounded-lg bg-gray-50 px-2.5 py-2 text-xs dark:bg-gray-850/50">
					<button type="button" class="min-w-0 text-left hover:underline" on:click={() => openShare(row.from.share_id)}>
						<span class="line-clamp-2">{title(row.from.share_id)}</span>
						<span class="text-gray-500">{row.from.when}{#if row.from.role} · {$i18n.t(outputRoleLabels[row.from.role])}{/if}</span>
					</button>
					<span class="pt-0.5 text-center text-gray-500 tabular-nums">→<br />{$i18n.t('{{count}} months', { count: row.lag_months })}</span>
					<button type="button" class="min-w-0 text-left hover:underline" on:click={() => openShare(row.to.share_id)}>
						<span class="line-clamp-2">{title(row.to.share_id)}</span>
						<span class="text-gray-500">{row.to.when}{#if row.to.role} · {$i18n.t(outputRoleLabels[row.to.role])}{/if}</span>
					</button>
					<span class="col-span-3">{@render evidenceChips(row.entities.map((name) => ({ type: 'entity' as const, id: name, label: name })))}</span>
				</li>
			{/each}
		</ol>
	{:else}
		<p class="text-xs text-gray-500">{empty}</p>
	{/if}
{/snippet}

{#snippet workRows(works: LibraryAnalysisWork[])}
	<ol class="space-y-1.5">
		{#each works as work (work.work)}
			<li class="rounded-lg bg-gray-50 px-2.5 py-2 text-xs dark:bg-gray-850/50">
				{#if workUrl(work)}<a class="line-clamp-2 hover:underline" href={workUrl(work)} target="_blank" rel="noopener noreferrer">{work.title}</a>{:else}<span class="line-clamp-2">{work.title}</span>{/if}
				<span class="mt-0.5 flex flex-wrap gap-x-2 text-gray-500 tabular-nums">
					{#if work.year}<span>{work.year}</span>{/if}
					{#if work.papers}<span>{$i18n.t('Cited by {{count}} group papers', { count: work.papers })} · {work.first_cited}{#if work.last_cited !== work.first_cited} – {work.last_cited}{/if}</span>{/if}
					{#if work.group_paper}<button type="button" class="text-blue-600 hover:underline dark:text-blue-400" on:click={() => work.group_paper && openShare(work.group_paper)}>{$i18n.t('Group paper')}</button>
					{:else if work.shared_copy}<button type="button" class="text-blue-600 hover:underline dark:text-blue-400" on:click={() => work.shared_copy && openShare(work.shared_copy)}>{$i18n.t('In shared library')}</button>{/if}
				</span>
			</li>
		{/each}
	</ol>
{/snippet}

<section class="rounded-xl border border-gray-100 p-3 dark:border-gray-850" aria-labelledby="group-analysis-title">
	<div class="flex items-center justify-between gap-2">
		<h4 id="group-analysis-title" class="text-xs font-medium text-gray-500">{$i18n.t('Group analysis')}</h4>
		<button type="button" class="rounded-lg px-2.5 py-1 text-xs font-medium text-blue-600 hover:bg-blue-500/10 disabled:opacity-50 dark:text-blue-400"
			disabled={!!running} on:click={() => openConditions()}>{$i18n.t('New analysis')}</button>
	</div>
	<div class="mt-2 h-28">
		{#if !loaded}
			<div class="flex h-full items-center justify-center"><Spinner className="size-4" /></div>
		{:else if running}
			<div class="flex h-full flex-col justify-center gap-1.5">
				<div class="flex items-center gap-2 text-sm"><Spinner className="size-3.5" />{$i18n.t('Reading the signals and writing the report…')}</div>
				<div class="truncate text-xs text-gray-500 tabular-nums">{$i18n.t('{{count}} papers', { count: running.pack_summary?.total ?? 0 })} · {chips(running.conditions).join(' · ')} · {elapsed(running.created_at)}</div>
			</div>
		{:else if latest?.status === 'failed'}
			<div class="flex h-full flex-col justify-center gap-1.5">
				<p class="text-sm text-red-600 dark:text-red-400">{errorText(latest.error, latest.paid_by ?? latest.created_by)}</p>
				<div class="flex items-center gap-3 text-xs">
					<span class="truncate text-gray-500">{beijingTime(latest.created_at)} · {chips(latest.conditions).join(' · ')}</span>
					<button type="button" class="shrink-0 font-medium text-blue-600 hover:underline dark:text-blue-400" on:click={() => openConditions(latest.conditions)}>{$i18n.t('Retry')}</button>
					{#if latest.title}<button type="button" class="shrink-0 text-gray-600 hover:underline dark:text-gray-300" on:click={() => latest && openReport(latest)}>{$i18n.t('View partial report')}</button>{/if}
				</div>
			</div>
		{:else if latest}
			<button type="button" class="flex h-full w-full flex-col justify-center gap-1 rounded-lg px-1 text-left hover:bg-gray-50 dark:hover:bg-gray-850/50" on:click={() => latest && openReport(latest)}>
				<span class="truncate text-sm font-medium">{latest.title || $i18n.t('Group analysis')}</span>
				<span class="line-clamp-2 text-xs text-gray-600 dark:text-gray-300">{latest.summary}</span>
				<span class="truncate text-xs text-gray-500 tabular-nums">{beijingTime(latest.finished_at ?? latest.created_at)} · {chips(latest.conditions).join(' · ')} · {modelName(latest.model_id)} · {formatCredit(latest.cost, 2)}</span>
			</button>
		{:else}
			<p class="flex h-full items-center justify-center px-6 text-center text-xs text-gray-500">{$i18n.t('Choose papers by time, collection, members or topics. The report traces research themes, progress by year, references and collaboration, and suggests next steps; later reports compare with it.')}</p>
		{/if}
	</div>
	{#if items.length > 1 || (items.length === 1 && latest?.status !== 'running')}
		<ol class="mt-2 max-h-40 overflow-y-auto border-t border-gray-100 pt-1 dark:border-gray-850">
			{#each items as item (item.id)}
				<li class="group flex h-8 items-center gap-2 text-xs">
					<button type="button" class="flex min-w-0 flex-1 items-center gap-2 text-left disabled:cursor-default" disabled={item.status === 'running'} on:click={() => openReport(item)}>
						<span class="w-28 shrink-0 tabular-nums text-gray-500">{beijingTime(item.created_at)}</span>
						<span class="flex min-w-0 flex-1 gap-1 overflow-hidden">{#each chips(item.conditions) as chip, index (index)}<span class="shrink-0 rounded bg-gray-50 px-1.5 py-0.5 text-gray-600 dark:bg-gray-850 dark:text-gray-300">{chip}</span>{/each}</span>
						<span class="w-20 shrink-0 truncate text-gray-500">{item.created_by_name ?? ''}</span>
						<span class="w-14 shrink-0 text-right {item.status === 'failed' ? 'text-red-600 dark:text-red-400' : 'text-gray-500'}">{item.status === 'done' ? formatCredit(item.cost, 2) : $i18n.t(item.status === 'running' ? 'Running' : 'Failed')}</span>
					</button>
					<Tooltip content={$i18n.t('Run again with these conditions')}><button type="button" class="rounded px-1 text-gray-500 opacity-0 hover:text-gray-800 group-hover:opacity-100 focus:opacity-100 disabled:hidden dark:hover:text-gray-200" disabled={!!running} on:click={() => openConditions(item.conditions)}>↻</button></Tooltip>
					{#if (manager || item.created_by === $user?.id) && item.status !== 'running'}
						<button type="button" class="rounded p-0.5 text-gray-400 opacity-0 hover:text-red-600 group-hover:opacity-100 focus:opacity-100" aria-label={$i18n.t('Delete')} on:click={() => { removing = item; confirmRemove = true; }}><Trash className="size-3.5" /></button>
					{/if}
				</li>
			{/each}
		</ol>
	{/if}
</section>

<Modal bind:show={showConditions} size="md">
	<div class="flex h-[min(80dvh,620px)] flex-col">
		<div class="flex shrink-0 items-center justify-between border-b border-gray-100 px-5 py-3 dark:border-gray-850">
			<h2 class="text-sm font-medium">{$i18n.t('New analysis')}</h2>
			<button type="button" class="rounded-lg p-1" aria-label={$i18n.t('Close')} on:click={() => (showConditions = false)}><X className="size-4" /></button>
		</div>
		<div class="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4 text-sm">
			<div class="space-y-2">
				<div class="text-xs text-gray-500">{$i18n.t('Time range')}</div>
				<SegmentedControl>
					{#each ranges as kind (kind)}<button type="button" aria-pressed={draft.range.kind === kind} on:click={() => setRange(kind)}>{kind === 'year' ? $i18n.t('Year') : kind === 'custom' ? $i18n.t('Custom') : rangeLabel({ kind })}</button>{/each}
				</SegmentedControl>
				<div class="flex h-8 items-center gap-2 text-xs text-gray-500">
					{#if draft.range.kind === 'year'}
						<div class="w-28"><Selector value={String(draft.range.year ?? thisYear)} searchEnabled={false} ariaLabel={$i18n.t('Year')}
							items={Array.from({ length: 20 }, (_, index) => ({ value: String(thisYear - index), label: String(thisYear - index) }))}
							onSelect={(value) => setDraft({ range: { kind: 'year', year: Number(value) } })} triggerClassName="rounded-lg bg-gray-50 px-2.5 py-1.5 text-xs dark:bg-gray-850" /></div>
					{:else if draft.range.kind === 'custom'}
						<label class="flex items-center gap-1.5">{$i18n.t('From')}<input type="date" value={draft.range.start ?? ''} max={draft.range.end || undefined} class="rounded-lg bg-gray-50 px-2 py-1 text-gray-700 outline-none dark:bg-gray-850 dark:text-gray-200" on:change={(event) => setDraft({ range: { ...draft.range, start: event.currentTarget.value || null } })} /></label>
						<label class="flex items-center gap-1.5">{$i18n.t('To')}<input type="date" value={draft.range.end ?? ''} min={draft.range.start || undefined} class="rounded-lg bg-gray-50 px-2 py-1 text-gray-700 outline-none dark:bg-gray-850 dark:text-gray-200" on:change={(event) => setDraft({ range: { ...draft.range, end: event.currentTarget.value || null } })} /></label>
					{/if}
				</div>
			</div>
			<div class="grid grid-cols-[auto_minmax(0,1fr)] items-center gap-x-3 gap-y-2">
				<span class="text-xs text-gray-500">{$i18n.t('Papers')}</span>
				<SegmentedControl>
					{#each [['all', 'All'], ['shared', 'Shared papers'], ['output', 'Group papers']] as [value, label] (value)}
						<button type="button" aria-pressed={draft.collection === value} on:click={() => setDraft({ collection: value as LibraryAnalysisConditions['collection'], role: value === 'output' ? draft.role : null })}>{$i18n.t(label)}</button>
					{/each}
				</SegmentedControl>
				<span class="text-xs text-gray-500">{$i18n.t('Group role')}</span>
				<SegmentedControl>
					{#each [[null, 'All'], ['led', 'Led'], ['participated', 'Participated']] as [value, label] (label)}
						<button type="button" disabled={draft.collection !== 'output'} aria-pressed={(draft.role ?? null) === value} on:click={() => setDraft({ role: value as LibraryAnalysisConditions['role'] })}>{$i18n.t(label ?? '')}</button>
					{/each}
				</SegmentedControl>
			</div>
			<div class="grid grid-cols-2 gap-2">
				<MultiSelect value={draft.members ?? []} controlled={true} searchEnabled={true} clearable={true}
					options={facets.sharers.map((item) => ({ value: item.user_id, label: names[item.user_id], count: item.count }))}
					ariaLabel={$i18n.t('Members')} placeholder={$i18n.t('All members')} searchPlaceholder={$i18n.t('Search')}
					summary={draft.members?.length ? `${$i18n.t('Members')} · ${$i18n.t('{{count}} selected', { count: draft.members.length })}` : ''}
					className="min-w-0 rounded-lg bg-gray-50 px-2.5 py-2 text-xs hover:bg-gray-100 dark:bg-gray-850 dark:hover:bg-gray-800"
					on:change={(event) => setDraft({ members: event.detail })} />
				<LibraryTagFilter tags={facets.tags} selected={draft.tags ?? []} label="Group tags" onChange={(next) => setDraft({ tags: next })} />
				<MultiSelect value={draft.authors ?? []} controlled={true} searchEnabled={true} clearable={true}
					options={facets.authors.map((item) => ({ value: item.name, label: item.name, count: item.count }))}
					ariaLabel={$i18n.t('Authors')} placeholder={$i18n.t('All authors')} searchPlaceholder={$i18n.t('Search')}
					summary={draft.authors?.length ? `${$i18n.t('Authors')} · ${$i18n.t('{{count}} selected', { count: draft.authors.length })}` : ''}
					className="min-w-0 rounded-lg bg-gray-50 px-2.5 py-2 text-xs hover:bg-gray-100 dark:bg-gray-850 dark:hover:bg-gray-800"
					on:change={(event) => setDraft({ authors: event.detail })} />
				<MultiSelect value={draft.types ?? []} controlled={true} clearable={true}
					options={(['journalArticle', 'conferencePaper', 'preprint'] as const).map((type) => ({ value: type, label: $i18n.t(typeLabels[type]) }))}
					ariaLabel={$i18n.t('Venue type')} placeholder={$i18n.t('All venue types')}
					summary={draft.types?.length ? draft.types.map((type) => $i18n.t(typeLabels[type])).join(', ') : ''}
					className="min-w-0 rounded-lg bg-gray-50 px-2.5 py-2 text-xs hover:bg-gray-100 dark:bg-gray-850 dark:hover:bg-gray-800"
					on:change={(event) => setDraft({ types: event.detail })} />
			</div>
			{#if draft.entities?.length}
				<div class="space-y-1.5">
					<div class="text-xs text-gray-500">{draft.community?.label ? $i18n.t('Graph theme: {{label}}', { label: draft.community.label }) : $i18n.t('Graph topics')}</div>
					<div class="flex max-h-20 flex-wrap gap-1 overflow-y-auto">
						{#each draft.entities as entity (entity)}
							<span class="flex items-center gap-1 rounded-md bg-gray-100 py-0.5 pl-1.5 pr-1 text-xs dark:bg-gray-850">{entity}
								<button type="button" class="text-gray-400 hover:text-gray-700" aria-label={$i18n.t('Remove')} on:click={() => setDraft({ entities: draft.entities?.filter((item) => item !== entity), community: null })}><X className="size-3" /></button></span>
						{/each}
					</div>
				</div>
			{/if}
		</div>
		<div class="flex shrink-0 items-center gap-3 border-t border-gray-100 px-5 py-3 dark:border-gray-850">
			<div class="min-w-0 flex-1 text-xs text-gray-500 tabular-nums">
				{#if preview}
					<div class="truncate text-gray-800 dark:text-gray-200" class:opacity-60={previewing}>{$i18n.t('{{count}} papers selected', { count: preview.counts.total })}<span class="text-gray-500"> · {$i18n.t('{{shared}} shared, {{outputs}} group papers', { shared: preview.counts.shared, outputs: preview.counts.outputs })}</span></div>
					<div class="truncate">{preview.estimate.available ? $i18n.t('Estimated {{low}}–{{high}} credits', { low: formatCredit(preview.estimate.low, 2), high: formatCredit(preview.estimate.high, 2) }) : $i18n.t('Cost estimate unavailable')}{#if preview.model_id} · {modelName(preview.model_id)}{/if}</div>
					{#if preview.paid_by_name}<div class="truncate">{$i18n.t('Paid by PI {{name}} for the group', { name: preview.paid_by_name })}</div>{/if}
				{:else}
					<div class="flex h-8 items-center">{#if previewing}<Spinner className="size-3.5" />{/if}</div>
				{/if}
			</div>
			<button type="button" class="rounded-lg bg-black px-3.5 py-1.5 text-sm font-medium text-white hover:bg-gray-900 disabled:opacity-40 dark:bg-white dark:text-black"
				disabled={starting || !preview?.counts.total || !preview?.model_id || preview?.running} on:click={() => start()}>
				{starting ? $i18n.t('Starting…') : $i18n.t('Start analysis')}
			</button>
		</div>
	</div>
</Modal>

<Modal bind:show={showReport} size="xl">
	<div class="flex h-[min(86dvh,820px)] flex-col">
		{#if report}
			<div class="flex shrink-0 items-start justify-between gap-3 border-b border-gray-100 px-5 py-3 dark:border-gray-850">
				<div class="min-w-0">
					<h2 class="truncate text-base font-medium">{report.report?.title || $i18n.t('Group analysis')}</h2>
					<div class="mt-1 flex flex-wrap items-center gap-1 text-xs text-gray-500 tabular-nums">
						<span>{beijingTime(report.finished_at ?? report.created_at)}</span>
						{#each chips(report.conditions) as chip, index (index)}<span class="rounded bg-gray-50 px-1.5 py-0.5 text-gray-600 dark:bg-gray-850 dark:text-gray-300">{chip}</span>{/each}
						<span>· {modelName(report.model_id)} · {formatCredit(report.cost, 2)}</span>
					</div>
				</div>
				<div class="flex shrink-0 items-center gap-1">
					<button type="button" class="rounded-lg px-2 py-1 text-xs text-blue-600 hover:bg-blue-500/10 disabled:opacity-40 dark:text-blue-400" disabled={!!running} on:click={() => report && openConditions(report.conditions)}>{$i18n.t('Run again with these conditions')}</button>
					<button type="button" class="rounded-lg p-1" aria-label={$i18n.t('Close')} on:click={() => (showReport = false)}><X className="size-4" /></button>
				</div>
			</div>
			<div class="min-h-0 flex-1 space-y-6 overflow-y-auto px-5 py-4">
				{#if report.status === 'failed'}<p class="text-sm text-red-600 dark:text-red-400">{errorText(report.error, report.paid_by ?? report.created_by)}</p>{/if}
				{#if report.report?.summary}<p class="text-sm leading-relaxed">{report.report.summary}</p>{/if}
				{#if position.some((item) => item.findings.length)}
					<section>
						<h3 class="mb-2 text-sm font-medium">{$i18n.t('Current position')}</h3>
						<div class="grid gap-4 sm:grid-cols-2">
							{#each position as item (item.label)}
								<div>
									<h4 class="mb-1.5 text-xs font-medium text-gray-500">{$i18n.t(item.label)}</h4>
									{#if item.findings.length}{@render findingList(item.findings)}{:else}<p class="text-xs text-gray-500">{$i18n.t('Insufficient data')}</p>{/if}
								</div>
							{/each}
						</div>
					</section>
				{/if}
				{#if report.report?.changes_since_previous?.findings?.length}
					<section class="rounded-xl bg-blue-50/70 p-3 dark:bg-blue-500/10">
						<h3 class="mb-2 text-xs font-medium text-blue-700 dark:text-blue-300">{$i18n.t('Changes since previous')}</h3>
						{@render findingList(report.report.changes_since_previous.findings)}
					</section>
				{/if}
				{#each report.report?.sections ?? [] as part (part.key)}
					<section>
						<h3 class="mb-2 text-sm font-medium">{$i18n.t(part.key === 'trajectory' && report.signals?.trajectory.subject === 'shared_papers' ? 'Reading trajectory' : sectionTitles[part.key])}</h3>
						{#if part.skipped}
							<p class="text-xs text-gray-500">{$i18n.t('Not applicable to these conditions.')}</p>
						{:else if part.error}
							<p class="text-xs text-red-600 dark:text-red-400">{errorText(part.error, report.paid_by ?? report.created_by)}</p>
						{:else}
							{#if part.key === 'trajectory' && report.signals?.trajectory.periods?.length}
								<div class="mb-3 flex gap-2 overflow-x-auto pb-1">
									{#each report.signals.trajectory.periods as period (period.period)}
										<div class="w-56 shrink-0 rounded-lg border border-gray-100 p-2 dark:border-gray-850">
											<div class="flex items-baseline justify-between text-xs"><span class="font-medium">{period.period}</span><span class="text-gray-500">{$i18n.t('{{count}} papers', { count: period.outputs })}</span></div>
											<ul class="mt-1.5 space-y-1">
												{#each period.themes as theme (theme.community)}
													<li class="flex items-center gap-1.5 text-xs">
														<button type="button" class="{chipClass} min-w-0" title={theme.entities.join(', ')} on:click={() => { graphFocus = { entities: theme.entities }; showGraph = true; }}>{theme.label}</button>
														{#if fading.has(theme.community)}<span class={statusClass.fading}>{$i18n.t(statusLabels.fading)}</span>{:else if theme.status}<span class={statusClass[theme.status]}>{$i18n.t(statusLabels[theme.status])}</span>{/if}
													</li>
												{/each}
											</ul>
											{#if narratives[period.period]}<p class="mt-2 text-xs leading-relaxed text-gray-600 dark:text-gray-300">{narratives[period.period].text}</p>{/if}
										</div>
									{/each}
								</div>
							{/if}
							{#if part.key === 'progress' && report.signals?.progress?.years.length}
								<div class="mb-3 overflow-x-auto">
									<table class="w-full text-xs tabular-nums">
										<thead class="text-left text-gray-500">
											<tr>{#each ['Year', 'Papers', 'Led', 'JCR Q1', 'Median IF', 'New partners'] as heading (heading)}<th class="py-1 pr-3 font-normal">{$i18n.t(heading)}</th>{/each}</tr>
										</thead>
										<tbody class="divide-y divide-gray-100 dark:divide-gray-850">
											{#each report.signals.progress.years as row (row.year)}
												<tr class:text-gray-400={!row.papers}>
													<td class="py-1 pr-3 font-medium">{row.year}</td><td class="py-1 pr-3">{row.papers}</td><td class="py-1 pr-3">{row.led}</td>
													<td class="py-1 pr-3">{row.with_metrics ? `${row.jcr_q1}/${row.with_metrics}` : '–'}</td>
													<td class="py-1 pr-3">{row.median_impact_factor ?? '–'}</td><td class="py-1 pr-3">{row.new_institutions}</td>
												</tr>
											{/each}
										</tbody>
									</table>
									{#if report.signals.progress.metrics_edition}<p class="mt-1 text-xs text-gray-500">{$i18n.t('Journal metrics: JCR {{year}} edition, CAS {{cas}} partition', { year: report.signals.progress.metrics_edition.impact_factor, cas: report.signals.progress.metrics_edition.cas })}</p>{/if}
								</div>
							{:else if part.key === 'citations' && report.signals?.citations?.periods?.length}
								<div class="mb-3 overflow-x-auto">
									<table class="w-full text-xs tabular-nums">
										<thead class="text-left text-gray-500">
											<tr>{#each ['Period', 'Papers with references', 'Median age (years)', 'Within 3 years', 'Own papers cited'] as heading (heading)}<th class="py-1 pr-3 font-normal">{$i18n.t(heading)}</th>{/each}</tr>
										</thead>
										<tbody class="divide-y divide-gray-100 dark:divide-gray-850">
											{#each report.signals.citations.periods as row (row.period)}
												<tr>
													<td class="py-1 pr-3 font-medium">{row.period}</td><td class="py-1 pr-3">{row.with_references}/{row.papers}</td>
													<td class="py-1 pr-3">{row.median_age ?? '–'}</td><td class="py-1 pr-3">{percent(row.recent_share)}</td><td class="py-1 pr-3">{row.own_citations}</td>
												</tr>
											{/each}
										</tbody>
									</table>
								</div>
							{/if}
							{#if part.findings.length}{@render findingList(part.findings)}{:else}<p class="text-xs text-gray-500">{$i18n.t('Insufficient data')}</p>{/if}
							{#if part.key === 'citations'}
								{#if report.signals?.citations?.foundations?.length}
									<h4 class="mb-1.5 mt-3 text-xs font-medium text-gray-500">{$i18n.t('Works cited repeatedly')}</h4>
									{@render workRows(report.signals.citations.foundations)}
								{/if}
								<h4 class="mb-1.5 mt-3 text-xs font-medium text-gray-500">{$i18n.t('Builds on group papers')}</h4>
								{@render carriedRows(report.signals?.citations?.lineage, $i18n.t('No group paper cites an earlier group paper.'))}
							{:else if part.key === 'led_vs_participated'}
								<h4 class="mb-1.5 mt-3 text-xs font-medium text-gray-500">{$i18n.t('Collaboration → own direction')}</h4>
								{@render carriedRows(report.signals?.participated_to_led, $i18n.t('No topic moved from a participated paper to a led paper.'))}
							{:else if part.key === 'member_topics'}
								<ul class="mt-3 divide-y divide-gray-100 dark:divide-gray-850">
									{#each report.signals?.members ?? [] as member (member.member)}
										<li class="grid grid-cols-[8rem_minmax(0,1fr)] gap-3 py-2 text-xs">
											<span class="truncate font-medium">{member.name || $i18n.t('Former member')}<span class="ml-1 font-normal text-gray-500">{member.shared}</span></span>
											<span>
												<span class="flex flex-wrap gap-1">{#each member.entities as entity (entity)}<button type="button" class={chipClass} on:click={() => { graphFocus = { entities: [entity] }; showGraph = true; }}>{entity}</button>{/each}</span>
												{#if part.members?.find((item) => item.member === member.member)}<p class="mt-1 leading-relaxed text-gray-700 dark:text-gray-300">{part.members.find((item) => item.member === member.member)?.text}</p>{/if}
											</span>
										</li>
									{/each}
								</ul>
							{/if}
						{/if}
					</section>
				{/each}
				{#if report.report?.recommendations?.length}
					<section>
						<h3 class="mb-2 text-sm font-medium">{$i18n.t('Recommendations')}</h3>
						{@render findingList(report.report.recommendations)}
					</section>
				{/if}
			</div>
		{/if}
	</div>
</Modal>

<Modal bind:show={showGraph} size="xl">
	<div class="flex h-[min(86dvh,820px)] flex-col">
		<div class="flex shrink-0 items-center justify-between border-b border-gray-100 px-4 py-3 dark:border-gray-850">
			<h2 class="text-sm font-medium">{$i18n.t('Graph')}</h2>
			<button type="button" class="rounded-lg p-1" aria-label={$i18n.t('Close')} on:click={() => (showGraph = false)}><X className="size-4" /></button>
		</div>
		<div class="flex min-h-0 flex-1 flex-col overflow-y-auto">
			{#if showGraph}
				<LibraryGraph paperIds={[]} scope={graphScope} originGroup={groupId} allow3d focus={graphFocus ?? undefined}
					onAnalyze={(selection) => openConditions({ ...(report?.conditions ?? {}), entities: selection.entities,
						community: selection.community != null ? { id: selection.community, label: selection.label } : null })} />
			{/if}
		</div>
	</div>
</Modal>

<ConfirmDialog bind:show={showBudget} title={$i18n.t('Estimated cost exceeds balance')}
	message={budget ? $i18n.t(budget.balance === null
		? 'Estimated {{low}}–{{high}} credits. Start the analysis anyway?'
		: 'Estimated {{low}}–{{high}} credits; your balance is {{balance}}. Start the analysis anyway?',
		{ low: formatCredit(budget.low, 2), high: formatCredit(budget.high, 2), balance: formatCredit(budget.balance, 2) }) : ''}
	confirmLabel={$i18n.t('Continue anyway')} cancelLabel={$i18n.t('Cancel')} onConfirm={() => start(true)} />
<ConfirmDialog bind:show={confirmRemove} title={$i18n.t('Delete analysis')} message={$i18n.t('Delete this analysis report?')}
	confirmLabel={$i18n.t('Delete')} onConfirm={remove} />
