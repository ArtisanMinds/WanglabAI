<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { BookOpen, Folder, FolderPlus, ChevronRight, ChevronDown } from 'lucide-svelte';
	import { folderTree } from '$lib/utils/folderTree';
	import type { LibraryFolder } from '$lib/apis/library';
	import WorkspaceFileMenu from '$lib/components/projects/WorkspaceFileMenu.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	export let folders: LibraryFolder[] = [];
	export let selected: string | null = null;
	export let busy = false;
	export let dropTarget: string | null = null;
	export let dragging = false;
	export let onSelect: (id: string | null) => void;
	export let onCreate: () => void;
	export let onAction: (folder: LibraryFolder, action: string) => void;
	export let onDragStart: (event: DragEvent, folder: LibraryFolder) => void;
	export let onDragEnd: () => void;
	export let onDrop: (folder: LibraryFolder) => void;
	const i18n = getContext<Writable<I18n>>('i18n');
	let expanded = new Set<string>();
	let mobileOpen = false;
	$: rows = folderTree(folders, $i18n.language);
	$: selectedRow = rows.find((row) => row.folder.id === selected);
	$: if (selectedRow) expanded = new Set([...expanded, ...selectedRow.ancestors]);
	$: visible = rows.filter((row) => row.ancestors.every((id) => expanded.has(id)));
	function choose(id: string | null) { onSelect(id); mobileOpen = false; }
	function toggle(id: string) { const next = new Set(expanded); if (next.has(id)) next.delete(id); else next.add(id); expanded = next; }
</script>

<nav class="shrink-0 border-b border-gray-100 md:w-56 md:border-b-0 md:border-r dark:border-gray-850" aria-label={$i18n.t('Library folders')}>
	<div class="flex h-11 items-center gap-2 px-3">
		<button class="flex min-w-0 flex-1 items-center gap-2 text-left text-sm md:pointer-events-none" aria-expanded={mobileOpen} on:click={() => mobileOpen = !mobileOpen}><Folder size={16} /><span class="truncate">{selectedRow?.folder.name ?? $i18n.t('All papers')}</span><ChevronDown size={14} class="ml-auto md:hidden" /></button>
		<Tooltip content={$i18n.t('Create Folder')}><button class="rounded-lg p-1.5 text-gray-500 hover:bg-gray-100 disabled:opacity-40 dark:hover:bg-gray-850" disabled={busy || !folders.length} aria-label={$i18n.t('Create Folder')} on:click={onCreate}><FolderPlus size={17} /></button></Tooltip>
	</div>
	<div class="max-h-64 overflow-y-auto px-2 pb-2 md:block md:max-h-[calc(100%-2.75rem)]" class:hidden={!mobileOpen}>
		<button class="mb-1 flex w-full items-center gap-2 rounded-lg px-2 py-2 text-left text-sm hover:bg-gray-100 dark:hover:bg-gray-850 {selected === null ? 'bg-gray-100 dark:bg-gray-850' : ''}" aria-current={selected === null ? 'page' : undefined} on:click={() => choose(null)}><BookOpen size={16} />{$i18n.t('All papers')}</button>
		<div role="tree" aria-label={$i18n.t('Library folders')}>
			{#each visible as row (row.folder.id)}
				<div role="treeitem" tabindex="-1" aria-level={row.depth + 1} aria-expanded={row.hasChildren ? expanded.has(row.folder.id) : undefined} aria-selected={selected === row.folder.id}
					class="group flex items-center gap-0.5 rounded-lg text-sm {selected === row.folder.id || dropTarget === row.folder.id ? 'bg-gray-100 dark:bg-gray-850' : ''} {dropTarget === row.folder.id ? 'ring-1 ring-inset ring-gray-400' : ''}"
					style:padding-left={`${row.depth * 12}px`} draggable={!row.folder.is_default && !busy}
					on:dragstart={(event) => onDragStart(event, row.folder)} on:dragend={onDragEnd}
					on:dragover={(event) => { if (dragging && !busy) { event.preventDefault(); if (event.dataTransfer) event.dataTransfer.dropEffect = 'move'; dropTarget = row.folder.id; } }}
					on:dragleave={(event) => { if (!(event.relatedTarget instanceof Node) || !event.currentTarget.contains(event.relatedTarget)) dropTarget = null; }}
					on:drop|preventDefault|stopPropagation={() => { dropTarget = null; onDrop(row.folder); }}>
					<button class="flex size-6 shrink-0 items-center justify-center rounded-md text-gray-400" disabled={!row.hasChildren} aria-label={$i18n.t(expanded.has(row.folder.id) ? 'Collapse folder' : 'Expand folder')} on:click={() => toggle(row.folder.id)}>{#if row.hasChildren}<ChevronRight size={13} class={expanded.has(row.folder.id) ? 'rotate-90' : ''} />{/if}</button>
					<button class="flex min-w-0 flex-1 items-center gap-1.5 py-2 text-left" title={row.path.join(' / ')} on:click={() => choose(row.folder.id)}><Folder size={15} class="shrink-0 text-gray-500" /><span class="truncate">{row.folder.name}</span>{#if row.folder.paper_count}<span class="ml-auto shrink-0 text-xs text-gray-400">{row.folder.paper_count}</span>{/if}</button>
					<WorkspaceFileMenu name={row.folder.name} directory={true} disabled={busy} allowMove={!row.folder.is_default} on:action={(event) => onAction(row.folder, event.detail)} />
				</div>
			{/each}
		</div>
	</div>
</nav>
