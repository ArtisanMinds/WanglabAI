<script lang="ts">
	import type { WorkBook } from 'xlsx';

	import { getContext, onDestroy, tick } from 'svelte';

	import { copyToClipboard, formatFileSize, getLineCount } from '$lib/utils';
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import { config, settings } from '$lib/stores';
	import { getFileById } from '$lib/apis/files';
	import { importLibraryFile, isLibraryDuplicate, type LibraryDuplicatePolicy, type LibraryPaper } from '$lib/apis/library';
	import { toast } from 'svelte-sonner';

	import LazyCodeEditor from './LazyCodeEditor.svelte';
	import Markdown from '$lib/components/chat/Messages/Markdown.svelte';
	import { copyMarkdownSelection } from '$lib/utils/markdown-copy';

	const i18n = getContext<any>('i18n');

	const CONTENT_PREVIEW_LIMIT = 10000;
	let expandedContent = false;

	import Modal from './Modal.svelte';
	import XMark from '../icons/XMark.svelte';
	import Tooltip from './Tooltip.svelte';
	import FileTypeIcon from './FileTypeIcon.svelte';
	import dayjs from 'dayjs';
	import Spinner from './Spinner.svelte';
	import PDFViewer from './PDFViewer.svelte';
	import Reset from '../icons/Reset.svelte';
	import BookOpen from '../icons/BookOpen.svelte';

	import panzoom, { type PanZoom } from 'panzoom';

	export let item;
	export let show = false;
	export let edit = false;
	export let saveContent: ((content: string, signal: AbortSignal) => Promise<void>) | undefined = undefined;
	export let renderDocx: typeof import('$lib/utils/docxPreview').convertDocxPreview | undefined = undefined;
	export let renderPptx: typeof import('$lib/utils/pptxToHtml').pptxToImages | undefined = undefined;
	export let importToLibrary: ((policy: LibraryDuplicatePolicy) => Promise<LibraryPaper>) | undefined = undefined;
	let importingPaper = false;
	let importedPaperId = '';
	let duplicatePaper = false;
	$: canImportPaper = $config?.features?.enable_library && isPDF && !originalMissing &&
		!loading && !contentError && (importToLibrary || (item?.type === 'file' && item?.id));
	const importPaper = async (policy: LibraryDuplicatePolicy) => {
		if (!canImportPaper || importingPaper) return;
		const key = previewKey;
		const signal = previewRequest?.signal;
		importingPaper = true;
		try {
			const paper = await (importToLibrary ? importToLibrary(policy) : importLibraryFile(localStorage.token, item.id, policy));
			if (signal?.aborted || previewKey !== key) return;
			duplicatePaper = false;
			importedPaperId = paper.id;
			toast.success($i18n.t('Added to Library'));
		} catch (reason) {
			if (signal?.aborted || previewKey !== key) return;
			if (isLibraryDuplicate(reason)) duplicatePaper = true;
			else toast.error(reason instanceof Error ? reason.message : $i18n.t('Failed to add to Library'));
		} finally {
			if (!signal?.aborted && previewKey === key) importingPaper = false;
		}
	};

	$: void edit;

	let loading = false;
	let contentError = '';
	let originalMissing = false;
	let previewRequest: AbortController | null = null;
	let editing = false;
	let saving = false;
	let draft = '';
	let savedSource = '';
	let sourceLoaded = false;
	let decodedText = false;
	let saveError = '';
	let saveRequest: AbortController | null = null;
	$: canEdit = item?.type === 'workspace_file' && saveContent !== undefined && sourceLoaded &&
		isSourceDocument && !originalMissing && !loading && !contentError;
	const beginEdit = () => {
		if (!canEdit) return;
		selectedTab = '';
		savedSource = item.file.data.content;
		draft = savedSource;
		saveError = '';
		editing = true;
	};
	const cancelEdit = () => {
		if (saving) return;
		editing = false;
		draft = savedSource;
		saveError = '';
	};
	const saveSource = async () => {
		if (!canEdit || !editing || saving) return;
		const save = saveContent!;
		const key = previewKey;
		const controller = new AbortController();
		saveRequest = controller;
		saving = true;
		saveError = '';
		// CodeMirror uses LF internally. Keep the original newline convention
		// and preserve every byte when the draft has not changed.
		const normalized = draft.replace(/\r\n/g, '\n');
		const content = normalized === savedSource.replace(/\r\n/g, '\n')
			? savedSource : savedSource.includes('\r\n') && !/(^|[^\r])\n/.test(savedSource)
				? normalized.replace(/\n/g, '\r\n') : draft;
		try {
			await save(content, controller.signal);
			if (controller.signal.aborted || previewKey !== key) return;
			item = { ...item, file: { ...item.file, data: { ...item.file.data, content } }, size: new TextEncoder().encode(content).length };
			savedSource = content;
			draft = content;
			editing = false;
		} catch (reason) {
			if (!controller.signal.aborted && previewKey === key)
				saveError = reason instanceof Error ? reason.message : String(reason);
		} finally {
			if (saveRequest === controller) { saving = false; saveRequest = null; }
		}
	};
	$: contentUrl =
		item?.type === 'workspace_file' ? item.url : `${WEBUI_API_BASE_URL}/files/${item?.id}/content`;
	$: isHTML = /\.html?$/i.test(item?.name ?? '');

	const readContent = async (url: string, signal: AbortSignal) => {
		const origin = new URL(url, location.href).origin;
		const apiOrigin = new URL(WEBUI_API_BASE_URL, location.href).origin;
		const token = origin === location.origin || origin === apiOrigin ? localStorage.token : null;
		const response = await fetch(url, {
			signal,
			headers: token ? { Authorization: `Bearer ${token}` } : undefined
		});
		if (!response.ok) throw new Error($i18n.t('Failed to load file'));
		return response.arrayBuffer();
	};

	let isPDF = false;
	let isAudio = false;
	let isImage = false;
	let isExcel = false;
	let isDocx = false;
	let isPptx = false;

	let selectedTab = '';
	let copied = false;
	let copyReset: ReturnType<typeof setTimeout> | undefined;
	const copySource = async () => {
		copied = await copyToClipboard(editing ? draft : item?.file?.data?.content ?? '');
		clearTimeout(copyReset);
		copyReset = setTimeout(() => (copied = false), 1500);
	};
	const handleMarkdownCopy = (event: ClipboardEvent) => {
		if (event.currentTarget instanceof Element) copyMarkdownSelection(event, event.currentTarget);
	};
	let excelWorkbook: WorkBook | null = null;
	let excelSheetNames: string[] = [];
	let selectedSheet = '';
	let excelHtml = '';
	let excelError = '';
	let rowCount = 0;

	let docxHtml = '';
	let docxError = '';
	let docxImageUrls: string[] = [];
	const releaseDocxImages = () => {
		for (const url of docxImageUrls) URL.revokeObjectURL(url);
		docxImageUrls = [];
	};

	let pptxSlides: string[] = [];
	let pptxCurrentSlide = 0;
	let pptxError = '';

	let pzInstance: PanZoom | null = null;

	const initImagePanzoom = (node: HTMLElement) => {
		const instance = panzoom(node, {
			bounds: true,
			boundsPadding: 0.1,
			zoomSpeed: 0.065
		});
		pzInstance = instance;
		return {
			destroy() {
				instance.dispose();
				if (pzInstance === instance) pzInstance = null;
			}
		};
	};

	const resetImageView = () => {
		if (pzInstance) {
			pzInstance.zoomAbs(0, 0, 1);
			pzInstance.moveTo(0, 0);
		}
	};

	$: isPDF =
		item?.meta?.content_type === 'application/pdf' ||
		(item?.name && item?.name.toLowerCase().endsWith('.pdf'));

	$: isMarkdown =
		item?.meta?.content_type === 'text/markdown' ||
		(item?.name && item?.name.toLowerCase().endsWith('.md'));

	$: isCode =
		item?.name &&
		(item.name.toLowerCase().endsWith('.py') ||
			item.name.toLowerCase().endsWith('.js') ||
			item.name.toLowerCase().endsWith('.ts') ||
			item.name.toLowerCase().endsWith('.java') ||
			item.name.toLowerCase().endsWith('.html') ||
			item.name.toLowerCase().endsWith('.css') ||
			item.name.toLowerCase().endsWith('.json') ||
			item.name.toLowerCase().endsWith('.cpp') ||
			item.name.toLowerCase().endsWith('.c') ||
			item.name.toLowerCase().endsWith('.h') ||
			item.name.toLowerCase().endsWith('.sh') ||
			item.name.toLowerCase().endsWith('.bash') ||
			item.name.toLowerCase().endsWith('.yaml') ||
			item.name.toLowerCase().endsWith('.yml') ||
			item.name.toLowerCase().endsWith('.xml') ||
			item.name.toLowerCase().endsWith('.sql') ||
			item.name.toLowerCase().endsWith('.go') ||
			item.name.toLowerCase().endsWith('.rs') ||
			item.name.toLowerCase().endsWith('.php') ||
			item.name.toLowerCase().endsWith('.rb'));
	$: isPlainText = !isCode && !isHTML && !isMarkdown &&
		(item?.meta?.content_type === 'text/plain' || /\.(txt|log)$/i.test(item?.name ?? '') || decodedText);
	$: isSourceDocument = isHTML || isMarkdown || isCode || isPlainText;
	$: sourceLanguage = isMarkdown ? 'markdown' : isPlainText ? 'text' : item?.name?.split('.').pop() ?? 'text';

	$: isAudio =
		(item?.meta?.content_type ?? '').startsWith('audio/') ||
		(item?.name && item?.name.toLowerCase().endsWith('.mp3')) ||
		(item?.name && item?.name.toLowerCase().endsWith('.wav')) ||
		(item?.name && item?.name.toLowerCase().endsWith('.ogg')) ||
		(item?.name && item?.name.toLowerCase().endsWith('.m4a')) ||
		(item?.name && item?.name.toLowerCase().endsWith('.webm'));

	$: isImage =
		(item?.meta?.content_type ?? '').startsWith('image/') ||
		(item?.name &&
			(item.name.toLowerCase().endsWith('.png') ||
				item.name.toLowerCase().endsWith('.jpg') ||
				item.name.toLowerCase().endsWith('.jpeg') ||
				item.name.toLowerCase().endsWith('.gif') ||
				item.name.toLowerCase().endsWith('.webp') ||
				item.name.toLowerCase().endsWith('.svg') ||
				item.name.toLowerCase().endsWith('.bmp') ||
				item.name.toLowerCase().endsWith('.ico')));

	$: isExcel =
		item?.meta?.content_type === 'application/vnd.ms-excel' ||
		item?.meta?.content_type ===
			'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' ||
		item?.meta?.content_type === 'text/csv' ||
		item?.meta?.content_type === 'application/csv' ||
		(item?.name &&
			(item.name.toLowerCase().endsWith('.xls') ||
				item.name.toLowerCase().endsWith('.xlsx') ||
				item.name.toLowerCase().endsWith('.csv')));

	$: isDocx =
		item?.meta?.content_type ===
			'application/vnd.openxmlformats-officedocument.wordprocessingml.document' ||
		(item?.name && item.name.toLowerCase().endsWith('.docx'));

	$: isPptx =
		item?.meta?.content_type ===
			'application/vnd.openxmlformats-officedocument.presentationml.presentation' ||
		(item?.name && item.name.toLowerCase().endsWith('.pptx'));

	const loadExcelContent = async (url: string, signal: AbortSignal) => {
		try {
			const [arrayBuffer, { read }] = await Promise.all([readContent(url, signal), import('xlsx')]);
			signal.throwIfAborted();
			excelWorkbook = read(arrayBuffer, { type: 'array' });
			excelSheetNames = excelWorkbook.SheetNames;

			if (excelSheetNames.length > 0) {
				selectedSheet = excelSheetNames[0];
				await renderExcelSheet(excelWorkbook, selectedSheet, signal);
			}
		} catch (error) {
			if (signal.aborted) return;
			console.error('Error loading Excel/CSV file:', error);
			excelError = $i18n.t('Failed to load Excel/CSV file. Please try downloading it instead.');
		}
	};

	const renderExcelSheet = async (workbook: WorkBook, sheet: string, signal: AbortSignal) => {
		try {
			const { excelToTable } = await import('$lib/utils/excelToTable');
			signal.throwIfAborted();
			const result = await excelToTable(workbook.Sheets[sheet]);
			if (signal.aborted || selectedSheet !== sheet) return;
			excelHtml = result.html;
			rowCount = result.rowCount;
			excelError = '';
		} catch (error) {
			if (signal.aborted || selectedSheet !== sheet) return;
			console.error('Error rendering Excel/CSV sheet:', error);
			excelError = $i18n.t('Failed to load Excel/CSV file. Please try downloading it instead.');
		}
	};

	const loadDocxContent = async (url: string, signal: AbortSignal) => {
		try {
			const [arrayBuffer, convert] = await Promise.all([
				readContent(url, signal),
				renderDocx ?? import('$lib/utils/docxPreview').then((module) => module.convertDocxPreview)
			]);
			signal.throwIfAborted();
			const result = await convert(arrayBuffer);
			signal.throwIfAborted();
			const document = new DOMParser().parseFromString(result.html, 'text/html');
			for (const image of document.querySelectorAll('img')) {
				const match = /^#wangh-docx-image-(\d+)$/.exec(image.getAttribute('src') ?? '');
				if (!match) continue;
				const asset = result.images[Number(match[1])];
				if (!asset) { image.remove(); continue; }
				const imageUrl = URL.createObjectURL(new Blob([asset.buffer], { type: asset.mediaType }));
				docxImageUrls.push(imageUrl);
				image.src = imageUrl;
			}
			docxHtml = document.body.innerHTML;
		} catch (error) {
			if (signal.aborted) return;
			console.error('Error loading DOCX file:', error);
			docxError = $i18n.t('Failed to load DOCX file. Please try downloading it instead.');
		}
	};

	const loadPptxContent = async (url: string, signal: AbortSignal) => {
		try {
			const [arrayBuffer, convert] = await Promise.all([
				readContent(url, signal),
				renderPptx ?? import('$lib/utils/pptxToHtml').then((module) => module.pptxToImages)
			]);
			signal.throwIfAborted();
			const result = await convert(arrayBuffer);
			signal.throwIfAborted();
			pptxSlides = result.images;
			pptxCurrentSlide = 0;
		} catch (error) {
			if (signal.aborted) return;
			console.error('Error loading PPTX file:', error);
			pptxError = $i18n.t('Failed to load PPTX file. Please try downloading it instead.');
		}
	};

	const loadContent = async (source, url: string, signal: AbortSignal) => {
		if (source.type === 'file' || source.type === 'workspace_file') {
			loading = true;
			try {
				const file =
					source.type === 'file'
						? await getFileById(localStorage.token, source.id, signal)
						: { data: {} };
				signal.throwIfAborted();
				let previewItem =
					source.type === 'file'
						? { ...source, file, name: file.filename, meta: file.meta, size: file.meta?.size, created_at: file.created_at }
						: { ...source, file };
				item = previewItem;
				await tick();
				signal.throwIfAborted();
				selectedTab =
					isPDF ||
					isAudio ||
					isImage ||
					isExcel ||
					isHTML ||
					isMarkdown ||
					isDocx ||
					isPptx
						? 'preview'
						: '';
				originalMissing = file.meta?.content_available === false;
				if (originalMissing) {
					selectedTab = '';
					return;
				}
				if (
					!isPDF &&
					!isImage &&
					!isAudio &&
					!isExcel &&
					!isDocx &&
					!isPptx &&
					(isSourceDocument || !file.data?.content)
				) {
					const bytes = await readContent(url, signal);
					signal.throwIfAborted();
					const content = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes);
					if (content.includes('\0')) throw new Error($i18n.t('Failed to load file'));
					previewItem = { ...previewItem, file: { ...file, data: { ...file.data, content } } };
					item = previewItem;
					sourceLoaded = true;
					decodedText = source.type === 'workspace_file';
				}
				if (isExcel) await loadExcelContent(url, signal);
				else if (isDocx) await loadDocxContent(url, signal);
				else if (isPptx) await loadPptxContent(url, signal);
			} catch (reason) {
				if (signal.aborted) return;
				contentError = reason instanceof Error ? reason.message : String(reason);
			} finally {
				if (!signal.aborted) loading = false;
			}
		}
	};

	const openPreview = (key: string | null) => {
		importingPaper = false;
		importedPaperId = '';
		duplicatePaper = false;
		saveRequest?.abort();
		saveRequest = null;
		editing = false;
		saving = false;
		draft = '';
		saveError = '';
		sourceLoaded = false;
		decodedText = false;
		previewRequest?.abort();
		previewRequest = null;
		releaseDocxImages();
		loading = false;
		selectedTab = '';
		copied = false;
		clearTimeout(copyReset);
		expandedContent = false;
		contentError = '';
		originalMissing = false;
		excelWorkbook = null;
		excelSheetNames = [];
		selectedSheet = '';
		excelHtml = '';
		excelError = '';
		rowCount = 0;
		docxHtml = '';
		docxError = '';
		pptxSlides = [];
		pptxCurrentSlide = 0;
		pptxError = '';
		if (key === null) return;
		previewRequest = new AbortController();
		void loadContent({ ...item }, contentUrl, previewRequest.signal);
	};

	$: previewKey =
		show && item
			? item.type === 'workspace_file'
				? `workspace:${item.url}`
				: `${item.type}:${item.id}`
			: null;
	$: openPreview(previewKey);

	onDestroy(() => {
		saveRequest?.abort();
		clearTimeout(copyReset);
		previewRequest?.abort();
		releaseDocxImages();
	});
</script>

<Modal bind:show size="lg">
	<div
		class="font-primary px-4.5 py-3.5 w-full min-w-0 flex flex-col justify-center dark:text-gray-400"
	>
		<div class=" pb-2">
			<div class="flex items-start justify-between gap-3">
				<div class="min-w-0 flex-1">
					<div class=" font-medium text-lg dark:text-gray-100">
						<button
							type="button"
							class="w-full min-w-0 hover:underline line-clamp-1 text-left"
							on:click={() => {
								if (!originalMissing && !isPDF && item.url) {
									window.open(
										item.type === 'file'
											? item?.url?.startsWith('http')
												? item.url
												: `${WEBUI_API_BASE_URL}/files/${item.url}/content`
											: item.url,
										'_blank'
									);
								}
							}}
						>
							<span class="flex items-center gap-2 min-w-0">
								{#if item?.type === 'file' || item?.type === 'workspace_file'}
									<FileTypeIcon name={item?.name ?? ''} />
								{/if}
								<span class="min-w-0 flex-1 truncate" title={item?.name ?? 'File'}>{item?.name ?? 'File'}</span>
							</span>
						</button>
					</div>
				</div>

				<div class="shrink-0 flex items-center gap-2">
					{#if canImportPaper}
						<Tooltip content={$i18n.t(importedPaperId ? 'Open in Library' : 'Add to Library')}>
							{#if importedPaperId}
								<a class="flex size-7 items-center justify-center rounded-lg hover:bg-gray-100 dark:hover:bg-gray-800"
									href={`/library/papers/${encodeURIComponent(importedPaperId)}`} aria-label={$i18n.t('Open in Library')}><BookOpen /></a>
							{:else}
								<button type="button" class="flex size-7 items-center justify-center rounded-lg hover:bg-gray-100 dark:hover:bg-gray-800 disabled:opacity-50"
									disabled={importingPaper || duplicatePaper} aria-label={$i18n.t('Add to Library')} on:click={() => importPaper('confirm')}>
									{#if importingPaper}<Spinner className="size-4" />{:else}<BookOpen />{/if}
								</button>
							{/if}
						</Tooltip>
					{/if}
					<button
						type="button"
						aria-label={$i18n.t('Close file preview')}
						on:click={() => {
							show = false;
						}}
					>
						<XMark />
					</button>
				</div>
			</div>

			{#if duplicatePaper}
				<div class="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
					<span role="status">{$i18n.t('Already in your library')}</span>
					<div class="flex gap-2">
						<button type="button" class="rounded-lg px-2 py-1 hover:bg-gray-100 dark:hover:bg-gray-850" disabled={importingPaper} on:click={() => duplicatePaper = false}>{$i18n.t('Cancel')}</button>
						<button type="button" class="rounded-lg bg-gray-900 px-2 py-1 text-white disabled:opacity-50 dark:bg-white dark:text-gray-900" disabled={importingPaper} on:click={() => importPaper('add')}>{$i18n.t('Continue anyway')}</button>
					</div>
				</div>
			{/if}

			<div>
				<div class="flex flex-col items-center md:flex-row gap-1 justify-between w-full">
					<div class="file-metadata flex flex-wrap text-xs gap-1 text-gray-500">
						{#if item?.type === 'collection'}
							{#if item?.type}
								<div class="capitalize shrink-0">{item.type}</div>
							{/if}

							{#if item?.description}
								<div class="line-clamp-1">{item.description}</div>
							{/if}

						{/if}

						{#if item?.created_at}
							<time class="shrink-0" datetime={dayjs(item.created_at * 1000).toISOString()}>
								{dayjs(item.created_at * 1000).format('LLL')}
							</time>
						{/if}

						{#if item.size}
							<div class="capitalize shrink-0">{formatFileSize(item.size)}</div>
						{/if}

						{#if item?.file?.data?.content && !isPDF && !isSourceDocument}
							<div class="capitalize shrink-0">
								{#if isExcel && rowCount > 0 && selectedTab === 'preview'}
									{$i18n.t('{{COUNT}} Rows', {
										COUNT: rowCount
									})}
								{:else}
									{$i18n.t('{{COUNT}} extracted lines', {
										COUNT: getLineCount(item?.file?.data?.content ?? '')
									})}
								{/if}
							</div>

							<div class="flex items-center gap-1 shrink-0">
								{$i18n.t('Formatting may be inconsistent from source.')}
							</div>
						{/if}
					</div>
				</div>
			</div>
		</div>

		<div class="max-h-[75vh] overflow-auto">
			{#if originalMissing}
				<p class="mb-3 text-sm text-gray-500 dark:text-gray-400" role="status">
					{$i18n.t(
						item?.file?.data?.content
							? 'Original file is unavailable. Showing extracted text.'
							: 'Original file is unavailable.'
					)}
				</p>
			{/if}
			{#if contentError}<p class="py-4 text-sm text-red-500" role="alert">{contentError}</p>
			{:else if !loading}
				{#if item?.type === 'collection'}
					<div>
						{#each item?.files as file}
							<div class="flex items-center gap-2 mb-2">
								<div class="flex-shrink-0 text-xs">
									{file?.meta?.name}
								</div>
							</div>
						{/each}
					</div>
				{/if}

				{#if !originalMissing && (isSourceDocument || isAudio || isExcel || isDocx || isPptx)}
					<div
						class="flex items-center gap-1 mb-3 scrollbar-none overflow-x-auto w-full text-center text-sm font-medium text-gray-700 dark:text-gray-200"
					>
						{#if (isCode && !isHTML) || isPlainText}
							<span class="py-1.5 px-2 text-gray-500 dark:text-gray-400">{$i18n.t(isCode ? 'Source code' : 'Content')}</span>
						{:else}
						<button
							class="min-w-fit rounded-lg py-1.5 px-3 {selectedTab === ''
								? 'bg-gray-100 text-gray-900 dark:bg-gray-800 dark:text-white'
								: 'text-gray-600 dark:text-gray-400 hover:bg-gray-50 dark:hover:bg-gray-850'} transition"
							type="button"
							aria-pressed={selectedTab === ''}
							disabled={editing || saving}
							on:click={() => {
								selectedTab = '';
							}}>{$i18n.t(isSourceDocument ? 'Source code' : 'Content')}</button
						>

						<button
							class="min-w-fit rounded-lg py-1.5 px-3 {selectedTab === 'preview'
								? 'bg-gray-100 text-gray-900 dark:bg-gray-800 dark:text-white'
								: 'text-gray-600 dark:text-gray-400 hover:bg-gray-50 dark:hover:bg-gray-850'} transition"
							type="button"
							aria-pressed={selectedTab === 'preview'}
							disabled={editing || saving}
							on:click={() => {
								selectedTab = 'preview';
							}}>{$i18n.t('Preview')}</button
						>
						{/if}
						{#if isSourceDocument}
							{#if canEdit}
								{#if editing}
									<button type="button" class="rounded-lg px-3 py-1.5 hover:bg-gray-100 dark:hover:bg-gray-800 disabled:opacity-50" disabled={saving} on:click={saveSource}>{#if saving}<Spinner className="size-4" />{/if}{$i18n.t('Save')}</button>
									<button type="button" class="rounded-lg px-3 py-1.5 hover:bg-gray-100 dark:hover:bg-gray-800 disabled:opacity-50" disabled={saving} on:click={cancelEdit}>{$i18n.t('Cancel')}</button>
								{:else}
									<button type="button" class="rounded-lg px-3 py-1.5 hover:bg-gray-100 dark:hover:bg-gray-800" on:click={beginEdit}>{$i18n.t('Edit')}</button>
								{/if}
							{/if}
							<button type="button" class="ml-auto shrink-0 rounded-lg px-3 py-1.5 hover:bg-gray-100 dark:hover:bg-gray-800" on:click={copySource}>
								{$i18n.t(copied ? 'Copied' : 'Copy')}
							</button>
						{/if}
					</div>
				{/if}
				{#if saveError}<p class="mb-3 text-sm text-red-500" role="alert">{saveError}</p>{/if}

				{#if isImage && !originalMissing}
					<div class="relative w-full h-[65vh] overflow-hidden">
						<div class="absolute top-2 right-2 z-10">
							<Tooltip content={$i18n.t('Reset view')}>
								<button
									class="p-1.5 rounded-lg bg-white/80 dark:bg-gray-850/80 backdrop-blur-sm shadow-sm hover:bg-gray-100 dark:hover:bg-gray-800 transition text-gray-500 dark:text-gray-400"
									on:click={resetImageView}
								>
									<Reset className="size-4" />
								</button>
							</Tooltip>
						</div>
						<div use:initImagePanzoom class="flex h-full w-full items-center justify-center">
							<img
								src={contentUrl}
								alt={item?.name ?? 'Image'}
								class="max-h-full max-w-full w-auto h-auto object-contain rounded-lg"
								loading="lazy"
								draggable="false"
							/>
						</div>
					</div>
				{:else if selectedTab === ''}
					{#if item?.file?.data}
						{@const rawContent = (item?.file?.data?.content ?? '').trim() || $i18n.t('No content')}
						{#if isSourceDocument}
							<div class="file-source-view h-[60vh] max-h-[calc(100dvh-10rem)] min-h-0 overflow-hidden">
								{#key `${previewKey}:${editing}`}
									<LazyCodeEditor id="file-preview-source" value={editing ? draft : item.file.data.content ?? ''} lang={sourceLanguage} readOnly={!editing || saving} wrapCode={isPlainText} onChange={(value) => { if (editing && !saving) draft = value; }} onSave={saveSource} />
								{/key}
							</div>
						{:else}
							{@const isTruncated =
								($settings?.renderMarkdownInPreviews ?? true) &&
								rawContent.length > CONTENT_PREVIEW_LIMIT &&
								!expandedContent}
							{#if $settings?.renderMarkdownInPreviews ?? true}
								<div
									class="max-h-96 overflow-scroll scrollbar-hidden text-sm prose dark:prose-invert max-w-full"
									on:copy={handleMarkdownCopy}
								>
									<Markdown
										content={isTruncated ? rawContent.slice(0, CONTENT_PREVIEW_LIMIT) : rawContent}
										id="file-preview"
										editCodeBlock={false}
									/>
								</div>
								{#if isTruncated}
									<button
										class="mt-1 text-xs text-gray-500 hover:text-gray-700 dark:hover:text-gray-300 transition"
										on:click={() => {
											expandedContent = true;
										}}
									>
										{$i18n.t('Show all ({{COUNT}} characters)', {
											COUNT: rawContent.length.toLocaleString()
										})}
									</button>
								{/if}
							{:else}
								<div class="max-h-96 overflow-scroll scrollbar-hidden text-xs whitespace-pre-wrap">
									{rawContent}
								</div>
							{/if}
						{/if}
					{:else if item?.content}
						{@const rawContent = (item?.content ?? '').trim() || 'No content'}
						{@const isTruncated =
							($settings?.renderMarkdownInPreviews ?? true) &&
							rawContent.length > CONTENT_PREVIEW_LIMIT &&
							!expandedContent}
						{#if $settings?.renderMarkdownInPreviews ?? true}
							<div
								class="max-h-96 overflow-scroll scrollbar-hidden text-sm prose dark:prose-invert max-w-full"
								on:copy={handleMarkdownCopy}
							>
								<Markdown
									content={isTruncated ? rawContent.slice(0, CONTENT_PREVIEW_LIMIT) : rawContent}
									id="file-preview-content"
									editCodeBlock={false}
								/>
							</div>
							{#if isTruncated}
								<button
									class="mt-1 text-xs text-gray-500 hover:text-gray-700 dark:hover:text-gray-300 transition"
									on:click={() => {
										expandedContent = true;
									}}
								>
									{$i18n.t('Show all ({{COUNT}} characters)', {
										COUNT: rawContent.length.toLocaleString()
									})}
								</button>
							{/if}
						{:else}
							<div class="max-h-96 overflow-scroll scrollbar-hidden text-xs whitespace-pre-wrap">
								{rawContent}
							</div>
						{/if}
					{/if}
				{:else if selectedTab === 'preview'}
					{#if isAudio}
						<audio src={contentUrl} class="w-full border-0 rounded-lg mb-2" controls playsinline
						></audio>
					{:else if isPDF}
						<PDFViewer url={contentUrl} className="w-full h-[60vh] max-h-[calc(100dvh-10rem)] border-0 rounded-lg" />
					{:else if isExcel}
						{#if excelError}
							<div class="text-red-500 text-sm p-4">
								{excelError}
							</div>
						{:else}
							{#if excelSheetNames.length > 1}
								<div
									class="flex mb-2.5 scrollbar-none overflow-x-auto w-full border-b border-gray-50 dark:border-gray-850/30 text-center text-sm font-medium bg-transparent dark:text-gray-200"
								>
									{#each excelSheetNames as sheetName}
										<button
											class="min-w-fit py-1.5 px-4 border-b {selectedSheet === sheetName
												? ' '
												: ' border-transparent text-gray-300 dark:text-gray-600 hover:text-gray-700 dark:hover:text-white'} transition"
											type="button"
											on:click={() => {
												selectedSheet = sheetName;
												void renderExcelSheet(excelWorkbook, sheetName, previewRequest.signal);
											}}>{sheetName}</button
										>
									{/each}
								</div>
							{/if}

							{#if excelHtml}
								<div class="office-preview overflow-auto max-h-[60vh]">
									{@html excelHtml}
								</div>
							{:else}
								<div class="text-gray-500 text-sm p-4">No content available</div>
							{/if}
						{/if}
					{:else if isHTML}
						<iframe
							title={item.name}
							class="h-[65vh] w-full border-0 bg-white"
							sandbox="allow-scripts allow-downloads"
							referrerpolicy="no-referrer"
							allow="fullscreen"
							allowfullscreen
							srcdoc={item.file?.data?.content ?? ''}
						></iframe>
					{:else if isMarkdown}
						{@const markdownContent = item.file.data.content ?? ''}
						{@const markdownTruncated = markdownContent.length > CONTENT_PREVIEW_LIMIT && !expandedContent}
						<div
							class="max-h-[60vh] overflow-auto text-sm prose dark:prose-invert max-w-full"
							on:copy={handleMarkdownCopy}
						>
							<Markdown content={markdownTruncated ? markdownContent.slice(0, CONTENT_PREVIEW_LIMIT) : markdownContent} id="markdown-viewer" editCodeBlock={false} />
						</div>
						{#if markdownTruncated}
							<button type="button" class="mt-1 text-xs text-gray-500 hover:text-gray-700 dark:hover:text-gray-300 transition" on:click={() => (expandedContent = true)}>
								{$i18n.t('Show all ({{COUNT}} characters)', { COUNT: markdownContent.length.toLocaleString() })}
							</button>
						{/if}
					{:else if isDocx}
						{#if docxError}
							<div class="text-red-500 text-sm p-4">{docxError}</div>
						{:else if docxHtml}
							<div
								class="office-preview max-h-[60vh] overflow-auto p-4 prose dark:prose-invert max-w-full text-sm"
							>
								{@html docxHtml}
							</div>
						{:else}
							<div class="text-gray-500 text-sm p-4">No content available</div>
						{/if}
					{:else if isPptx}
						{#if pptxError}
							<div class="text-red-500 text-sm p-4">{pptxError}</div>
						{:else if pptxSlides.length > 0}
							<div class="max-h-[60vh] overflow-auto">
								<div class="flex justify-center p-4">
									<img
										src={pptxSlides[pptxCurrentSlide]}
										alt="Slide {pptxCurrentSlide + 1}"
										class="max-w-full max-h-[50vh] object-contain rounded-md shadow-lg"
										draggable="false"
									/>
								</div>
								{#if pptxSlides.length > 1}
									<div class="flex items-center justify-center gap-3 pb-3 text-sm text-gray-500">
										<button
											class="p-1.5 rounded-lg hover:bg-gray-100 dark:hover:bg-gray-800 disabled:opacity-30"
											disabled={pptxCurrentSlide === 0}
											type="button"
											aria-label="Previous slide"
											on:click={() => (pptxCurrentSlide = Math.max(0, pptxCurrentSlide - 1))}
										>
											<svg
												xmlns="http://www.w3.org/2000/svg"
												viewBox="0 0 20 20"
												fill="currentColor"
												class="size-5"
											>
												<path
													fill-rule="evenodd"
													d="M11.78 5.22a.75.75 0 0 1 0 1.06L8.06 10l3.72 3.72a.75.75 0 1 1-1.06 1.06l-4.25-4.25a.75.75 0 0 1 0-1.06l4.25-4.25a.75.75 0 0 1 1.06 0Z"
													clip-rule="evenodd"
												/>
											</svg>
										</button>
										<span>{pptxCurrentSlide + 1} / {pptxSlides.length}</span>
										<button
											class="p-1.5 rounded-lg hover:bg-gray-100 dark:hover:bg-gray-800 disabled:opacity-30"
											disabled={pptxCurrentSlide === pptxSlides.length - 1}
											type="button"
											aria-label="Next slide"
											on:click={() =>
												(pptxCurrentSlide = Math.min(pptxSlides.length - 1, pptxCurrentSlide + 1))}
										>
											<svg
												xmlns="http://www.w3.org/2000/svg"
												viewBox="0 0 20 20"
												fill="currentColor"
												class="size-5"
											>
												<path
													fill-rule="evenodd"
													d="M8.22 5.22a.75.75 0 0 1 1.06 0l4.25 4.25a.75.75 0 0 1 0 1.06l-4.25 4.25a.75.75 0 0 1-1.06-1.06L11.94 10 8.22 6.28a.75.75 0 0 1 0-1.06Z"
													clip-rule="evenodd"
												/>
											</svg>
										</button>
									</div>
								{/if}
							</div>
						{:else}
							<div class="text-gray-500 text-sm p-4">No content available</div>
						{/if}
					{:else}
						<div class="max-h-96 overflow-scroll scrollbar-hidden text-xs whitespace-pre-wrap">
							{(item?.file?.data?.content ?? '').trim() || 'No content'}
						</div>
					{/if}
				{/if}
			{:else}
				<div class="flex items-center justify-center py-6">
					<Spinner className="size-5" />
				</div>
			{/if}
		</div>
	</div>
</Modal>

<style>
	.file-metadata > div + div::before {
		content: '·';
		margin-inline-end: 0.25rem;
	}

	:global(.excel-table-container table) {
		width: 100%;
		border-collapse: collapse;
		font-size: 0.875rem;
		line-height: 1.25rem;
	}

	:global(.excel-table-container table td),
	:global(.excel-table-container table th) {
		border-width: 1px;
		border-style: solid;
		border-color: var(--color-gray-300, #cdcdcd);
		padding: 0.5rem 0.75rem;
		text-align: left;
	}

	:global(.dark .excel-table-container table td),
	:global(.dark .excel-table-container table th) {
		border-color: var(--color-gray-600, #676767);
	}

	:global(.excel-table-container table th) {
		background-color: var(--color-gray-100, #ececec);
		font-weight: 600;
	}

	:global(.dark .excel-table-container table th) {
		background-color: var(--color-gray-800, #333);
		color: var(--color-gray-100, #ececec);
	}

	:global(.excel-table-container table tr:nth-child(even)) {
		background-color: var(--color-gray-50, #f9f9f9);
	}

	:global(.dark .excel-table-container table tr:nth-child(even)) {
		background-color: rgba(38, 38, 38, 0.5);
	}

	:global(.excel-table-container table tr:hover) {
		background-color: var(--color-gray-100, #ececec);
	}

	:global(.dark .excel-table-container table tr:hover) {
		background-color: rgba(51, 51, 51, 0.5);
	}
</style>
