<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, onMount, onDestroy } from 'svelte';
	import Star from '$lib/components/icons/Star.svelte';
	import ChevronDown from '$lib/components/icons/ChevronDown.svelte';
	import ChevronUp from '$lib/components/icons/ChevronUp.svelte';
	import Language from '$lib/components/icons/Language.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import { GripVertical } from 'lucide-svelte';
	import ColumnSettingsModal from '$lib/components/common/ColumnSettingsModal.svelte';
	import Sparkles from '$lib/components/icons/Sparkles.svelte';
	import InfoCircle from '$lib/components/icons/InfoCircle.svelte';
	import Tag from '$lib/components/icons/Tag.svelte';
	import Users from '$lib/components/icons/Users.svelte';
	import UsersSolid from '$lib/components/icons/UsersSolid.svelte';
	import Folder from '$lib/components/icons/Folder.svelte';
	import GarbageBin from '$lib/components/icons/GarbageBin.svelte';
	import Checkbox from '$lib/components/common/Checkbox.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import WorkspaceFileMenu from '$lib/components/projects/WorkspaceFileMenu.svelte';
	import LibraryAuthors from './LibraryAuthors.svelte';
	import LibraryTagList from './LibraryTagList.svelte';
	import LibraryDayHeader from './LibraryDayHeader.svelte';
	import LibraryStatusDot from './LibraryStatusDot.svelte';
	import LibraryTranslationProgress from './LibraryTranslationProgress.svelte';
	import LibrarySupplementBadge from './LibrarySupplementBadge.svelte';
	import { user } from '$lib/stores';
	import { isTranslated, nextSort, paperBib, publicationDate, libraryPaperTags, libraryColumnPreferences, libraryColumnWidths, sortDirection } from '$lib/utils/library';
	import { libraryArticleTypes, type LibraryPaper } from '$lib/apis/library';
	import { resizeLibraryColumn } from '$lib/utils/libraryColumnResize';
	const i18n = getContext<Writable<I18n>>('i18n');

	export let papers: LibraryPaper[] = [];
	export let selected = new Set<string>();
	export let sort = 'updated';
	export let canShare = false;
	export let showShare = false;
	export let busy = false;
	export let timeline = false;
	export let counts = new Map<string, number>();
	const dateFormat = new Intl.DateTimeFormat('sv-SE', {timeZone:'Asia/Shanghai', year:'numeric',month:'2-digit',day:'2-digit'});
	$: dates = papers.map(paper => dateFormat.format(new Date(paper.created_at * 1000)));
	export let onSort: (sort: string) => void;
	export let onTag: (tag: string) => void;
	export let onFavorite: (paper: LibraryPaper) => void;
	export let onAction: (paper: LibraryPaper, action: string) => void;
	export let onDragStart: (event: DragEvent, paper: LibraryPaper) => void;
	export let onDragEnd: () => void;

	type Column = { key: string; label: string; width: number; sort?: string };
	// Title always shows and takes the remaining width; the other columns are each reader's choice.
	const columns: Column[] = [
		{ key: 'authors', label: 'Authors', width: 150 },
		{ key: 'year', label: 'Year', width: 64, sort: 'year' },
		{ key: 'journal', label: 'Journal', width: 170, sort: 'journal' },
		{ key: 'impact', label: 'IF', width: 68, sort: 'impact' },
		{ key: 'quartile', label: 'Journal quartile', width: 150 },
		{ key: 'translation', label: 'Translation', width: 44 },
		{ key: 'pages', label: 'Page count', width: 64 },
		{ key: 'added', label: 'Added', width: 96, sort: 'added' },
		{ key: 'tags', label: 'Tags', width: 160 }
	];
	const defaults = ['authors', 'year', 'journal', 'impact', 'quartile', 'translation', 'added'];
	let columnSettings = libraryColumnPreferences(null, columns.map((column) => column.key), defaults);
	$: visible = columnSettings.filter((column) => column.visible).map((column) => column.id);
	export let showColumns = false;
	let widths: Record<string, number> = {};
	let tableWidth = 0;
	$: storageKey = `libraryColumns:${$user?.id ?? ''}`;
	$: shown = columnSettings.filter((column) => column.visible).map((setting) => columns.find((column) => column.key === setting.id)!).filter(Boolean);
	$: requestedWidth = shown.reduce((sum, column) => sum + (widths[column.key] ?? column.width), 0);
	$: availableWidth = Math.max(0, tableWidth - 180 - (shown.length + 2) * 12 - Math.max(240, tableWidth * 0.25));
	$: columnScale = requestedWidth ? Math.min(1, availableWidth / requestedWidth) : 1;
	$: template = `20px minmax(0,1fr) ${shown.map((column) => `${(widths[column.key] ?? column.width) * columnScale}px`).join(' ')} 160px`;
	let endResize: (() => void) | undefined;
	$: allSelected = papers.length > 0 && papers.every((paper) => selected.has(paper.id));
	$: someSelected = !allSelected && papers.some((paper) => selected.has(paper.id));
	$: rowActions = [
		{ id: 'guide', label: 'AI guide', icon: Sparkles },
		{ id: 'tags', label: 'Tags', icon: Tag },
		{ id: 'move', label: 'Move to bookshelf', icon: Folder },
		{ id: 'delete', label: 'Delete', icon: GarbageBin }
	];

	onMount(() => {
		try {
			const saved = JSON.parse(localStorage.getItem(storageKey) ?? 'null');
			columnSettings = libraryColumnPreferences(saved, columns.map((column) => column.key), defaults);
			widths = libraryColumnWidths(saved?.widths, columns.map((column) => column.key));
		} catch { /* keep defaults */ }
	});
	const persist = () => localStorage.setItem(storageKey, JSON.stringify({ version: 2, visible: columnSettings.filter((column) => column.visible).map((column) => column.id), order: columnSettings.map((column) => column.id), widths }));
	function applyColumns(event: CustomEvent<{ settings: typeof columnSettings; reset: boolean }>) { columnSettings = event.detail.settings; if (event.detail.reset) widths = {}; persist(); }
	function resize(event: PointerEvent, column: Column) {
		endResize?.();
		widths = { ...widths, ...Object.fromEntries(shown.map((item) => [item.key, (widths[item.key] ?? item.width) * columnScale])) };
		endResize = resizeLibraryColumn(event, 48, 480,
			(width) => widths = { ...widths, [column.key]: width },
			() => { endResize = undefined; persist(); });
	}
	onDestroy(() => endResize?.());
	// Shift-click selects or clears the whole range from the previously clicked row.
	let anchor = -1;
	let shift = false;
	function toggle(index: number) {
		const next = new Set(selected), checked = !next.has(papers[index].id);
		const range = shift && anchor >= 0 ? papers.slice(Math.min(anchor, index), Math.max(anchor, index) + 1) : [papers[index]];
		for (const paper of range) { if (checked) next.add(paper.id); else next.delete(paper.id); }
		anchor = index; selected = next;
	}
	function toggleAll() {
		const next = new Set(selected);
		for (const paper of papers) { if (allSelected) next.delete(paper.id); else next.add(paper.id); }
		selected = next;
	}
</script>

<ColumnSettingsModal bind:show={showColumns} columns={columns.map((column) => ({ id: column.key, title: column.label }))}
	settings={columnSettings} defaults={libraryColumnPreferences(null, columns.map((column) => column.key), defaults)} minimumVisible={0} on:apply={applyColumns} />

<div class="library-table-scroll" class:timeline bind:clientWidth={tableWidth}>
<div class="library-table" class:timeline style:--row-template={template}>
	{#if !timeline}
	<div class="table-header hidden items-center gap-3 border-b border-gray-100 py-2 text-xs text-gray-500 dark:border-gray-850 md:grid" role="row">
		<div data-column="select" role="columnheader"><Checkbox state={allSelected ? 'checked' : 'unchecked'} indeterminate={someSelected} ariaLabel={$i18n.t('Select all')} on:change={toggleAll} /></div>
		<div class="min-w-0" data-column="title" role="columnheader" aria-sort={sortDirection(sort, 'title') === null ? 'none' : sortDirection(sort, 'title') === 'asc' ? 'ascending' : 'descending'}><button class="column-sort flex w-full min-w-0 items-center gap-1 text-left" aria-pressed={sortDirection(sort, 'title') !== null} on:click={() => onSort(nextSort(sort, 'title'))}><span class="column-label">{$i18n.t('Title')}</span>{#if sortDirection(sort, 'title') === 'asc'}<ChevronUp className="size-3 shrink-0" />{:else if sortDirection(sort, 'title')}<ChevronDown className="size-3 shrink-0" />{/if}</button></div>
		{#each shown as column (column.key)}
			<div class="column-heading relative flex min-w-0 items-center" role="columnheader" data-column={column.key} aria-sort={column.sort ? sortDirection(sort, column.sort) === null ? 'none' : sortDirection(sort, column.sort) === 'asc' ? 'ascending' : 'descending' : undefined}>
				{#if column.sort}{@const direction = sortDirection(sort, column.sort)}<button class="column-sort flex w-full min-w-0 items-center gap-1 text-left" aria-pressed={direction !== null} on:click={() => onSort(nextSort(sort, column.sort ?? 'updated'))}><span class="column-label">{$i18n.t(column.label)}</span>{#if direction === 'asc'}<ChevronUp className="size-3 shrink-0" />{:else if direction}<ChevronDown className="size-3 shrink-0" />{/if}</button>
				{:else if column.key === 'translation'}<Tooltip content={$i18n.t('Translation')}><Language className="size-3.5" /></Tooltip>
				{:else}<span class="column-label">{$i18n.t(column.label)}</span>{/if}
				<!-- svelte-ignore a11y-no-static-element-interactions -->
				<span class="column-resize absolute -right-2 top-0 h-full w-2 cursor-col-resize rounded hover:bg-gray-200 dark:hover:bg-gray-700" data-resize-column={column.key} title={$i18n.t('Drag to resize')} on:pointerdown={(event) => resize(event, column)}></span>
			</div>
		{/each}
		<div class="flex min-w-0 justify-end" data-column="actions" role="columnheader">
		</div>
	</div>
	{/if}
	{#each papers as paper, index (paper.id)}
		{@const bib = paperBib(paper)}
		{@const tags = libraryPaperTags(paper)}
		{#if timeline && (!index || dates[index] !== dates[index-1])}<LibraryDayHeader day={dates[index]} count={counts.get(dates[index]) ?? 0} />{/if}
		<div class="paper-row group relative items-center gap-3 border-b border-gray-100 py-2.5 dark:border-gray-850 md:grid {selected.has(paper.id) ? 'bg-gray-50 dark:bg-gray-850/50' : ''}" role="row" data-paper-id={paper.id}>
			<!-- svelte-ignore a11y-click-events-have-key-events a11y-no-static-element-interactions -->
			<div class="hidden min-w-0 md:block" role="cell" data-column="select" on:click|capture={(event) => shift = event.shiftKey}><Checkbox state={selected.has(paper.id) ? 'checked' : 'unchecked'} ariaLabel={paper.title} on:change={() => toggle(index)} /></div>
			<div class="paper-title relative min-w-0 pl-3.5" role="cell" data-column="title">
				<LibraryStatusDot state={paper.translation?.active_job ? 'running' : paper.processing} jobStatus={paper.translation?.active_job?.status} />
				<div class="flex min-w-0 items-start gap-2">
					<a class="block min-w-0 flex-1" draggable="false" href={`/library/papers/${encodeURIComponent(paper.id)}`}>
						<div class="truncate text-sm font-medium" title={paper.title}>{paper.title}</div>
						{#if bib.title_translation}<div class="truncate text-xs text-gray-500" title={bib.title_translation}>{bib.title_translation}</div>{/if}
					</a>
					<LibrarySupplementBadge summary={paper.supplement_summary} onClick={() => onAction(paper, 'supplements')} />
				</div>
				<LibraryTranslationProgress progress={paper.translation} activeOnly />
				{#if bib.article_type}<span class="mt-1 inline-block rounded-md bg-gray-100 px-1.5 py-0.5 text-xs text-gray-500 dark:bg-gray-800 dark:text-gray-400">{$i18n.t(libraryArticleTypes[bib.article_type])}</span>{/if}
				<div class="compact-meta mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-gray-500 md:hidden">
					{#if bib.authors?.length}<div class="w-full min-w-0"><LibraryAuthors authors={bib.authors} affiliations={bib.affiliations} compact={true} horizontal={true} /></div>{/if}
					<span class="select-text">{[publicationDate(bib), bib.venue_short || bib.venue, bib.metrics?.impact_factor != null ? 'IF ' + bib.metrics.impact_factor : ''].filter(Boolean).join(' · ')}</span>
				</div>
				{#if tags.length}<div class="mt-1" class:column-tags-visible={visible.includes('tags') && !timeline}><LibraryTagList {tags} {onTag} /></div>{/if}
			</div>
			{#each shown as column (column.key)}
				<div class="paper-cell hidden min-w-0 select-text text-sm text-gray-600 dark:text-gray-300 md:block" role="cell" data-column={column.key}>
					{#if column.key === 'authors'}
						{#if bib.authors?.length}<LibraryAuthors authors={bib.authors} affiliations={bib.affiliations} compact={true} />{:else}–{/if}
					{:else if column.key === 'year'}<span class="tabular-nums" title={publicationDate(bib)}>{bib.year ?? '–'}</span>
					{:else if column.key === 'journal'}<div class="truncate" title={bib.venue}>{bib.venue_short || bib.venue || '–'}</div>
					{:else if column.key === 'impact'}<span class="tabular-nums">{bib.metrics?.impact_factor ?? '–'}</span>
					{:else if column.key === 'quartile'}
						<div class="space-y-0.5 text-xs">
							{#if bib.metrics?.jcr_quartile}<div title={bib.metrics.year ? `JCR (${bib.metrics.year})` : undefined}>JCR {bib.metrics.jcr_quartile}</div>{/if}
							{#if bib.metrics?.cas_quartile}<div title={bib.metrics.cas_year ? `${$i18n.t('CAS quartile')} (${bib.metrics.cas_year})` : undefined}>{$i18n.t('CAS quartile')} {bib.metrics.cas_quartile}</div>{/if}
							{#if !bib.metrics?.jcr_quartile && !bib.metrics?.cas_quartile}–{/if}
						</div>
					{:else if column.key === 'translation'}
						{#if paper.translation?.active_job}<Tooltip content={$i18n.t('Processing PDF')}><Spinner className="size-3.5" /></Tooltip>
						{:else if paper.translation?.not_required}<Tooltip content={$i18n.t('Original')}><Language className="size-4 text-gray-600 dark:text-gray-300" /></Tooltip>
						{:else if isTranslated(paper)}<Tooltip content={$i18n.t('Translated')}><Language className="size-4 text-gray-600 dark:text-gray-300" /></Tooltip>
						{:else}<Tooltip content={$i18n.t('Not translated yet')}><Language className="size-4 text-gray-300 dark:text-gray-700" /></Tooltip>{/if}
					{:else if column.key === 'pages'}<span class="tabular-nums">{paper.page_count ?? '–'}</span>
					{:else if column.key === 'added'}<span class="block truncate text-xs tabular-nums text-gray-500" title={dates[index]}>{dates[index]}</span>
					{:else if column.key === 'tags'}{#if tags.length}<LibraryTagList {tags} {onTag} />{:else}<button class="text-gray-400 hover:text-gray-600 dark:hover:text-gray-200" on:click={() => onAction(paper, 'tags')}>+ {$i18n.t('Add tag')}</button>{/if}
					{/if}
				</div>
			{/each}
			<div class="row-menu flex items-center justify-end">
				<!-- svelte-ignore a11y-no-static-element-interactions -->
				<span class="hidden size-7 shrink-0 cursor-grab touch-none select-none items-center justify-center text-gray-400 active:cursor-grabbing [@media(pointer:fine)]:inline-flex"
					draggable={!busy} title={$i18n.t('Drag to move paper')} aria-hidden="true"
					on:dragstart={(event) => onDragStart(event, paper)} on:dragend={onDragEnd}><GripVertical size={14} /></span>
				<Tooltip content={$i18n.t('Paper information')}><button class="rounded-lg p-1.5 text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Paper information')} on:click={() => onAction(paper, 'info')}><InfoCircle className="size-4" /></button></Tooltip>
				{#if showShare}
					{@const shared = Boolean(paper.shared_group_ids?.length)}
					{@const label = $i18n.t(shared ? 'Already shared' : 'Share to research group')}
					<Tooltip content={label}><button class="rounded-lg p-1.5 enabled:hover:bg-gray-100 disabled:opacity-40 dark:enabled:hover:bg-gray-850 {shared ? 'text-blue-600 dark:text-blue-400' : 'text-gray-500'}" disabled={!canShare} aria-label={label} on:click={() => onAction(paper, 'share')}>{#if shared}<UsersSolid className="size-4" />{:else}<Users className="size-4" />{/if}</button></Tooltip>
				{/if}
				<Tooltip content={$i18n.t(paper.favorite ? 'Remove from favorites' : 'Add to favorites')}><button class="rounded-lg p-1.5 hover:bg-gray-100 dark:hover:bg-gray-850 {paper.favorite ? 'text-amber-500' : 'text-gray-500'}" aria-label={$i18n.t(paper.favorite ? 'Remove from favorites' : 'Add to favorites')} aria-pressed={paper.favorite} on:click={() => onFavorite(paper)}><Star className={paper.favorite ? 'size-4 [&_path]:fill-current' : 'size-4'} /></button></Tooltip>
				<WorkspaceFileMenu name={paper.title} native={true} baseActions={false} disabled={busy} extraActions={rowActions} on:action={(event) => onAction(paper, event.detail)} />
			</div>
		</div>
	{/each}
</div>
</div>

<style>
	.library-table-scroll { min-width: 0; width: 100%; }
	.column-label { min-width: 0; overflow-wrap: anywhere; white-space: normal; }
	.column-sort { min-height: 28px; }
	.column-resize { touch-action: none; z-index: 1; }
	.paper-cell { overflow: hidden; overflow-wrap: anywhere; }
	.paper-cell :global(button) { max-width: 100%; }
	@media (min-width: 768px) {
		.column-tags-visible { display: none; }
		.library-table:not(.timeline) { display: grid; grid-template-columns: var(--row-template); column-gap: 12px; min-width: 0; width: 100%; }
		.library-table > [role='row'] { grid-column: 1 / -1; grid-template-columns: var(--row-template); }
		@supports (grid-template-columns: subgrid) {
			.library-table:not(.timeline) > [role='row'] { grid-template-columns: subgrid; }
		}
	}
	.timeline .paper-row { display:grid; grid-template-columns:minmax(0,1fr) auto !important; align-items:start; }
	.timeline .paper-row > :not(.paper-title):not(.row-menu) { display:none; }
	.timeline .compact-meta { display:flex; }
	@container (max-width: 860px) {
		.column-tags-visible { display: block; }
		.library-table-scroll:not(.timeline) { overflow-x: visible; }
		.library-table:not(.timeline) { display: block; min-width: 0; }
		.library-table > [role='row']:not(.paper-row) { display:none; }
		.paper-row { display:grid; grid-template-columns:minmax(0,1fr) auto !important; align-items:start; }
		.paper-row > :not(.paper-title):not(.row-menu) { display:none; }
		.compact-meta { display:flex; }
	}
</style>
