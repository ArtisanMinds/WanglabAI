<script context="module" lang="ts">
	import type { LibrarySupplementProcessing } from '$lib/apis/library';
	// Mirrors the server's default: certificates, permits, approvals, consent forms and contracts are only archived.
	const ARCHIVE_NAMES = /certific|licen[cs]|permit|approv|ethic|consent|biosafety|bio-safety|(?<![a-z])irb(?![a-z])|iacuc|animal[\s_-]*(?:use[\s_-]*)?protocol|证书|证明|许可|批件|批复|批准|伦理|知情同意|备案|资质|合同|协议|授权/i;
	/** PDFs are translated by default; other files and administrative PDFs are kept as an archive. */
	export const defaultProcessing = (name: string): LibrarySupplementProcessing =>
		/\.pdf$/i.test(name) && !ARCHIVE_NAMES.test(name.replace(/\.[^.]+$/, '')) ? 'translate' : 'archive';
	export const processingLabels: Record<LibrarySupplementProcessing, string> = { translate: 'Translate', archive: 'Archive only' };
</script>

<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, onDestroy } from 'svelte';
	import { goto } from '$app/navigation';
	import { toast } from 'svelte-sonner';
	import dayjs from 'dayjs';
	import {
		File as FileIcon, FileArchive, FileAudio, FileCode, FileImage, FileSpreadsheet, FileText, FileVideo, Paperclip, Play
	} from 'lucide-svelte';
	import Modal from '$lib/components/common/Modal.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import PDFViewer from '$lib/components/common/PDFViewer.svelte';
	import WorkspaceFileMenu from '$lib/components/projects/WorkspaceFileMenu.svelte';
	import Download from '$lib/components/icons/ArrowDownTray.svelte';
	import Eye from '$lib/components/icons/Eye.svelte';
	import Language from '$lib/components/icons/Language.svelte';
	import Pencil from '$lib/components/icons/Pencil.svelte';
	import Trash from '$lib/components/icons/GarbageBin.svelte';
	import X from '$lib/components/icons/XMark.svelte';
	import LibraryVideoPlayer, { clock } from './LibraryVideoPlayer.svelte';
	import LibraryStatusDot from './LibraryStatusDot.svelte';
	import { composition, summarize } from './LibrarySupplementBadge.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import { user } from '$lib/stores';
	import { formatFileSize } from '$lib/utils';
	import {
		listSupplements, openSupplementAsPaper, removeSupplement, renameSupplement, setSupplementProcessing, supplementUrl, uploadSupplement,
		type LibraryGuideStart, type LibrarySupplement, type LibrarySupplementKind, type LibrarySupplementOwner
	} from '$lib/apis/library';
	const i18n = getContext<Writable<I18n>>('i18n');

	export let owner: LibrarySupplementOwner;
	/** Share dialog: checkboxes choose what is published; all are chosen once loaded. */
	export let selectable = false;
	export let selected: string[] | null = null;
	export let busy = false;
	export let onChange: (items: LibrarySupplement[]) => void = () => {};
	/** Shown once loaded, e.g. a search hit (a PDF at its page). */
	export let initial: { id: string; page?: number } | null = null;

	const LIMIT = 1024 ** 3;
	const icons: Record<LibrarySupplementKind, typeof FileIcon> = {
		video: FileVideo, audio: FileAudio, image: FileImage, pdf: FileText, document: FileText,
		data: FileSpreadsheet, archive: FileArchive, code: FileCode, other: FileIcon
	};
	// Two modules over one list: playable media with the player, and everything else.
	const modules = [
		{ id: 'videos', label: 'Supplementary videos', accept: 'video/*,audio/*', empty: 'No supplementary videos' },
		{ id: 'data', label: 'Supplementary data', accept: undefined, empty: 'No supplementary data' }
	] as const;
	type Module = (typeof modules)[number]['id'];
	const moduleOf = (kind: LibrarySupplementKind): Module => kind === 'video' || kind === 'audio' ? 'videos' : 'data';
	type Upload = { key: number; file: File; owner: LibrarySupplementOwner; module: Module; progress: number; state: 'waiting' | 'uploading' | 'failed'; error: string; controller: AbortController };
	let items: LibrarySupplement[] = [];
	let canEdit = false;
	// In a group every member adds materials; only managers remove them.
	let canRemove = false;
	let loading = true;
	let uploads: Upload[] = [];
	let uploadKey = 0;
	let running = false;
	let dragging: Module | '' = '';
	let viewing: LibrarySupplement | null = null;
	let viewingPage = 1;
	let showViewer = false;
	let removing: LibrarySupplement | null = null;
	let confirmRemove = false;
	let renaming = '';
	let renameValue = '';
	let opening = '';
	let generation = 0;
	const inputs: Partial<Record<Module, HTMLInputElement>> = {};
	$: shared = 'shareId' in owner;
	$: ownerKey = JSON.stringify(owner);
	$: void load(ownerKey);
	$: busy = uploads.some((upload) => upload.state !== 'failed');
	$: summary = items.length ? composition(summarize(items) ?? { kinds: {}, size: 0 }, $i18n.t) : '';
	const message = (reason: unknown) => $i18n.t(reason instanceof Error ? reason.message : String(reason));
	const readable = (item: LibrarySupplement) => item.kind === 'pdf' && item.processing === 'translate' && item.state !== 'none';
	// In a group the member who added a file, or a manager, chooses whether it is translated.
	const canClassify = (item: LibrarySupplement) => !selectable && item.kind === 'pdf' && (shared ? canRemove || item.added_by === $user?.id : canEdit);
	function warnGuide(result: LibraryGuideStart) {
		if (result.guide !== 'skipped') return;
		toast.info($i18n.t(result.guide_reason === 'no_model' ? 'Translation not started: choose an AI guide model in Library settings.' : 'Translation not started: your balance is below the estimate.'));
	}

	async function load(_key: string) {
		const request = ++generation;
		loading = true;
		try {
			const result = await listSupplements(localStorage.token, owner);
			if (request !== generation) return;
			items = result.items; canEdit = result.can_edit; canRemove = result.can_remove ?? result.can_edit;
			if (selectable && selected === null) selected = items.map((item) => item.id);
			const focused = initial && items.find((item) => item.id === initial?.id);
			if (focused?.preview) primary(focused, initial?.page);
		} catch (reason) { if (request === generation) toast.error(message(reason)); }
		finally { if (request === generation) loading = false; }
	}
	function changed(next: LibrarySupplement[]) { items = next; onChange(items); }

	function add(module: Module, files: FileList | File[] | null | undefined) {
		if (!canEdit || !files?.length) return;
		uploads = [...uploads, ...[...files].map((file): Upload => ({
			key: ++uploadKey, file, owner, module, progress: 0, state: file.size > LIMIT ? 'failed' : 'waiting',
			error: file.size > LIMIT ? $i18n.t('Supplementary materials are limited to 1 GB per file') : '', controller: new AbortController()
		}))];
		const input = inputs[module];
		if (input) input.value = '';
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
					const item = await uploadSupplement(localStorage.token, current.owner, current.file, (fraction) => { current.progress = fraction; uploads = uploads; }, current.controller.signal);
					uploads = uploads.filter((entry) => entry !== current);
					if (JSON.stringify(current.owner) !== ownerKey) continue;
					if (selectable) selected = [...(selected ?? []), item.id];
					changed([...items, item]);
					warnGuide(item);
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
	function drop(module: Module, event: DragEvent) {
		dragging = '';
		add(module, event.dataTransfer?.files);
	}

	function primary(item: LibrarySupplement, page = 1) {
		if (item.preview) { viewing = item; viewingPage = page; showViewer = true; }
		else download(item);
	}
	/** "MP4 · 12 MB · 1:23": type, size and, for media, length. */
	function facts(item: LibrarySupplement) {
		const type = item.name.includes('.') ? item.name.split('.').pop()?.toUpperCase() : '';
		return [type, formatFileSize(item.size), item.duration ? clock(item.duration) : ''].filter(Boolean).join(' · ');
	}
	function download(item: LibrarySupplement) {
		const link = document.createElement('a');
		link.href = supplementUrl(owner, item.id, true); link.download = item.name; link.click();
	}
	function actions(item: LibrarySupplement) {
		return [
			...(item.preview ? [{ id: 'view', label: item.preview === 'video' || item.preview === 'audio' ? 'Play' : 'Preview', icon: item.preview === 'video' || item.preview === 'audio' ? Play : Eye }] : []),
			{ id: 'download', label: 'Download', icon: Download },
			...(canEdit && !shared ? [{ id: 'rename', label: 'Rename', icon: Pencil }] : []),
			...(canRemove ? [{ id: 'remove', label: 'Remove', icon: Trash }] : [])
		];
	}
	function act(item: LibrarySupplement, action: string) {
		if (action === 'view') primary(item);
		else if (action === 'download') download(item);
		else if (action === 'rename') { renaming = item.id; renameValue = item.name; }
		else if (action === 'remove') { removing = item; confirmRemove = true; }
	}
	/** The translation in the reader, which leads back here; in a group, the group's processing. */
	async function openTranslation(item: LibrarySupplement) {
		if (opening) return;
		opening = item.id;
		try {
			const paperId = (await openSupplementAsPaper(localStorage.token, owner, item.id)).id;
			changed(items.map((entry) => entry.id === item.id ? { ...entry, paper_id: paperId } : entry));
			showViewer = false;
			const group = new URLSearchParams(location.search).get('group');
			const params = new URLSearchParams({ from: location.pathname + location.search, ...(group ? { group } : {}) });
			await goto(`/library/papers/${encodeURIComponent(paperId)}?${params}`);
		} catch (reason) { toast.error(message(reason)); }
		finally { opening = ''; }
	}
	async function classify(item: LibrarySupplement, processing: LibrarySupplement['processing']) {
		if (processing === item.processing) return;
		const previous = items;
		changed(items.map((entry) => entry.id === item.id ? { ...entry, processing } : entry));
		try {
			const saved = await setSupplementProcessing(localStorage.token, owner, item.id, processing);
			changed(items.map((entry) => entry.id === saved.id ? saved : entry));
			warnGuide(saved);
		} catch (reason) { changed(previous); toast.error(message(reason)); }
	}
	async function rename(item: LibrarySupplement) {
		const name = renameValue.trim();
		renaming = '';
		if (!name || name === item.name || !('paperId' in owner)) return;
		try {
			const saved = await renameSupplement(localStorage.token, owner.paperId, item.id, name);
			changed(items.map((entry) => entry.id === saved.id ? saved : entry));
		} catch (reason) { toast.error(message(reason)); }
	}
	async function remove() {
		const item = removing;
		if (!item) return;
		try {
			await removeSupplement(localStorage.token, owner, item.id);
			if (selectable) selected = (selected ?? []).filter((id) => id !== item.id);
			changed(items.filter((entry) => entry.id !== item.id));
		} catch (reason) { toast.error(message(reason)); }
		finally { removing = null; }
	}
	function toggle(id: string) {
		selected = (selected ?? []).includes(id) ? (selected ?? []).filter((value) => value !== id) : [...(selected ?? []), id];
	}
	const focus = (node: HTMLInputElement) => { node.focus(); node.select(); };
	onDestroy(() => { generation++; for (const upload of uploads) upload.controller.abort(); });
</script>

<ConfirmDialog bind:show={confirmRemove} title={$i18n.t('Remove supplementary material')}
	message={$i18n.t(shared ? 'Remove “{{name}}” from the group share? Members can no longer open it.' : 'Remove “{{name}}”?', { name: removing?.name ?? '' })}
	confirmLabel={$i18n.t('Remove')} onConfirm={remove} />
<Modal bind:show={showViewer} size={viewing?.preview === 'pdf' ? 'xl' : 'lg'}>
	{#if showViewer && viewing}
		{@const media = viewing.preview === 'video' || viewing.preview === 'audio'}
		<div class="flex flex-col gap-3 p-4 {media ? '' : 'h-[min(86dvh,820px)]'}">
			<div class="flex h-8 shrink-0 items-center gap-2">
				<div class="min-w-0 flex-1"><h2 class="truncate text-sm font-medium" title={viewing.name}>{viewing.name}</h2><p class="text-xs tabular-nums text-gray-500">{facts(viewing)}</p></div>
				{#if readable(viewing)}
					<button type="button" class="supplement-button" disabled={Boolean(opening)} on:click={() => viewing && openTranslation(viewing)}>{#if opening}<Spinner className="size-3" />{:else}<Language className="size-3.5" />{/if}{$i18n.t('Read translation')}</button>
				{/if}
				<Tooltip content={$i18n.t('Download')}><button type="button" class="supplement-icon" aria-label={$i18n.t('Download')} on:click={() => viewing && download(viewing)}><Download className="size-4" /></button></Tooltip>
				<button type="button" class="supplement-icon" aria-label={$i18n.t('Close')} on:click={() => showViewer = false}><X className="size-4" /></button>
			</div>
			{#if media}
				<LibraryVideoPlayer src={supplementUrl(owner, viewing.id)} kind={viewing.preview === 'audio' ? 'audio' : 'video'} positionKey={`${$user?.id ?? ''}:${viewing.id}`} />
			{:else if viewing.preview === 'image'}
				<div class="flex min-h-0 flex-1 items-center justify-center overflow-hidden rounded-xl bg-black"><img src={supplementUrl(owner, viewing.id)} alt={viewing.name} class="size-full object-contain" /></div>
			{:else}
				<div class="min-h-0 flex-1 overflow-hidden rounded-xl border border-gray-100 dark:border-gray-850"><PDFViewer url={supplementUrl(owner, viewing.id)} documentId={`supplement:${viewing.id}`} initialPage={viewingPage} className="h-full w-full" /></div>
			{/if}
		</div>
	{/if}
</Modal>

<div class="flex flex-col gap-5 text-sm">
	{#if items.length && !selectable}<p class="-mb-3 truncate text-xs tabular-nums text-gray-500" title={summary}>{summary}</p>{/if}
	{#each modules as module (module.id)}
		{@const moduleItems = items.filter((item) => moduleOf(item.kind) === module.id)}
		{@const moduleUploads = uploads.filter((upload) => upload.module === module.id)}
		<section class="flex flex-col gap-2" aria-label={$i18n.t(module.label)}>
			<h3 class="flex h-5 items-center gap-1.5 text-xs font-medium text-gray-500">{$i18n.t(module.label)}{#if moduleItems.length}<span class="tabular-nums text-gray-400">· {moduleItems.length}</span>{/if}</h3>
			{#if canEdit}
				<!-- svelte-ignore a11y-no-noninteractive-element-interactions -->
				<label class="flex h-11 shrink-0 cursor-pointer items-center justify-center gap-2 rounded-xl border border-dashed text-xs text-gray-500 transition-colors {dragging === module.id ? 'border-blue-400 bg-blue-50/60 dark:bg-blue-500/10' : 'border-gray-200 hover:bg-gray-50 dark:border-gray-800 dark:hover:bg-gray-850'}"
					on:dragover|preventDefault={() => dragging = module.id} on:dragleave={() => dragging = ''} on:drop|preventDefault={(event) => drop(module.id, event)}>
					{#if module.id === 'videos'}<Play class="size-3.5" />{:else}<Paperclip class="size-3.5" />{/if}<span class="font-medium text-gray-700 dark:text-gray-200">{$i18n.t(module.id === 'videos' ? 'Add videos' : 'Add files')}</span><span class="hidden sm:inline">{$i18n.t('or drop them here · up to 1 GB each')}</span>
					<input bind:this={inputs[module.id]} type="file" multiple accept={module.accept} class="hidden" on:change={(event) => add(module.id, event.currentTarget.files)} />
				</label>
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
						<div class="relative min-w-0 flex-1 {selectable ? '' : 'pl-3.5'}">
							{#if !selectable && item.kind === 'pdf' && item.processing === 'translate'}<LibraryStatusDot state={item.state} />{/if}
							{#if renaming === item.id}
								<input use:focus bind:value={renameValue} maxlength="255" aria-label={$i18n.t('Rename')} class="w-full rounded-lg bg-gray-50 px-2 py-0.5 outline-none dark:bg-gray-850"
									on:keydown={(event) => { if (event.key === 'Enter') rename(item); if (event.key === 'Escape') { event.stopPropagation(); renaming = ''; } }} on:blur={() => rename(item)} />
							{:else if selectable}<p class="truncate" title={item.name}>{item.name}</p>
							{:else}<button type="button" class="block max-w-full truncate text-left hover:text-blue-600 dark:hover:text-blue-400" title={item.note || item.name} on:click={() => primary(item)}>{item.name}</button>{/if}
							{#if !selectable}
								<p class="flex min-w-0 gap-1.5 truncate text-xs text-gray-500">
									<span class="shrink-0 tabular-nums">{facts(item)}</span>
									{#if shared && item.added_by_name}<span class="truncate">· {item.added_by_name}</span>{/if}
									<time class="shrink-0 tabular-nums" datetime={dayjs(item.added_at * 1000).toISOString()}>· {dayjs(item.added_at * 1000).format('YYYY-MM-DD')}</time>
								</p>
								{#if item.summary}<p class="truncate text-xs text-gray-400" title={item.summary}>{item.summary}</p>{/if}
							{/if}
						</div>
						{#if selectable}<span class="shrink-0 text-xs tabular-nums text-gray-400">{formatFileSize(item.size)}</span>
						{:else}
							{#if canClassify(item)}
								<SegmentedControl>{#each Object.entries(processingLabels) as [value, label] (value)}<button type="button" aria-pressed={item.processing === value} on:click={() => classify(item, value as LibrarySupplement['processing'])}>{$i18n.t(label)}</button>{/each}</SegmentedControl>
							{:else if item.kind === 'pdf'}<span class="shrink-0 text-xs text-gray-400">{$i18n.t(processingLabels[item.processing])}</span>{/if}
							{#if readable(item)}
								<Tooltip content={$i18n.t('Read translation')}><button type="button" class="supplement-icon" aria-label={$i18n.t('Read translation')} disabled={Boolean(opening)} on:click={() => openTranslation(item)}>{#if opening === item.id}<Spinner className="size-3.5" />{:else}<Language className="size-3.5" />{/if}</button></Tooltip>
							{:else if item.kind === 'pdf' && item.processing === 'translate'}<span class="size-7 shrink-0"></span>
							{/if}
							<Tooltip content={$i18n.t(item.preview === 'video' || item.preview === 'audio' ? 'Play' : item.preview ? 'Preview' : 'Download')}>
								<button type="button" class="supplement-icon" aria-label={$i18n.t(item.preview === 'video' || item.preview === 'audio' ? 'Play' : item.preview ? 'Preview' : 'Download')} on:click={() => primary(item)}>
									{#if item.preview === 'video' || item.preview === 'audio'}<Play class="size-3.5" />{:else if item.preview}<Eye className="size-3.5" />{:else}<Download className="size-3.5" />{/if}
								</button>
							</Tooltip>
							<WorkspaceFileMenu name={item.name} baseActions={false} disabled={Boolean(opening)} extraActions={actions(item)} on:action={(event) => act(item, event.detail)} />
						{/if}
					</li>
				{:else}
					{#if loading}<li class="flex h-10 items-center justify-center"><Spinner className="size-4" /></li>
					{:else if !moduleUploads.length && !canEdit}<li class="flex h-10 items-center text-xs text-gray-400">{$i18n.t(module.empty)}</li>{/if}
				{/each}
			</ul>
		</section>
	{/each}
</div>

<style>
	.supplement-kind { display:flex; width:32px; height:32px; flex-shrink:0; align-items:center; justify-content:center; border-radius:8px; background:rgb(128 128 128 / .08); color:rgb(107 114 128); }
	.supplement-icon { display:flex; width:28px; height:28px; flex-shrink:0; align-items:center; justify-content:center; border-radius:8px; color:rgb(107 114 128); }
	.supplement-icon:hover { background:rgb(128 128 128 / .12); color:inherit; }
	.supplement-button { display:flex; align-items:center; gap:6px; flex-shrink:0; border-radius:8px; padding:5px 10px; font-size:12px; background:rgb(128 128 128 / .1); }
	.supplement-button:hover { background:rgb(128 128 128 / .18); }
	.supplement-button:disabled { opacity:.5; }
</style>
