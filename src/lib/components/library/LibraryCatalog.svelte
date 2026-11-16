<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, onMount, onDestroy } from 'svelte';
	import { goto } from '$app/navigation';
	import { toast } from 'svelte-sonner';
	import { BookOpen, Upload, Search, Star, ChevronLeft, ChevronRight, X, Network } from 'lucide-svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import Modal from '$lib/components/common/Modal.svelte';
	import Selector from '$lib/components/common/Selector.svelte';
	import FolderModal from '$lib/components/layout/Sidebar/Folders/FolderModal.svelte';
	import WorkspaceFileMenu from '$lib/components/projects/WorkspaceFileMenu.svelte';
	import LibraryFolders from './LibraryFolders.svelte';
	import LibraryResearch from './LibraryResearch.svelte';
	import { folderTree } from '$lib/utils/folderTree';
	import { getFolders } from '$lib/apis/folders';
	import { folders as sharedFolders } from '$lib/stores';
	import { listPapers, uploadPaper, updatePaper, deletePaper, searchLibrary, listLibraryFolders, createLibraryFolder, updateLibraryFolder, deleteLibraryFolder, type LibraryPaper, type LibrarySearchHit, type LibraryFolder } from '$lib/apis/library';
	const i18n = getContext<Writable<I18n>>('i18n');
	let papers: LibraryPaper[] = [];
	let results: LibrarySearchHit[] = [];
	let query = '';
	let mode: 'papers' | 'evidence' = 'papers';
	let page = 1;
	let total = 0;
	let busy = true;
	let uploading = false;
	let error = '';
	let input: HTMLInputElement;
	let controller: AbortController | null = null;
	let disposed = false;
	let deleting: LibraryPaper | null = null;
	let confirmDelete = false;
	let folders: LibraryFolder[] = [];
	let rootId = '';
	let folderId: string | null = null;
	let showFolderForm = false;
	let editingFolder: LibraryFolder | null = null;
	let deletingFolder: LibraryFolder | null = null;
	let confirmDeleteFolder = false;
	let mutating = false;
	let moving: { kind: 'paper' | 'folder'; id: string; name: string } | null = null;
	let showMove = false;
	let destination = '';
	let moveError = '';
	let dragged: { kind: 'paper' | 'folder'; id: string } | null = null;
	let dropTarget: string | null = null;
	let showResearch = false;
	$: rows = folderTree(folders, $i18n.language);
	$: destinations = rows.filter((row) => moving?.kind !== 'folder' || (row.folder.id !== moving.id && !row.ancestors.includes(moving.id)))
		.map((row) => ({ value: row.folder.id, label: row.path.join(' / ') }));
	async function loadFolders(syncSidebar = false) {
		const result = await listLibraryFolders(localStorage.token);
		if (disposed) return;
		folders = result.items; rootId = result.root_id;
		if (folderId && !folders.some((folder) => folder.id === folderId)) folderId = null;
		if (syncSidebar) sharedFolders.set(await getFolders(localStorage.token));
	}
	function selectFolder(id: string | null) { folderId = id; mode = 'papers'; void load(true); }
	function createFolder() { editingFolder = null; showFolderForm = true; }
	async function saveFolder(form: { name: string; parent_id?: string | null }) {
		const folder = editingFolder ? await updateLibraryFolder(localStorage.token, editingFolder.id, { name: form.name })
			: await createLibraryFolder(localStorage.token, form.name, form.parent_id ?? rootId);
		await loadFolders(true); selectFolder(folder.id); return folder;
	}
	function folderAction(folder: LibraryFolder, action: string) {
		if (action === 'open') selectFolder(folder.id);
		else if (action === 'rename') { editingFolder = folder; showFolderForm = true; }
		else if (action === 'move') openMove({ kind: 'folder', id: folder.id, name: folder.name });
		else if (action === 'delete') { deletingFolder = folder; confirmDeleteFolder = true; }
	}
	function paperAction(paper: LibraryPaper, action: string) {
		if (action === 'open') void goto(`/library/papers/${encodeURIComponent(paper.id)}`);
		else if (action === 'move') openMove({ kind: 'paper', id: paper.id, name: paper.title });
		else if (action === 'delete') { deleting = paper; confirmDelete = true; }
	}
	function openMove(item: NonNullable<typeof moving>) { moving = item; destination = rootId; moveError = ''; showMove = true; }
	async function moveItem(item: NonNullable<typeof dragged>, target: string) {
		if (mutating || !target) return;
		if (item.kind === 'folder' && (item.id === target || rows.find((row) => row.folder.id === target)?.ancestors.includes(item.id))) return;
		mutating = true;
		try {
			if (item.kind === 'folder') await updateLibraryFolder(localStorage.token, item.id, { parent_id: target });
			else await updatePaper(localStorage.token, item.id, { folder_id: target });
			await loadFolders(true); await load(); showMove = false;
		} finally { mutating = false; }
	}
	async function submitMove() {
		if (!moving) return;
		try { await moveItem(moving, destination); } catch (reason) { moveError = $i18n.t(reason instanceof Error ? reason.message : String(reason)); }
	}
	function dragStart(event: DragEvent, item: NonNullable<typeof dragged>) {
		if (!event.dataTransfer || mutating) { event.preventDefault(); return; }
		dragged = item; event.dataTransfer.effectAllowed = 'move';
		event.dataTransfer.setData('application/x-wanglab-library-item', JSON.stringify(item));
	}
	async function drop(folder: LibraryFolder) {
		const item = dragged; dragged = null; dropTarget = null;
		if (!item) return;
		try { await moveItem(item, folder.id); } catch (reason) { toast.error($i18n.t(reason instanceof Error ? reason.message : String(reason))); }
	}
	async function removeFolder() {
		if (!deletingFolder) return;
		mutating = true;
		try { await deleteLibraryFolder(localStorage.token, deletingFolder.id); await loadFolders(true); await load(); }
		catch (reason) { toast.error($i18n.t(reason instanceof Error ? reason.message : String(reason))); }
		finally { deletingFolder = null; mutating = false; }
	}
	async function load(reset = false) {
		if (reset) page = 1;
		controller?.abort(); const request = new AbortController(); controller = request;
		busy = true; error = '';
		try {
			if (mode === 'evidence') {
				results = query.trim() ? (await searchLibrary(localStorage.token, query, [], request.signal)).items : [];
			} else {
				const response = await listPapers(localStorage.token, query, page, request.signal, folderId);
				papers = response.items; total = response.total;
			}
		} catch (reason) {
			if (!request.signal.aborted) error = reason instanceof Error ? reason.message : String(reason);
		} finally { if (!request.signal.aborted && !disposed) busy = false; }
	}
	async function upload(files: FileList | null) {
		if (!files?.length) return;
		uploading = true; let first: LibraryPaper | undefined;
		try {
			for (const file of Array.from(files)) {
				if (disposed) break;
				const paper = await uploadPaper(localStorage.token, file, folderId ?? rootId); first ??= paper;
			}
			if (!disposed && files.length === 1 && first) await goto(`/library/papers/${encodeURIComponent(first.id)}`);
			else if (!disposed) { await loadFolders(); await load(true); }
		} catch (reason) { toast.error(reason instanceof Error ? reason.message : String(reason)); }
		finally { uploading = false; if (input) input.value = ''; }
	}
	async function favorite(paper: LibraryPaper) {
		try {
			const updated = await updatePaper(localStorage.token, paper.id, { favorite: !paper.favorite });
			papers = papers.map((item) => item.id === paper.id ? updated : item);
		} catch (reason) { toast.error(String(reason)); }
	}
	async function remove() {
		if (!deleting) return;
		try { await deletePaper(localStorage.token, deleting.id); await loadFolders(); await load(); }
		catch (reason) { toast.error(reason instanceof Error ? reason.message : String(reason)); }
		finally { deleting = null; }
	}
	onMount(() => { void Promise.all([loadFolders(), load()]).catch((reason) => { error = message(reason); }); });
	const message = (reason: unknown) => $i18n.t(reason instanceof Error ? reason.message : String(reason));
	onDestroy(() => { disposed = true; controller?.abort(); });
</script>

<ConfirmDialog bind:show={confirmDelete} title={$i18n.t('Remove paper')} message={$i18n.t('Remove this paper and its saved notes from your library?')} confirmLabel={$i18n.t('Delete')} onConfirm={remove} />
<Modal bind:show={showResearch} size="xl"><div class="flex max-h-[85dvh] flex-col"><div class="flex shrink-0 items-center justify-between border-b border-gray-100 px-4 py-3 dark:border-gray-850"><h2 class="text-sm font-medium">{$i18n.t('Research')}</h2><button class="rounded-lg p-1" aria-label={$i18n.t('Close')} on:click={() => showResearch = false}><X size={16} /></button></div><div class="min-h-0 overflow-y-auto">{#if showResearch}<LibraryResearch />{/if}</div></div></Modal>

<ConfirmDialog bind:show={confirmDeleteFolder} title={$i18n.t('Delete folder?')} message={$i18n.t('Delete the empty folder "{{name}}"?', { name: deletingFolder?.name ?? '' })} confirmLabel={$i18n.t('Delete')} onConfirm={removeFolder} />
<FolderModal bind:show={showFolderForm} edit={Boolean(editingFolder)} folderId={editingFolder?.id ?? null} parentId={folderId ?? rootId} availableFolders={folders} {rootId} onSubmit={saveFolder} />
<Modal bind:show={showMove} size="sm">
	<form class="space-y-4 p-5 text-sm" on:submit|preventDefault={submitMove}>
		<div class="flex items-center justify-between gap-3"><h2 class="text-base font-medium">{$i18n.t('Move to folder')}</h2><button type="button" class="rounded-lg p-1" disabled={mutating} aria-label={$i18n.t('Close')} on:click={() => showMove = false}><X size={16} /></button></div>
		<p class="truncate text-gray-500">{moving?.name}</p>
		<Selector bind:value={destination} items={destinations} ariaLabel={$i18n.t('Destination folder')} placeholder={$i18n.t('Choose folder')} searchPlaceholder={$i18n.t('Search folders')} />
		{#if moveError}<p class="text-xs text-red-500" role="alert">{moveError}</p>{/if}
		<div class="flex justify-end gap-2"><button type="button" class="rounded-lg px-3 py-2 hover:bg-gray-100 dark:hover:bg-gray-850" disabled={mutating} on:click={() => showMove = false}>{$i18n.t('Cancel')}</button><button type="submit" class="rounded-lg bg-gray-900 px-3 py-2 text-white disabled:opacity-50 dark:bg-white dark:text-gray-900" disabled={mutating || !destination}>{$i18n.t('Move')}</button></div>
	</form>
</Modal>
<div class="flex h-full min-h-0 flex-col md:flex-row">
	<LibraryFolders {folders} selected={folderId} busy={mutating || uploading} bind:dropTarget dragging={Boolean(dragged)} onSelect={selectFolder} onCreate={createFolder} onAction={folderAction} onDragStart={(event, folder) => dragStart(event, { kind: 'folder', id: folder.id })} onDragEnd={() => { dragged = null; dropTarget = null; }} onDrop={drop} />
	<div class="flex min-h-0 min-w-0 flex-1 flex-col">
	<div class="flex shrink-0 flex-wrap items-center gap-3 px-4 py-3 md:px-6">
		<form class="flex min-w-40 flex-1 items-center gap-2 rounded-xl bg-gray-50 px-3 dark:bg-gray-850" on:submit|preventDefault={() => load(true)}>
			<Search size={16} class="shrink-0 text-gray-400" />
			<input class="min-w-0 flex-1 bg-transparent py-2 text-sm outline-none" bind:value={query} placeholder={$i18n.t(mode === 'papers' ? 'Search papers' : 'Search your documents')} aria-label={$i18n.t('Search papers')} />
		</form>
		<SegmentedControl><button aria-pressed={mode === 'papers'} on:click={() => { mode = 'papers'; load(true); }}>{$i18n.t('Papers')}</button><button aria-pressed={mode === 'evidence'} on:click={() => { mode = 'evidence'; load(true); }}>{$i18n.t('Evidence')}</button></SegmentedControl>
		<input bind:this={input} type="file" class="hidden" accept="application/pdf,.pdf" multiple on:change={() => upload(input.files)} />
		<button on:click={() => showResearch = true} class="flex items-center gap-2 rounded-xl px-3 py-2 text-sm hover:bg-gray-100 dark:hover:bg-gray-850"><Network size={16} />{$i18n.t('Research')}</button>
		<button disabled={uploading} on:click={() => input.click()} class="flex items-center gap-2 rounded-xl bg-gray-900 px-3 py-2 text-sm text-white disabled:opacity-50 dark:bg-white dark:text-gray-900">
			{#if uploading}<Spinner className="size-4" />{:else}<Upload size={16} />{/if}{$i18n.t('Upload PDF')}
		</button>
	</div>
	<div class="min-h-0 flex-1 overflow-auto px-4 pb-5 md:px-6" aria-busy={busy}>
		{#if error}<p class="py-3 text-sm text-red-500" role="alert">{error}</p>{/if}
		{#if busy}<div class="flex justify-center py-12"><Spinner /></div>
		{:else if mode === 'evidence'}
			{#each results as hit (hit.source_id)}
				<a href={`/library/papers/${encodeURIComponent(hit.paper_id)}?page=${hit.page}`} class="mb-2 block rounded-xl border border-gray-100 p-4 hover:bg-gray-50 dark:border-gray-850 dark:hover:bg-gray-850">
					<div class="flex gap-2 text-sm font-medium"><span class="truncate">{hit.title}</span><span class="ml-auto shrink-0 text-xs text-gray-500">{$i18n.t('Page')} {hit.page}</span></div>
					<p class="mt-2 line-clamp-4 whitespace-pre-wrap text-sm text-gray-600 dark:text-gray-300">{hit.text}</p>
				</a>
			{:else}<p class="py-12 text-center text-sm text-gray-500">{$i18n.t(query ? 'No matching evidence found' : 'Search across your papers with source references')}</p>{/each}
		{:else}
			{#each papers as paper (paper.id)}
				<div class="flex items-center gap-3 border-b border-gray-100 py-3 dark:border-gray-850" role="listitem" draggable={!mutating} on:dragstart={(event) => dragStart(event, { kind: 'paper', id: paper.id })} on:dragend={() => { dragged = null; dropTarget = null; }}>
					<BookOpen size={20} class="shrink-0 text-gray-400" />
					<a class="min-w-0 flex-1" href={`/library/papers/${encodeURIComponent(paper.id)}`}><div class="truncate text-sm font-medium">{paper.title}</div><div class="mt-1 flex gap-3 truncate text-xs text-gray-500"><span>{paper.filename}</span>{#if paper.page_count}<span class="shrink-0">{paper.page_count} {$i18n.t('pages')}</span>{/if}</div></a>
					<button class="rounded-lg p-2 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Favorite')} aria-pressed={paper.favorite} on:click={() => favorite(paper)}><Star size={16} fill={paper.favorite ? 'currentColor' : 'none'} /></button>
					<WorkspaceFileMenu name={paper.title} native={true} disabled={mutating} on:action={(event) => paperAction(paper, event.detail)} />
				</div>
			{:else}<div class="flex flex-col items-center gap-3 py-16 text-gray-500"><BookOpen size={32} /><p class="text-sm">{$i18n.t('Upload a PDF to start reading')}</p></div>{/each}
		{/if}
	</div>
	{#if mode === 'papers' && total > 30}<div class="flex shrink-0 items-center justify-center gap-4 border-t border-gray-100 p-3 text-sm dark:border-gray-850"><button disabled={page <= 1 || busy} aria-label={$i18n.t('Previous')} on:click={() => { page--; load(); }}><ChevronLeft size={16} /></button><span>{page} / {Math.ceil(total / 30)}</span><button disabled={page * 30 >= total || busy} aria-label={$i18n.t('Next')} on:click={() => { page++; load(); }}><ChevronRight size={16} /></button></div>{/if}
</div>

</div>
