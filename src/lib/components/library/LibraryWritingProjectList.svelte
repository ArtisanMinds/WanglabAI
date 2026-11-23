<script lang="ts">
	import { getContext, onDestroy, onMount } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { BookOpen, ChevronDown, ChevronUp, Copy, Download, FileDown, Search, UserRoundPlus } from 'lucide-svelte';
	import type { ProjectRow } from '$lib/apis/library/writing';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Pencil from '$lib/components/icons/Pencil.svelte';
	import Folder from '$lib/components/icons/Folder.svelte';
	import Trash from '$lib/components/icons/GarbageBin.svelte';
	import WorkspaceFileMenu from '$lib/components/projects/WorkspaceFileMenu.svelte';
	import Checkbox from '$lib/components/common/Checkbox.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import { libraryColumnWidths } from '$lib/utils/library';
	import { resizeLibraryColumn } from '$lib/utils/libraryColumnResize';
	import LibraryWritingCollaborators from './LibraryWritingCollaborators.svelte';

	export let rows: (ProjectRow & { deleted_at?: number })[];
	export let userId: string | undefined;
	export let busy: boolean;
	export let open: ((project: ProjectRow) => void) | undefined = undefined;
	export let manage: (project: ProjectRow, action: string) => void;
	export let trash = false;
	export let canMove = false;
	export let batch: ((items: ProjectRow[], action: 'source' | 'pdf' | 'trash') => Promise<void>) | undefined = undefined;
	const downloads = [
		{ key: 'pdf', label: 'Download PDF', rowLabel: 'Download PDF for {{name}}', icon: FileDown },
		{ key: 'source', label: 'Download source files', rowLabel: 'Download source files for {{name}}', icon: Download }
	] as const;
	type ColumnKey = 'title' | 'owner' | 'sharing' | 'modified';
	const columns = [
		{ key: 'title', label: 'Title', min: 128, weight: 0 },
		{ key: 'owner', label: 'Owner', min: 64, weight: 0.4 },
		{ key: 'sharing', label: 'Project sharing', min: 80, weight: 0.4 },
		{ key: 'modified', label: 'Last modified', min: 108, weight: 0.6 }
	] as const;
	$: visibleColumns = columns.filter(column => !trash || column.key !== 'sharing');
	let query = '', selected = new Set<string>(), confirmTrash = false, mounted = false, available = 0;
	let sort: ColumnKey = 'modified', descending = true;
	let widths: Record<string, number> = {};
	let endResize: (() => void) | undefined;
	$: storageKey = `libraryWritingColumns:${userId ?? ''}`;
	$: if (mounted) loadWidths(storageKey);
	$: tracks = columnTracks(visibleColumns, widths, available, batch ? 172 : 32);
	$: term = query.trim().toLocaleLowerCase();
	$: collator = new Intl.Collator($i18n.language, { numeric: true, sensitivity: 'base' });
	$: visible = rows.filter(row => !term || [row.title, row.owner_name].some(value => value?.toLocaleLowerCase().includes(term)))
		.sort((left, right) => (descending ? -1 : 1) * compare(left, right, sort, collator));
	$: checked = visible.filter(row => selected.has(row.id));
	const pick = (row: ProjectRow) => {
		const next = new Set(selected);
		if (next.has(row.id)) next.delete(row.id); else next.add(row.id);
		selected = next;
	};
	async function runBatch(action: 'source' | 'pdf' | 'trash') {
		if (!batch || busy || !checked.length) return;
		await batch([...checked], action);
	}

	const i18n = getContext<Writable<I18n>>('i18n');
	onMount(() => { mounted = true; });
	onDestroy(() => endResize?.());

	function loadWidths(key: string) {
		try { widths = libraryColumnWidths(JSON.parse(localStorage.getItem(key) ?? 'null'), columns.map(column => column.key)); }
		catch { widths = {}; }
	}
	function columnTracks(active: typeof visibleColumns, saved: Record<string, number>, tableWidth: number, fixedWidth: number) {
		const minimum = active.reduce((sum, column) => sum + column.min, 0);
		const total = Math.max(minimum, tableWidth - fixedWidth);
		const titleDefault = Math.min(480, tableWidth * .44);
		let remaining = total - minimum;
		const increments = active.map(column => Math.max(0, (saved[column.key] ?? (column.key === 'title' ? titleDefault : column.min)) - column.min));
		const preferred = increments.reduce((sum, width) => sum + width, 0);
		const fraction = preferred ? Math.min(1, remaining / preferred) : 0;
		remaining -= preferred * fraction;
		const flexible = active.map(column => saved[column.key] ? 0 : column.weight);
		const weights = flexible.reduce((sum, weight) => sum + weight, 0);
		return Object.fromEntries(active.map((column, index) => [column.key,
			column.min + increments[index] * fraction + (weights ? remaining * flexible[index] / weights : 0)]));
	}
	function resize(event: PointerEvent, column: typeof columns[number]) {
		endResize?.();
		const key = storageKey;
		endResize = resizeLibraryColumn(event, column.min, 480,
			(width) => widths = { ...widths, [column.key]: width },
			() => { endResize = undefined; localStorage.setItem(key, JSON.stringify(widths)); });
	}
	function compare(left: typeof rows[number], right: typeof rows[number], key: ColumnKey, by: Intl.Collator) {
		switch (key) {
			case 'title': return by.compare(left.title, right.title);
			case 'owner': return by.compare(left.owner_name ?? '', right.owner_name ?? '');
			case 'sharing': return (left.shared_with?.length ?? 0) - (right.shared_with?.length ?? 0);
			case 'modified': return (left.deleted_at ?? left.updated_at) - (right.deleted_at ?? right.updated_at);
		}
	}
	function sortBy(key: ColumnKey) {
		descending = sort === key ? !descending : key === 'modified';
		sort = key;
	}
	$: dateFormat = new Intl.DateTimeFormat($i18n.language || 'zh-CN', {
		timeZone: 'Asia/Shanghai',
		year: 'numeric',
		month: '2-digit',
		day: '2-digit',
		hour: '2-digit',
		minute: '2-digit'
	});

	function actions(project: ProjectRow) {
		return [
			{ id: 'dictionary', label: 'Dictionary', icon: BookOpen },
			...(project.owner_id === userId ? [
				{ id: 'share', label: 'Invite collaborators', icon: UserRoundPlus },
				...(canMove && !project.group_id ? [{ id: 'move', label: 'Move to research group', icon: Folder }] : []),
				{ id: 'delete', label: 'Move to Trash', icon: Trash }
			] : [])
		];
	}
</script>

{#if !trash}
	<div class="flex flex-wrap items-center gap-2 pb-3">
		<label class="flex h-9 min-w-32 max-w-sm flex-1 items-center gap-2 rounded-lg bg-gray-50 px-3 dark:bg-gray-850">
			<Search class="size-4 shrink-0 text-gray-400" aria-hidden="true" />
			<input type="search" class="w-full min-w-0 bg-transparent text-sm outline-none" placeholder={$i18n.t('Search projects')} aria-label={$i18n.t('Search projects')} bind:value={query} on:input={() => selected = new Set()} />
		</label>
		<slot name="create" />
		{#if checked.length && batch}
			<div class="ml-auto flex items-center gap-1">
				{#each [...downloads, {key:'trash',label:'Move to Trash',icon:Trash}] as const as action}
					<Tooltip content={$i18n.t(action.label)}>
						<button type="button" class="grid size-8 place-items-center rounded-md hover:bg-gray-100 disabled:opacity-40 dark:hover:bg-gray-800"
							aria-label={$i18n.t(action.label)} disabled={busy || (action.key === 'trash' && checked.some(row => row.owner_id !== userId))}
							on:click={() => action.key === 'trash' ? confirmTrash = true : runBatch(action.key)}>
							<svelte:component this={action.icon} class="size-4" />
						</button>
					</Tooltip>
				{/each}
			</div>
		{/if}
	</div>
{/if}
<div class="@container min-w-0" bind:clientWidth={available}>
{#if !trash}
	<div class="mb-1 flex flex-wrap items-center gap-1 text-xs text-gray-500 @[640px]:hidden">
		{#each visibleColumns as column (column.key)}
			<button type="button" class="inline-flex min-h-7 items-center gap-1 rounded px-1.5 hover:bg-gray-100 dark:hover:bg-gray-850"
				aria-pressed={sort === column.key} on:click={() => sortBy(column.key)}>
				{$i18n.t(column.label)}
				{#if sort === column.key}<svelte:component this={descending ? ChevronDown : ChevronUp} size={13} />{/if}
			</button>
		{/each}
	</div>
{/if}
<table class="w-full table-fixed text-left text-sm">
	<caption class="sr-only">{$i18n.t(trash ? 'Trash' : 'All projects')}</caption>
	<thead class="border-b border-gray-200 text-xs text-gray-500 dark:border-gray-800 dark:text-gray-400">
		<tr>
			{#if batch}<th scope="col" class="w-8"><Checkbox ariaLabel={$i18n.t('Select all')} disabled={busy || !visible.length}
				state={checked.length && checked.length === visible.length ? 'checked' : 'unchecked'} indeterminate={checked.length > 0 && checked.length < visible.length}
				on:change={() => selected = checked.length === visible.length ? new Set() : new Set(visible.map(row => row.id))}/></th>{/if}
			{#each visibleColumns as column (column.key)}
				<th scope="col" data-project-column={column.key} style:--column-width={`${tracks[column.key]}px`}
					class="project-column relative pr-2 font-medium {column.key === 'title' ? '' : 'hidden @[640px]:table-cell'}"
					aria-sort={sort === column.key ? (descending ? 'descending' : 'ascending') : 'none'}>
					<button type="button" class="flex min-h-8 max-w-full items-center gap-1 text-left" class:hidden={!trash && available < 640}
						on:click={() => sortBy(column.key)}>
						<span class="truncate">{$i18n.t(trash && column.key === 'modified' ? 'Deleted at' : column.label)}</span>
						{#if sort === column.key}<svelte:component this={descending ? ChevronDown : ChevronUp} class="size-3.5 shrink-0" />{/if}
					</button>
					{#if available >= 640}
						<!-- svelte-ignore a11y-no-static-element-interactions -->
						<span class="absolute inset-y-0 right-0 z-10 w-2 touch-none cursor-col-resize rounded hover:bg-gray-200 dark:hover:bg-gray-700"
							data-resize-column={column.key} title={$i18n.t('Drag to resize')} on:pointerdown={(event) => resize(event, column)}></span>
					{/if}
				</th>
			{/each}
			<th class="hidden @[640px]:table-cell" aria-hidden="true"></th>
			<th scope="col" class={batch ? 'w-[8.75rem]' : 'w-8'}><span class="sr-only">{$i18n.t('Actions')}</span></th>
		</tr>
	</thead>
	<tbody class="divide-y divide-gray-100 dark:divide-gray-850">
		{#each visible as project (project.id)}
			{@const date = new Date((project.deleted_at ?? project.updated_at) * 1000)}
			{@const owner = project.owner_name || $i18n.t('Unknown user')}
			<tr>
				{#if batch}<td><Checkbox state={selected.has(project.id) ? 'checked' : 'unchecked'} ariaLabel={project.title} disabled={busy} on:change={() => pick(project)} /></td>{/if}
				<td class="py-2 pr-3">
					{#if open}
						<div class="group flex min-w-0 items-center gap-1"><button type="button" title={project.title} class="max-w-full truncate text-left hover:underline"
							disabled={busy} on:click={() => open?.(project)}>{project.title}</button>
						{#if project.owner_id === userId}<button type="button" title={$i18n.t('Rename project')} aria-label={$i18n.t('Rename project')} disabled={busy}
							class="grid size-7 shrink-0 place-items-center rounded-md hover:bg-gray-100 dark:hover:bg-gray-800 [@media(hover:hover)]:opacity-0 group-hover:!opacity-100 group-focus-within:!opacity-100" on:click={() => manage(project,'rename')}><Pencil className="size-4" /></button>{/if}</div>
					{:else}
						<span class="block truncate" title={project.title}>{project.title}</span>
					{/if}
					<div class="mt-1 flex flex-wrap items-baseline gap-x-2 @[640px]:hidden">
						<span class="max-w-full truncate" title={owner}>{owner}</span>
						<time class="text-xs text-gray-500 dark:text-gray-400" datetime={date.toISOString()}>{dateFormat.format(date)}</time>
						{#if !trash}<div class="min-w-0 basis-full"><LibraryWritingCollaborators members={project.shared_with} /></div>{/if}
					</div>
				</td>
				<td class="hidden truncate py-2 pr-3 @[640px]:table-cell" title={owner}>{owner}</td>
				{#if !trash}<td class="hidden py-2 pr-2 @[640px]:table-cell"><LibraryWritingCollaborators members={project.shared_with} /></td>{/if}
				<td class="hidden py-2 pr-3 text-xs tabular-nums text-gray-500 dark:text-gray-400 @[640px]:table-cell">
					<time datetime={date.toISOString()}>{dateFormat.format(date)}</time>
				</td>
				<td class="hidden @[640px]:table-cell" aria-hidden="true"></td>
				<td class="py-2">
					<div class="flex justify-end gap-1">
						{#if batch}{#each downloads as action (action.key)}<Tooltip content={$i18n.t(action.label)}>
							<button type="button" class="inline-flex size-8 shrink-0 items-center justify-center rounded-md text-gray-500 hover:bg-gray-100 hover:text-gray-900 disabled:opacity-40 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-gray-100"
								aria-label={$i18n.t(action.rowLabel, { name: project.title })}
								disabled={busy} on:click={() => batch?.([project], action.key)}>
								<svelte:component this={action.icon} size={16} />
							</button>
						</Tooltip>{/each}{/if}
						{#if !trash}<button type="button" class="grid size-8 shrink-0 place-items-center rounded-md text-gray-500 hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-gray-800"
							title={$i18n.t('Copy project')} aria-label={$i18n.t('Copy project')} disabled={busy} on:click={() => manage(project,'clone')}><Copy size={16}/></button>{/if}
						<WorkspaceFileMenu name={project.title} triggerLabel={'Project actions for {{name}}'}
							baseActions={false} {trash} disabled={busy} extraActions={actions(project)}
							actionLabels={trash ? { delete: 'Delete permanently' } : {}} on:action={(event) => manage(project, event.detail)} />
					</div>
				</td>
			</tr>
		{/each}
	</tbody>
</table>
</div>
{#if !visible.length && !busy && !trash}<p class="py-5 text-sm text-gray-500">{$i18n.t(term ? 'No results found' : 'No projects yet')}</p>{/if}
<ConfirmDialog bind:show={confirmTrash} title={$i18n.t('Move to Trash')} message={$i18n.t('Move {{count}} projects to Trash?', { count: checked.length })}
	confirmLabel={$i18n.t('Move to Trash')} onConfirm={() => { void runBatch('trash'); }} />

<style>
	@container (min-width: 640px) {
		.project-column { width: var(--column-width); }
	}
</style>
