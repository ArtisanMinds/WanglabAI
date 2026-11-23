<script lang="ts">
	import { getContext, onDestroy, onMount } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { NotebookPen, Share2 } from 'lucide-svelte';
	import { libraryNoteOverview, type PersonalNoteRow, type GroupNotesRow } from '$lib/apis/library';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import LibraryNoteShareDialog from './LibraryNoteShareDialog.svelte';
	import LibrarySharedNoteList from './LibrarySharedNoteList.svelte';
	import LibraryListToolbar from './LibraryListToolbar.svelte';
	import LibraryWorkspaceHeading from './LibraryWorkspaceHeading.svelte';
	const i18n = getContext<Writable<I18n>>('i18n');
	export let group: string;
	export let groupName: string | undefined = undefined;
	let rows: (PersonalNoteRow | GroupNotesRow)[] = [];
	let term = '', query = '', more = false, loading = true, error = '';
	let shareNote: PersonalNoteRow | null = null, showShare = false;
	let expanded = '';
	let request: AbortController | undefined;
	let timer: ReturnType<typeof setTimeout>;
	async function load(append = false) {
		request?.abort();
		const controller = request = new AbortController();
		if (!append) { rows = []; more = false; expanded = ''; }
		loading = true; error = '';
		try {
			const result = await libraryNoteOverview(localStorage.token, group, query, rows.length, controller.signal);
			if (controller.signal.aborted) return;
			rows = [...rows, ...result.items]; more = result.has_more;
		} catch (reason) {
			if (!controller.signal.aborted) error = reason instanceof Error ? reason.message : String(reason);
		} finally { if (!controller.signal.aborted) loading = false; }
	}
	function submitSearch(value: string) {
		clearTimeout(timer);
		query = value;
		void load();
	}
	function search(value: string) {
		clearTimeout(timer);
		timer = setTimeout(() => submitSearch(value.trim()), 200);
	}
	function noteURL(row: PersonalNoteRow) {
		const params = new URLSearchParams({ from: '/library/notes' });
		if (row.kind === 'note') { params.set('panel', 'notes'); params.set('note', row.id); }
		else if (row.page) params.set('page', String(row.page));
		return `/library/papers/${encodeURIComponent(row.paper_id)}?${params}`;
	}
	function updateGroupNotes(row: GroupNotesRow, counts: Pick<GroupNotesRow, 'notes' | 'annotations' | 'updated_at'>) {
		const others = rows.filter((item) => item.id !== row.id);
		if (counts.notes || counts.annotations) {
			rows = [{ ...row, ...counts }, ...others].sort((a, b) => b.updated_at - a.updated_at || a.id.localeCompare(b.id));
		} else {
			rows = others;
			expanded = '';
			if (!rows.length && more) void load();
		}
	}
	onMount(() => { void load(); });
	onDestroy(() => { request?.abort(); clearTimeout(timer); });
</script>

<section class="flex min-h-0 min-w-0 flex-1 flex-col">
	<LibraryListToolbar bind:query={term} placeholder={$i18n.t(group ? 'Search paper titles' : 'Search notes')}
		onSearch={submitSearch} onSearchInput={search}>
		<LibraryWorkspaceHeading slot="heading" level="h1" title={$i18n.t('Notes')}
			subtitle={group ? groupName ?? $i18n.t('Research group') : $i18n.t('My library')}
			subtitleTooltip={groupName} group={Boolean(group)}>
			<NotebookPen slot="icon" class="size-[18px]" strokeWidth={1.75} />
		</LibraryWorkspaceHeading>
	</LibraryListToolbar>
	<div class="min-h-0 flex-1 overflow-y-auto px-4 pb-5 text-sm [scrollbar-gutter:stable] md:px-6" aria-busy={loading}>
		{#each rows as row (row.id)}
			<div class="border-b border-gray-100 py-3 dark:border-gray-850">
				{#if 'paper_id' in row}
					<div class="flex items-start gap-2">
						<a class="min-w-0 flex-1 break-words" href={noteURL(row)}>
							<span class="line-clamp-2 font-medium">{row.title || row.paper_title}</span>
							<p class="truncate text-xs text-gray-500">{row.paper_title} · {#if row.kind === 'annotation'}{$i18n.t(row.page ? 'Reading page {{number}}' : 'Previous version', { number: row.page })} · {/if}{new Date(row.updated_at * 1000).toLocaleDateString($i18n.language)}</p>
							{#if row.excerpt}<p class="mt-1 line-clamp-2 text-gray-600 dark:text-gray-400">{row.excerpt}</p>{/if}
						</a>
						{#if row.kind === 'note'}<Tooltip content={$i18n.t('Share note')}><button class="rounded-lg p-2 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Share note')} on:click={() => { shareNote = row; showShare = true; }}><Share2 class="size-4" /></button></Tooltip>{/if}
					</div>
				{:else}
					<button class="w-full break-words text-left" aria-expanded={expanded === row.id} on:click={() => expanded = expanded === row.id ? '' : row.id}>
						<span class="font-medium">{row.paper_title}</span>
						<span class="block text-xs text-gray-500">{$i18n.t('Notes')} {row.notes} · {$i18n.t('Annotations')} {row.annotations}</span>
					</button>
					{#if expanded === row.id}<LibrarySharedNoteList shareId={row.id} {group} onWithdraw={(counts) => updateGroupNotes(row, counts)} />{/if}
				{/if}
			</div>
		{/each}
		{#if error}<p class="py-3 text-red-600" role="alert">{$i18n.t(error)}</p>
		{:else if loading}<div class="flex justify-center py-4"><Spinner className="size-4" /></div>
		{:else if !rows.length}<p class="py-6 text-sm text-gray-500">{$i18n.t(query ? 'No results found' : 'No reading notes yet')}</p>
		{:else if more}<button class="my-3 rounded-lg px-3 py-2 hover:bg-gray-100 dark:hover:bg-gray-850" on:click={() => load(true)}>{$i18n.t('Load more')}</button>{/if}
	</div>
</section>
{#if showShare && shareNote}<LibraryNoteShareDialog bind:show={showShare} note={shareNote} />{/if}
