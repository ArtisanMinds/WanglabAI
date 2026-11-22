<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { Files, Folder, NotebookPen, Trash2 } from 'lucide-svelte';
	import type { ProjectRow } from '$lib/apis/library/writing';
	import { formatFileSize } from '$lib/utils';
	import LibraryStorageFooter from './LibraryStorageFooter.svelte';
	import LibraryWorkspaceSidebar from './LibraryWorkspaceSidebar.svelte';
	import LibraryWorkspaceTabs from './LibraryWorkspaceTabs.svelte';

	export let group: string;
	export let templatesHref: string;
	export let templatesPage: boolean;
	export let rows: ProjectRow[];
	export let projectId: string | undefined;
	export let projectBytes: number | undefined = undefined;
	export let folderBytes: number | undefined = undefined;
	export let busy: boolean;
	export let storageRevision: number;
	export let showOverview: () => void;
	export let openTrash: () => void;
	export let openProject: (project: ProjectRow) => void;

	const i18n = getContext<Writable<I18n>>('i18n');
	const rowClass = 'flex h-8 w-full min-w-0 items-center gap-1.5 rounded-md pl-[22px] pr-2 text-left text-sm hover:bg-gray-50 dark:hover:bg-gray-850';
	const activeClass = 'bg-gray-100 dark:bg-gray-850 hover:bg-gray-100';
	const iconClass = 'size-[15px] shrink-0 text-gray-500 dark:text-gray-400';
	$: overview = !templatesPage && !projectId;
</script>

<LibraryWorkspaceSidebar id="library-writing-sidebar">
	<div class="flex h-full min-h-0 flex-col">
	{#if projectId && !templatesPage}
		<div class="min-h-0 flex-1"><slot name="files" /></div>
	{:else}
	<nav class="flex min-h-0 flex-1 flex-col" aria-label={$i18n.t('Writing')}>
		<div class="shrink-0 px-3 pb-1 pt-3"><LibraryWorkspaceTabs {group} writing /></div>
		<div class="min-h-0 flex-1 overflow-y-auto px-2 pb-3 pt-2">
			<button type="button" class="{rowClass} {overview ? activeClass : ''}" disabled={busy}
				aria-current={overview ? 'page' : undefined} on:click={showOverview}>
				<NotebookPen class={iconClass} strokeWidth={1.75} aria-hidden="true" />
				<span class="truncate">{$i18n.t('My writing')}</span>
			</button>
			<a class="{rowClass} {templatesPage ? activeClass : ''}" href={templatesHref}
				aria-current={templatesPage ? 'page' : undefined}>
				<Files class={iconClass} strokeWidth={1.75} aria-hidden="true" />
				<span class="truncate">{$i18n.t('Template library')}</span>
			</a>
			<div class="mt-3 flex h-7 items-center justify-between gap-1 pl-2 pr-1">
				<h2 class="truncate text-xs font-medium text-gray-400">{$i18n.t('Projects')}</h2>
				<div class="flex shrink-0 items-center"><slot name="actions" /></div>
			</div>
			{#each rows as project (project.id)}
				{@const active = !templatesPage && project.id === projectId}
				<button type="button" class="{rowClass} {active ? activeClass : ''}" disabled={busy}
					aria-current={active ? 'page' : undefined} title={project.title} on:click={() => openProject(project)}>
					<Folder class={iconClass} strokeWidth={1.75} aria-hidden="true" />
					<span class="min-w-0 flex-1 truncate">{project.title}</span>
					<span class="shrink-0 text-xs tabular-nums text-gray-400">{formatFileSize(project.size_bytes)}</span>
				</button>
			{/each}
		</div>
	</nav>
	{/if}
	<div class="shrink-0 border-t border-gray-100 px-2 py-1 dark:border-gray-850">
		<button type="button" class={rowClass} disabled={busy} on:click={openTrash}>
			<Trash2 class={iconClass} strokeWidth={1.75} aria-hidden="true" /><span>{$i18n.t('Trash')}</span>
		</button>
	</div>
	<LibraryStorageFooter {group} refresh={storageRevision} {projectBytes} {folderBytes} />
	</div>
</LibraryWorkspaceSidebar>
