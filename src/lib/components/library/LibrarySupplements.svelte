<script context="module" lang="ts">
	export type SupplementCache = {
		key: string; time: number;
		result: Awaited<ReturnType<typeof import('$lib/apis/library').listSupplements>>;
		tab: import('./LibrarySupplementTabs.svelte').SupplementTab;
		groups: ReturnType<typeof import('./LibrarySupplementTabs.svelte').groupItems>;
	};
</script>

<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, onDestroy } from 'svelte';
	import { toast } from 'svelte-sonner';
	import {
		File as FileIcon, FileArchive, FileAudio, FileCode, FileImage, FileSpreadsheet, FileText, FileVideo, Paperclip, Play
	} from 'lucide-svelte';
	import Modal from '$lib/components/common/Modal.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import WorkspaceFileMenu from '$lib/components/projects/WorkspaceFileMenu.svelte';
	import Download from '$lib/components/icons/ArrowDownTray.svelte';
	import Eye from '$lib/components/icons/Eye.svelte';
	import Pencil from '$lib/components/icons/Pencil.svelte';
	import Trash from '$lib/components/icons/GarbageBin.svelte';
	import X from '$lib/components/icons/XMark.svelte';
	import LibrarySupplementPreview, { supplementFacts } from './LibrarySupplementPreview.svelte';
	import LibrarySupplementUpload from './LibrarySupplementUpload.svelte';
	import LibrarySupplementTabs, { categories, groupItems, tabForItem, isMediaFile, type SupplementTab as Module } from './LibrarySupplementTabs.svelte';
	import { user } from '$lib/stores';
	import { formatFileSize } from '$lib/utils';
	import {
		listSupplements, removeSupplement, renameSupplement, supplementUrl, uploadSupplement,
		type LibrarySupplement, type LibrarySupplementKind, type LibrarySupplementOwner, type LibrarySupplementCounts
	} from '$lib/apis/library';
	const i18n = getContext<Writable<I18n>>('i18n');

	export let owner: LibrarySupplementOwner;
	/** Share dialog: checkboxes choose what is published; all are chosen once loaded. */
	export let selectable = false;
	export let cache: SupplementCache | null = null;
	export let initialCounts: LibrarySupplementCounts | undefined = undefined;
	export let selected: string[] | null = null;
	export let busy = false;
	export let onChange: (items: LibrarySupplement[]) => void = () => {};
	export let manage = true;
	export let onPreview: ((item: LibrarySupplement, page: number) => void) | undefined = undefined;
	export let initial: { id: string; page?: number } | null = null;

	const LIMIT = 1024 ** 3;
	const icons: Record<LibrarySupplementKind, typeof FileIcon> = {
		video: FileVideo, audio: FileAudio, image: FileImage, pdf: FileText, document: FileText,
		data: FileSpreadsheet, archive: FileArchive, code: FileCode, other: FileIcon
	};
	let activeTab: Module = 'data';
	type Upload = { key: number; file: File; owner: LibrarySupplementOwner; module: Module; processing: LibrarySupplement['processing']; progress: number; state: 'waiting' | 'uploading' | 'failed'; error: string; controller: AbortController };
	let items: LibrarySupplement[] = [];
	let canEdit = false;
	// In a group every member adds materials; only managers remove them.
	let canRemove = false;
	let loading = true;
	let uploads: Upload[] = [];
	let uploadKey = 0;
	let running = false;
	let viewing: LibrarySupplement | null = null;
	let viewingPage = 1;
	let showViewer = false;
	let removing: LibrarySupplement | null = null;
	let confirmRemove = false;
	let renaming = '';
	let renameValue = '';
	let request: AbortController;
	let chosenTab = false;
	let listed = false;
	$: shared = 'shareId' in owner;
	$: ownerKey = JSON.stringify(owner);
	$: loadKey = JSON.stringify([$user?.id, owner]);
	$: void load(loadKey);
	$: busy = uploads.some((upload) => upload.state !== 'failed');
	let grouped = groupItems(items);
	$: tabCounts = listed ? { data: grouped.data.length, videos: grouped.videos.length, wechat: grouped.wechat.length } : initialCounts;
	$: moduleItems = grouped[activeTab];
	$: activeCategory = categories.find((tab) => tab.id === activeTab) ?? categories[0];
	$: moduleUploads = uploads.filter((upload) => upload.module === activeTab && JSON.stringify(upload.owner) === ownerKey);
	const message = (reason: unknown) => $i18n.t(reason instanceof Error ? reason.message : String(reason));
	const mayEditItem = (item: LibrarySupplement) => shared ? canRemove || item.added_by === $user?.id : canEdit;

	async function load(key: string) {
		request?.abort();
		request = new AbortController();
		const { signal } = request;
		const counts = cache?.groups;
		const sameCounts = !initialCounts || (counts && categories.every(tab => counts[tab.id].length === initialCounts?.[tab.id]));
		const cached = cache?.key === key && sameCounts && Date.now() - cache.time < 15000 ? cache : null;
		loading = true; listed = false; chosenTab = false;
		items = []; grouped = groupItems(items); canEdit = false; canRemove = false;
		activeTab = categories.find(tab => initialCounts?.[tab.id])?.id ?? 'data';
		try {
			const result = cached?.result ?? await listSupplements(localStorage.token, owner, { filesOnly: true, signal });
			if (signal.aborted) return;
			listed = true;
			items = result.items; canEdit = result.can_edit; canRemove = result.can_remove ?? result.can_edit;
			grouped = cached?.groups ?? groupItems(items);
			if (!chosenTab) activeTab = cached?.tab ?? categories.find(tab => grouped[tab.id].length)?.id ?? 'data';
			cache = { key, time: cached?.time ?? Date.now(), result, tab: activeTab, groups: grouped };
			if (selectable && selected === null) selected = items.map((item) => item.id);
			if (initial) {
				const focused = items.find((item) => item.id === initial?.id);
				if (focused) { activeTab = tabForItem(focused); primary(focused, initial.page); }
				else toast.error($i18n.t('Supplementary material not found'));
			}
		} catch (reason) { if (!signal.aborted) toast.error(message(reason)); }
		finally { if (!signal.aborted) loading = false; }
	}
	function changed(next: LibrarySupplement[]) {
		items = next; grouped = groupItems(items);
		cache = { key: loadKey, time: Date.now(), tab: activeTab, groups: grouped,
			result: { items, can_edit: canEdit, can_remove: canRemove } };
		onChange(items);
	}
	function selectTab(tab: Module) {
		chosenTab = true;
		if (cache?.key === loadKey) cache = { ...cache, tab };
	}

	function add(module: Module, files: FileList) {
		if (!canEdit || !files?.length) return;
		const selectedFiles = Array.from(files).filter((file) => {
			if (module !== 'wechat' || /\.pdf$/i.test(file.name)) return true;
			toast.error(`${file.name}: ${$i18n.t('Choose a PDF file')}`);
			return false;
		});
		uploads = [...uploads, ...selectedFiles.map((file): Upload => ({
			key: ++uploadKey, file, owner, module: module === 'wechat' ? 'wechat' : isMediaFile(file) ? 'videos' : 'data',
			processing: module === 'wechat' ? 'index' : 'archive', progress: 0,
			state: file.size > LIMIT ? 'failed' : 'waiting',
			error: file.size > LIMIT ? $i18n.t('Supplementary materials are limited to 1 GB per file') : '', controller: new AbortController()
		}))];
		if (selectedFiles.length && module !== 'wechat' && selectedFiles.every(isMediaFile)) activeTab = 'videos';
		void drain();
	}
	async function drain() {
		if (running) return;
		running = true;
		try {
			for (let upload = uploads.find((entry) => entry.state === 'waiting'); upload; upload = uploads.find((entry) => entry.state === 'waiting')) {
				const current = upload;
				current.state = 'uploading'; uploads = uploads;
				try {
					const item = await uploadSupplement(localStorage.token, current.owner, current.file, (fraction) => { current.progress = fraction; uploads = uploads; }, current.controller.signal, current.processing, current.module === 'wechat' ? 'wechat' : undefined);
					uploads = uploads.filter((entry) => entry !== current);
					if (JSON.stringify(current.owner) !== ownerKey) continue;
					if (selectable) selected = [...(selected ?? []), item.id];
					changed([...items, item]);
				} catch (reason) {
					if (current.controller.signal.aborted) uploads = uploads.filter((entry) => entry !== current);
					else { current.state = 'failed'; current.error = message(reason); uploads = uploads; }
				}
			}
		} finally { running = false; }
	}
	function cancel(upload: Upload) {
		upload.controller.abort();
		uploads = uploads.filter((entry) => entry !== upload);
	}
	function primary(item: LibrarySupplement, page = 1) {
		if (item.preview && onPreview) onPreview(item, page);
		else if (item.preview) { viewing = item; viewingPage = page; showViewer = true; }
		else download(item);
	}
	function download(item: LibrarySupplement) {
		const link = document.createElement('a');
		link.href = supplementUrl(owner, item.id, true); link.download = item.name; link.click();
	}
	function actions(item: LibrarySupplement, manage: boolean) {
		return [
			...(item.preview ? [{ id: 'view', label: item.preview === 'video' || item.preview === 'audio' ? 'Play' : 'Preview', icon: item.preview === 'video' || item.preview === 'audio' ? Play : Eye }] : []),
			{ id: 'download', label: 'Download', icon: Download },
			...(manage && mayEditItem(item) ? [{ id: 'rename', label: 'Rename', icon: Pencil }] : []),
			...(manage && canRemove ? [{ id: 'remove', label: 'Remove', icon: Trash }] : [])
		];
	}
	function act(item: LibrarySupplement, action: string) {
		if (action === 'view') primary(item);
		else if (action === 'download') download(item);
		else if (action === 'rename') { renaming = item.id; renameValue = item.name; }
		else if (action === 'remove') { removing = item; confirmRemove = true; }
	}
	async function rename(item: LibrarySupplement) {
		if (renaming !== item.id) return;
		const name = renameValue.trim();
		renaming = '';
		if (!name || name === item.name) return;
		const key = loadKey;
		try {
			const saved = await renameSupplement(localStorage.token, owner, item.id, name);
			if (key !== loadKey) return;
			changed(items.map((entry) => entry.id === saved.id ? saved : entry));
		} catch (reason) { toast.error(message(reason)); }
	}
	async function remove() {
		const item = removing;
		if (!item) return;
		const key = loadKey;
		try {
			await removeSupplement(localStorage.token, owner, item.id);
			if (key !== loadKey) return;
			if (selectable) selected = (selected ?? []).filter((id) => id !== item.id);
			changed(items.filter((entry) => entry.id !== item.id));
		} catch (reason) { toast.error(message(reason)); }
		finally { removing = null; }
	}
	function toggle(id: string) {
		selected = (selected ?? []).includes(id) ? (selected ?? []).filter((value) => value !== id) : [...(selected ?? []), id];
	}
	const focus = (node: HTMLInputElement) => {
		node.focus();
		const extension = renameValue.lastIndexOf('.');
		node.setSelectionRange(0, extension > 0 ? extension : renameValue.length);
	};
	onDestroy(() => { request?.abort(); for (const upload of uploads) upload.controller.abort(); });
</script>

<ConfirmDialog bind:show={confirmRemove} title={$i18n.t('Remove supplementary material')}
	message={$i18n.t(shared ? 'Remove “{{name}}” from the group share? Members can no longer open it.' : 'Remove “{{name}}”?', { name: removing?.name ?? '' })}
	confirmLabel={$i18n.t('Remove')} onConfirm={remove} />
<Modal bind:show={showViewer} size={viewing?.preview === 'pdf' ? 'xl' : 'lg'}>
	{#if showViewer && viewing}
		<LibrarySupplementPreview {owner} item={viewing} page={viewingPage} onClose={() => showViewer = false} />
	{/if}
</Modal>

<div class="space-y-2 text-sm">
	<LibrarySupplementTabs bind:value={activeTab} counts={tabCounts} {loading} onSelect={selectTab} />
		<section class="flex flex-col gap-2" aria-label={$i18n.t(activeCategory.label)}>
			{#if canEdit && manage}
				<LibrarySupplementUpload kind={activeTab} onFiles={(files) => add(activeTab, files)} />
			{/if}
			<ul>
				{#each moduleUploads as upload (upload.key)}
					<li class="flex h-12 items-center gap-3">
						<span class="supplement-kind"><Paperclip class="size-4" /></span>
						<div class="min-w-0 flex-1">
							<p class="truncate" title={upload.file.name}>{upload.file.name}</p>
							{#if upload.state === 'failed'}<p class="truncate text-xs text-red-500" title={upload.error}>{upload.error}</p>
							{:else}<div class="mt-1.5 h-1 overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800"><div class="h-full rounded-full bg-gray-900 transition-[width] dark:bg-white" style:width={`${Math.round(upload.progress * 100)}%`}></div></div>{/if}
						</div>
						<span class="w-10 shrink-0 text-right text-xs tabular-nums text-gray-400">{upload.state === 'failed' ? '' : upload.state === 'waiting' ? '…' : `${Math.round(upload.progress * 100)}%`}</span>
						<button type="button" class="supplement-icon" aria-label={$i18n.t(upload.state === 'failed' ? 'Dismiss' : 'Cancel')} on:click={() => cancel(upload)}><X className="size-3.5" /></button>
					</li>
				{/each}
				{#each moduleItems as item (item.id)}
					<li class="flex items-center gap-3 {selectable ? 'h-10' : 'min-h-14 border-b border-gray-100 py-2 last:border-b-0 dark:border-gray-850'}">
						{#if selectable}<input type="checkbox" class="size-3.5 shrink-0" checked={selected?.includes(item.id)} aria-label={item.name} on:change={() => toggle(item.id)} />{/if}
						<span class="supplement-kind"><svelte:component this={icons[item.kind] ?? FileIcon} class="size-4" /></span>
						<div class="relative min-w-0 flex-1">
							{#if manage && renaming === item.id}
								<input use:focus bind:value={renameValue} maxlength="255" aria-label={$i18n.t('Rename')} class="w-full rounded-lg bg-gray-50 px-2 py-0.5 outline-none dark:bg-gray-850"
									on:keydown={(event) => { if (event.key === 'Enter') rename(item); if (event.key === 'Escape') { event.stopPropagation(); renaming = ''; } }} on:blur={() => rename(item)} />
							{:else if selectable}<p class="truncate" title={item.name}>{item.name}</p>
							{:else}<button type="button" class="block max-w-full truncate text-left hover:text-blue-600 dark:hover:text-blue-400" title={item.note || item.name} on:click={() => primary(item)}>{item.name}</button>{/if}
							{#if !selectable}
								<p class="truncate text-xs tabular-nums text-gray-500">{supplementFacts(item)}</p>
							{/if}
						</div>
						{#if selectable}<span class="shrink-0 text-xs tabular-nums text-gray-400">{formatFileSize(item.size)}</span>
						{:else}
							<Tooltip content={$i18n.t(item.preview === 'video' || item.preview === 'audio' ? 'Play' : item.preview ? 'Preview' : 'Download')}>
								<button type="button" class="supplement-icon" aria-label={$i18n.t(item.preview === 'video' || item.preview === 'audio' ? 'Play' : item.preview ? 'Preview' : 'Download')} on:click={() => primary(item)}>
									{#if item.preview === 'video' || item.preview === 'audio'}<Play class="size-3.5" />{:else if item.preview}<Eye className="size-3.5" />{:else}<Download className="size-3.5" />{/if}
								</button>
							</Tooltip>
							<WorkspaceFileMenu name={item.name} baseActions={false} extraActions={actions(item, manage)} on:action={(event) => act(item, event.detail)} />
						{/if}
					</li>
				{:else}
					{#if loading}<li class="flex h-10 items-center justify-center"><Spinner className="size-4" /></li>
					{:else if !moduleUploads.length && !(canEdit && manage)}<li class="flex h-10 items-center text-xs text-gray-400">{$i18n.t(activeCategory.empty)}</li>{/if}
				{/each}
			</ul>
		</section>
</div>

<style>
	.supplement-kind { display:flex; width:32px; height:32px; flex-shrink:0; align-items:center; justify-content:center; border-radius:8px; background:rgb(128 128 128 / .08); color:rgb(107 114 128); }
	.supplement-icon { display:flex; width:28px; height:28px; flex-shrink:0; align-items:center; justify-content:center; border-radius:8px; color:rgb(107 114 128); }
	.supplement-icon:hover { background:rgb(128 128 128 / .12); color:inherit; }
</style>
