<script lang="ts">
	import { getContext, untrack, type Snippet } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { ChevronDown, ChevronRight, Folder, FolderOpen, RotateCw } from 'lucide-svelte';
	import BarsArrowUp from '$lib/components/icons/BarsArrowUp.svelte';
	import ArrowDownTray from '$lib/components/icons/ArrowDownTray.svelte';
	import Pencil from '$lib/components/icons/Pencil.svelte';
	import GarbageBin from '$lib/components/icons/GarbageBin.svelte';
	import WorkspaceFileMenu from '$lib/components/projects/WorkspaceFileMenu.svelte';
	import type { Figure, Source } from '$lib/apis/library/writing';
	import LibraryWritingFileIcon from './LibraryWritingFileIcon.svelte';

	type Node = { name: string; path: string } & (
		{ kind: 'folder'; children: Map<string, Node> } | { kind: 'source' | 'figure' }
	);

	let { files, figures, folders = [], selected = '', folder = '', editable = false, disabled = false, refreshing = false, portal, openSource, openFigure, onFolder, onRefresh, onDownload, onAction, children }: {
		files: Source[];
		figures: Figure[];
		folders?: string[];
		selected?: string;
		folder?: string;
		editable?: boolean;
		disabled?: boolean;
		refreshing?: boolean;
		portal?: HTMLElement;
		openSource: (path: string) => void;
		openFigure: (path: string) => void;
		onFolder: (path: string) => void;
		onRefresh: () => void;
		onDownload: (path: string) => void;
		onAction: (action: 'rename' | 'delete', item: { path: string; directory: boolean }) => void;
		children?: Snippet;
	} = $props();

	const i18n = getContext<Writable<I18n>>('i18n');
	const row = 'flex min-h-8 min-w-0 flex-1 items-center gap-1.5 rounded-md px-2 text-left text-sm text-gray-700 hover:bg-gray-100 disabled:opacity-50 dark:text-gray-200 dark:hover:bg-gray-850';
	const editActions = [{ id: 'rename', label: 'Rename', icon: Pencil }, { id: 'delete', label: 'Delete', icon: GarbageBin }];
	const downloadActions = [{ id: 'download', label: 'Download', icon: ArrowDownTray }];
	const fileActions = [...downloadActions, ...editActions];
	let descending = $state(false);
	let expanded = $state(new Set<string>());
	const tree = $derived(createTree(files, figures, folders));
	$effect(() => {
		const path = folder ? `${folder}/` : selected;
		untrack(() => expandParents(path));
	});

	function createTree(sources: Source[], images: Figure[], directories: string[]) {
		const root = new Map<string, Node>();
		function addFolders(parts: string[]) {
			let children = root;
			for (const [index, name] of parts.entries()) {
				let folder = children.get(name);
				if (!folder) {
					folder = { name, path: parts.slice(0, index + 1).join('/'), kind: 'folder', children: new Map() };
					children.set(name, folder);
				}
				if (folder.kind === 'folder') children = folder.children;
			}
			return children;
		}
		for (const directory of directories) addFolders(directory.split('/'));
		for (const file of [...sources.map(file => ({ path: file.path, kind: 'source' as const })), ...images.map(file => ({ path: file.path, kind: 'figure' as const }))]) {
			const parts = file.path.split('/');
			const name = parts.pop()!;
			addFolders(parts).set(name, { name, ...file });
		}
		return root;
	}

	function sorted(nodes: Map<string, Node>, language: string, direction: number) {
		return [...nodes.values()].sort((a, b) =>
			Number(b.kind === 'folder') - Number(a.kind === 'folder') || direction * a.name.localeCompare(b.name, language, { numeric: true })
		);
	}

	function expandParents(path: string) {
		const folders = path.split('/').slice(0, -1);
		if (folders.length) expanded = new Set([...expanded, ...folders.map((_, index) => folders.slice(0, index + 1).join('/'))]);
	}

	function toggle(path: string) {
		const paths = new Set(expanded);
		if (paths.delete(path)) onFolder(path.split('/').slice(0, -1).join('/'));
		else { paths.add(path); onFolder(path); }
		expanded = paths;
	}
</script>

<nav class="flex h-full min-h-0 flex-col px-2 pb-3 pt-2" aria-label={$i18n.t('File tree')}>
	<div class="flex min-h-8 shrink-0 items-center justify-between gap-1 pl-2 pr-1">
		<h2 class="truncate text-xs font-medium text-gray-500 dark:text-gray-400">{$i18n.t('File tree')}</h2>
		<div class="flex shrink-0 items-center">
			{@render children?.()}
			<button type="button" class="inline-flex size-8 items-center justify-center rounded-md text-gray-500 hover:bg-gray-100 disabled:opacity-50 dark:hover:bg-gray-800"
				aria-label={$i18n.t('Refresh')} title={$i18n.t('Refresh')} aria-busy={refreshing} {disabled} onclick={onRefresh}>
				<RotateCw size={16} class={refreshing ? 'animate-spin' : ''} aria-hidden="true" />
			</button>
			<button type="button" class="inline-flex size-8 items-center justify-center rounded-md text-gray-500 hover:bg-gray-100 aria-pressed:text-blue-600 dark:hover:bg-gray-800 dark:aria-pressed:text-blue-400"
				aria-label={$i18n.t('Sort files descending')} aria-pressed={descending}
				title={$i18n.t(descending ? 'Ascending' : 'Descending')} onclick={() => descending = !descending}>
				<BarsArrowUp className={descending ? 'size-4' : 'size-4 -scale-y-100'} />
			</button>
		</div>
	</div>
	<div class="min-h-0 flex-1 overflow-auto">
		{@render branches(tree)}
	</div>
</nav>

{#snippet branches(nodes: Map<string, Node>)}
	<ul>
		{#each sorted(nodes, $i18n.language, descending ? -1 : 1) as node (node.path)}
			{@const open = expanded.has(node.path)}
			<li>
				<div class="flex items-center" data-upload-folder={node.kind === 'folder' ? node.path : node.path.split('/').slice(0,-1).join('/')}>
				{#if node.kind === 'folder'}
					<button type="button" class="{row} aria-[current=true]:bg-gray-100 dark:aria-[current=true]:bg-gray-850" aria-current={folder === node.path || undefined} aria-expanded={open} onclick={() => toggle(node.path)}>
						{#if open}<ChevronDown size={14} class="shrink-0" aria-hidden="true" /><FolderOpen size={15} class="shrink-0" aria-hidden="true" />
						{:else}<ChevronRight size={14} class="shrink-0" aria-hidden="true" /><Folder size={15} class="shrink-0" aria-hidden="true" />{/if}
						<span class="truncate" title={node.name}>{node.name}</span>
					</button>
				{:else}
					<button type="button" class="{row} ps-7 aria-[current=true]:bg-gray-100 aria-[current=true]:font-semibold dark:aria-[current=true]:bg-gray-850"
						aria-current={node.path === selected || undefined} {disabled} title={node.path}
						onclick={() => node.kind === 'source' ? openSource(node.path) : openFigure(node.path)}>
						<LibraryWritingFileIcon path={node.path} figure={node.kind === 'figure'} />
						<span class="truncate">{node.name}</span>
					</button>
				{/if}
				{#if editable || node.kind !== 'folder'}
					<WorkspaceFileMenu name={node.name} {disabled} {portal} baseActions={false}
						extraActions={node.kind === 'folder' ? editActions : editable ? fileActions : downloadActions}
						on:action={(event) => {
							if (event.detail === 'download') onDownload(node.path);
							else onAction(event.detail, {path: node.path, directory: node.kind === 'folder'});
						}} />
				{/if}
				</div>
				{#if node.kind === 'folder' && open}<div class="ms-3 border-s border-gray-100 ps-1 dark:border-gray-850">{@render branches(node.children)}</div>{/if}
			</li>
		{/each}
	</ul>
{/snippet}
