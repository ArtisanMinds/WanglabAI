<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, onMount, onDestroy, tick } from 'svelte';
	import { beforeNavigate } from '$app/navigation';
	import { toast } from 'svelte-sonner';
	import { ArrowLeft, BookmarkPlus, Settings2, Languages, Network, ScanText, NotebookPen, X, Download, Search, MessageSquare, Trash2, Plus, Pencil } from 'lucide-svelte';
	import PDFViewer from '$lib/components/common/PDFViewer.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import LibraryModelSettings from './LibraryModelSettings.svelte';
	import LibraryConversation from './LibraryConversation.svelte';
	import LibraryPdfExports from './LibraryPdfExports.svelte';
	import LibraryResearch from './LibraryResearch.svelte';
	import LibraryTranslationPane from './LibraryTranslationPane.svelte';
	import { libraryTaskError } from '$lib/utils/library';
	import type { PdfHighlight, PdfReadingProgress, PdfViewState } from '$lib/utils/pdfReader';
	import { pdfDisplayRect } from '$lib/utils/pdfReader';
	import {
		getPaper, updatePaper, paperContentUrl, getLibrarySettings, listNotes, saveNote,
		listAnnotations, addAnnotation, listArtifacts, listJobs, createLibraryJob, cancelLibraryJob,
		listBlocks, searchLibrary, deleteAnnotation, updateAnnotation, deleteNote,
		type LibraryPaper, type LibrarySettings, type LibraryNote, type LibraryAnnotation,
		type LibraryArtifact, type LibraryJob, type LibraryBlock, type LibrarySearchHit
	} from '$lib/apis/library';
	export let paperId: string;
	export let initialPage: number | undefined = undefined;
	const i18n = getContext<Writable<I18n>>('i18n');
	let paper: LibraryPaper | null = null;
	let settings: LibrarySettings | null = null;
	let notes: LibraryNote[] = [];
	let annotations: LibraryAnnotation[] = [];
	let translations: LibraryArtifact[] = [];
	let jobs: LibraryJob[] = [];
	let blocks: LibraryBlock[] = [];
	let blocksLoading = false;
	let translationDirty = false;
	let translationRevision = 0;
	let mobilePane: 'original' | 'translation' = 'translation';
	let selectedHighlightId = '';
	let sourceFocus: PdfHighlight | null = null;
	let pdfViewer: PDFViewer;
	let selectedNote: LibraryNote | null = null;
	let noteText = '';
	let noteTitle = '';
	let noteDirty = false;
	let noteSection: 'notes' | 'annotations' = 'notes';
	let confirmDeleteNote = false;
	let deletingNote = false;
	let annotationDraft: Partial<LibraryAnnotation> | null = null;
	let annotationText = '';
	let annotationColor = 'yellow';
	let annotationDirty = false;
	let savingAnnotation = false;
	const annotationColors = [
		{ value: 'yellow', label: 'Yellow', color: '#facc15' }, { value: 'green', label: 'Green', color: '#4ade80' },
		{ value: 'blue', label: 'Blue', color: '#60a5fa' }, { value: 'pink', label: 'Pink', color: '#f472b6' },
		{ value: 'purple', label: 'Purple', color: '#c084fc' }
	];
	let selection: { page: number; text: string; rects: LibraryAnnotation['anchor']['rects'] } | null = null;
	let currentPage = initialPage ?? 1;
	let targetPage: number | undefined;
	let startingPage = initialPage ?? 1;
	let startingView: Partial<PdfViewState> | null = null;
	let view: 'original' | 'translation' | 'bilingual' = 'original';
	let panel: 'notes' | 'settings' | 'search' | 'exports' | 'conversation' | 'translation' | 'recognition' | 'research' | null = null;
	let conversationOpened = false;
	let conversation: LibraryConversation;
	let openingConversation = false;
	let editedTitle = '';
	let editedTags = '';
	let error = '';
	let loading = true;
	let saving = false;
	let starting = false;
	let query = '';
	let hits: LibrarySearchHit[] = [];
	let searching = false;
	let searchController: AbortController | null = null;
	let blockController: AbortController | null = null;
	let mounted = false;
	let disposed = false;
	let poll: ReturnType<typeof setTimeout> | null = null;
	let progressTimer: ReturnType<typeof setTimeout> | null = null;
	let pendingProgress: LibraryPaper['read_progress'] | null = null;
	let progressWrite: Promise<void> = Promise.resolve();
	$: needsRecognition = paper?.status === 'no_text' || (Array.isArray(paper?.metadata?.needs_ocr_pages) && paper.metadata.needs_ocr_pages.length > 0);
	$: failedRecognition = Array.isArray(paper?.metadata?.failed_pages) && paper.metadata.failed_pages.length > 0;
	$: activeJobs = jobs.filter((job) => ['queued', 'running'].includes(job.status));
	$: pageTranslations = translations.filter((item) => item.data.page_index === currentPage - 1 && item.data.target_language === settings?.target_language && item.model_id === settings?.translation_model_id);
	$: translationKey = JSON.stringify([settings?.translation_model_id, settings?.target_language, settings?.glossary]);
	$: highlights = [...annotations.map((item): PdfHighlight => ({ id: item.id, rects: item.anchor.rects ?? [], color: ['yellow','green','blue','pink','purple'].includes(item.color) ? item.color as PdfHighlight['color'] : 'yellow' })), ...(sourceFocus ? [sourceFocus] : [])];
	$: jobRevision = jobs.map((job) => `${job.id}:${job.status}:${job.result?.completed ?? ''}`).join('|');
	$: translatedPageKey = view === 'original' && panel !== 'recognition' ? '' : JSON.stringify([currentPage, translationKey, jobRevision, view, panel === 'recognition']);
	$: if (mounted && translatedPageKey) void loadBlocks(currentPage);
	$: if (view === 'original' && panel !== 'recognition') blockController?.abort();
	$: if (mounted && initialPage !== undefined) jump(initialPage);

	async function loadBlocks(page: number) {
		blockController?.abort(); const request = new AbortController(); blockController = request;
		blocksLoading = true;
		try {
			const [response, artifacts] = await Promise.all([listBlocks(localStorage.token, paperId, page - 1, request.signal), view === 'original' ? Promise.resolve({ items: [] }) : listArtifacts(localStorage.token, paperId, 'translation', page - 1, request.signal)]);
			if (!request.signal.aborted) { blocks = response.items; translations = artifacts.items; error = ''; }
		} catch (reason) { if (!request.signal.aborted) error = message(reason); }
		finally { if (!request.signal.aborted) blocksLoading = false; }
	}
	const message = (reason: unknown) => reason instanceof Error ? reason.message : String(reason);
	async function refresh() {
		const [updatedPaper, taskList] = await Promise.all([
			getPaper(localStorage.token, paperId), listJobs(localStorage.token, paperId)
		]);
		if (disposed) return;
		paper = updatedPaper; jobs = taskList.items;
		if (poll) clearTimeout(poll); poll = null;
		if (jobs.some((job) => ['running', 'queued'].includes(job.status))) poll = setTimeout(checkJobs, 2500);
	}
	async function checkJobs() {
		poll = null;
		try { await refresh(); }
		catch (reason) { if (!disposed) { error = message(reason); poll = setTimeout(checkJobs, 5000); } }
	}
	function persistProgress() {
		if (!pendingProgress) return;
		const progress = pendingProgress; pendingProgress = null;
		progressWrite = progressWrite.catch(() => {}).then(async () => {
			await updatePaper(localStorage.token, paperId, { read_progress: progress }, { keepalive: true });
		}).catch((reason) => { if (!disposed) error = message(reason); });
	}
	function pageChanged(event: PdfReadingProgress) {
		currentPage = event.page;
		pendingProgress = { page: event.page, page_count: event.pageCount, progress: event.progress,
			scale: event.scale, left: event.left, top: event.top };
		if (progressTimer) clearTimeout(progressTimer);
		progressTimer = setTimeout(persistProgress, 600);
	}
	function jump(page: number) { currentPage = page; targetPage = page; }
	function selectBlock(block: LibraryBlock) {
		const box = block.bbox;
		const pages = Array.isArray(paper?.metadata?.pages) ? paper.metadata.pages : [];
		const rotation = Number(pages.find((page) => page.page_index === block.page_index)?.rotation ?? 0);
		selection = { page: block.page, text: block.text, rects: box ? [pdfDisplayRect({ page: block.page, x: box[0], y: box[1], width: box[2] - box[0], height: box[3] - box[1], coordinateSpace: 'pdf' }, rotation)] : [] };
	}
	async function showOriginal(block: LibraryBlock) {
		const box = block.bbox;
		if (!box) return;
		sourceFocus = { id: 'library-source-passage', color: 'blue', interactive: false, rects: [{ page: block.page, x: box[0], y: box[1], width: box[2] - box[0], height: box[3] - box[1], coordinateSpace: 'pdf' }] };
		selectedHighlightId = '';
		if (view === 'translation') view = 'bilingual';
		mobilePane = 'original'; jump(block.page);
		await tick();
		await pdfViewer?.revealRegion(sourceFocus.rects[0]);
	}
	function translationSaved(artifact: LibraryArtifact) {
		translations = [artifact, ...translations.filter((item) => item.id !== artifact.id)];
		translationRevision += 1;
	}
	async function changeHighlightColor(id: string, color: string) {
		const annotation = annotations.find((item) => item.id === id);
		if (!annotation || savingAnnotation) return;
		savingAnnotation = true;
		try {
			const saved = await updateAnnotation(localStorage.token, annotation, { color });
			annotations = annotations.map((item) => item.id === id ? saved : item);
			if (annotationDraft?.id === id) { annotationDraft = saved; annotationColor = color; }
		} catch (reason) { toast.error(message(reason)); }
		finally { savingAnnotation = false; }
	}
	async function start(kind: 'parse' | 'translate' | 'index' | 'recognize', full = false) {
		const model = kind === 'translate' ? settings?.translation_model_id : kind === 'recognize' ? settings?.recognition_model_id : settings?.index_model_id;
		if (kind !== 'parse' && !model) { panel = kind === 'recognize' ? 'recognition' : kind === 'translate' ? 'translation' : 'settings'; return; }
		starting = true;
		try {
			await createLibraryJob(localStorage.token, paperId, kind, kind === 'parse' ? null : model ?? null,
				kind === 'translate' ? { target_language: settings?.target_language, glossary: settings?.glossary, ...(full ? {} : { page_indices: [currentPage - 1] }) } : kind === 'recognize' && !full ? { page_indices: [currentPage - 1] } : {});
			if (kind === 'translate') { view = 'bilingual'; panel = null; }
			if (poll) clearTimeout(poll); await refresh();
		} catch (reason) { toast.error(message(reason)); }
		finally { starting = false; }
	}
	async function ask(selected = false) {
		if (openingConversation) return;
		openingConversation = true;
		const quote = selected ? selection : null;
		try {
			conversationOpened = true; panel = 'conversation';
			await tick();
			const text = quote ? `${$i18n.t('Help me understand this passage.')}\n\n${paper?.title}\n${$i18n.t('Reading page {{number}}', { number: quote.page })}\n/library/papers/${paperId}?page=${quote.page}\n\n${quote.text.slice(0, 16000)}` : '';
			if (!(await conversation.open(text)) && text) toast.error($i18n.t('Could not add the passage to the draft. Try again.'));
		} finally { openingConversation = false; }
	}
	function chooseNote(note: LibraryNote | null) {
		if (saving || deletingNote) return;
		if (noteDirty && !window.confirm($i18n.t('Leave without saving your notes?'))) return;
		selectedNote = note; noteText = note?.content ?? ''; noteTitle = note?.title ?? ''; noteDirty = false;
	}
	async function removeHighlight(annotation: LibraryAnnotation) {
		if (savingAnnotation || (annotationDraft?.id === annotation.id && annotationDirty && !window.confirm($i18n.t('Discard unsaved annotation?')))) return;
		try { await deleteAnnotation(localStorage.token, annotation.id); annotations = annotations.filter((item) => item.id !== annotation.id); if (selectedHighlightId === annotation.id) selectedHighlightId = ''; if (annotationDraft?.id === annotation.id) { annotationDraft = null; annotationDirty = false; } }
		catch (reason) { toast.error(message(reason)); }
	}
	function editAnnotation(annotation?: LibraryAnnotation) {
		if (savingAnnotation || (annotationDirty && !window.confirm($i18n.t('Discard unsaved annotation?')))) return;
		if (!annotation && !selection) return;
		annotationDraft = annotation ?? { page_index: selection!.page - 1, anchor: { quote: selection!.text, rects: selection!.rects }, kind: 'note' };
		annotationText = annotation?.content ?? ''; annotationColor = annotation?.color ?? 'yellow'; annotationDirty = false;
		noteSection = 'annotations'; panel = 'notes';
	}
	async function saveAnnotation() {
		if (!annotationDraft || savingAnnotation) return;
		savingAnnotation = true;
		const draft = annotationDraft;
		const content = annotationText; const color = annotationColor;
		try {
			const saved = draft.id ? await updateAnnotation(localStorage.token, draft as LibraryAnnotation, { content, color })
				: await addAnnotation(localStorage.token, paperId, { ...draft, content, color });
			annotations = [saved, ...annotations.filter((item) => item.id !== saved.id)];
			annotationDraft = saved; annotationDirty = annotationText !== content || annotationColor !== color;
			selection = null; pdfViewer?.clearTextSelection(); toast.success($i18n.t('Saved'));
		} catch (reason) { toast.error(message(reason)); }
		finally { savingAnnotation = false; }
	}
	async function removeCurrentNote() {
		if (!selectedNote || saving || deletingNote) return;
		const id = selectedNote.id; deletingNote = true;
		try {
			await deleteNote(localStorage.token, id); notes = notes.filter((note) => note.id !== id);
			selectedNote = notes[0] ?? null; noteText = selectedNote?.content ?? ''; noteTitle = selectedNote?.title ?? ''; noteDirty = false;
		} catch (reason) { toast.error(message(reason)); }
		finally { deletingNote = false; }
	}
	async function saveDetails() {
		try {
			paper = await updatePaper(localStorage.token, paperId, { title: editedTitle.trim(), tags: editedTags.split(/[,，]/).map((tag) => tag.trim()).filter(Boolean) });
			toast.success($i18n.t('Saved'));
		} catch (reason) { toast.error(message(reason)); }
	}
	async function saveCurrentNote() {
		if (saving || deletingNote) return;
		saving = true;
		const submittedText = noteText;
		const submittedTitle = noteTitle;
		try {
			const saved = await saveNote(localStorage.token, paperId, { ...selectedNote, title: submittedTitle.trim() || paper?.title || '', content: submittedText });
			selectedNote = saved; notes = [saved, ...notes.filter((note) => note.id !== saved.id)]; noteDirty = noteText !== submittedText || noteTitle !== submittedTitle;
			toast.success($i18n.t('Saved'));
		} catch (reason) { toast.error(message(reason)); }
		finally { saving = false; }
	}
	async function bookmark() {
		if (!selection || savingAnnotation) return;
		savingAnnotation = true;
		try {
			const saved = await addAnnotation(localStorage.token, paperId, { page_index: selection.page - 1, anchor: { quote: selection.text, rects: selection.rects }, color: 'yellow' });
			annotations = [...annotations, saved]; selectedHighlightId = saved.id;
			selection = null; pdfViewer?.clearTextSelection(); toast.success($i18n.t('Saved'));
		} catch (reason) { toast.error(message(reason)); }
		finally { savingAnnotation = false; }
	}
	function exportNotes() {
		const content = `# ${paper?.title || ''}\n\n${noteText}\n\n${annotations.map((item) => `> ${item.anchor.quote}\n\n${$i18n.t('Reading page {{number}}', { number: item.page_index + 1 })}\n${item.content}`).join('\n\n')}`;
		const url = URL.createObjectURL(new Blob([content], { type: 'text/markdown;charset=utf-8' }));
		const link = document.createElement('a'); link.href = url; link.download = `${paper?.title || 'notes'}.md`; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
	}
	async function search() {
		searchController?.abort(); const request = new AbortController(); searchController = request;
		searching = true;
		try { hits = (await searchLibrary(localStorage.token, query, [paperId], request.signal)).items; }
		catch (reason) { if (!request.signal.aborted) toast.error(message(reason)); }
		finally { if (!request.signal.aborted) searching = false; }
	}
	function visibilityChanged() { if (document.visibilityState === 'hidden') persistProgress(); }
	function preventLoss(event: BeforeUnloadEvent) { persistProgress(); if (noteDirty || annotationDirty || translationDirty) { event.preventDefault(); event.returnValue = ''; } }
	beforeNavigate(({ cancel, willUnload }) => { if (!willUnload && (noteDirty || annotationDirty || translationDirty) && !window.confirm($i18n.t(translationDirty ? 'Leave without saving your translation?' : 'Leave without saving your notes?'))) cancel(); });
	onMount(() => {
		window.addEventListener('beforeunload', preventLoss);
		window.addEventListener('pagehide', persistProgress);
		document.addEventListener('visibilitychange', visibilityChanged);
		void (async () => {
			try {
				const [value, preferences, noteList, annotationList, taskList] = await Promise.all([
					getPaper(localStorage.token, paperId), getLibrarySettings(localStorage.token), listNotes(localStorage.token, paperId), listAnnotations(localStorage.token, paperId), listJobs(localStorage.token, paperId)
				]);
				if (disposed) return;
				paper = value; settings = preferences; notes = noteList.items; annotations = annotationList.items;
				editedTitle = value.title; editedTags = value.tags.join(', ');
				selectedNote = notes[0] ?? null; noteText = selectedNote?.content ?? ''; noteTitle = selectedNote?.title ?? '';
				startingPage = initialPage ?? (value.read_progress.page || 1); currentPage = startingPage;
				startingView = initialPage !== undefined ? { scale: value.read_progress.scale } : { ...value.read_progress };
				jobs = taskList.items;
				if (jobs.some((job) => ['running', 'queued'].includes(job.status))) poll = setTimeout(checkJobs, 2500);
				mounted = true;
			} catch (reason) { error = message(reason); }
			finally { loading = false; }
		})();
	});
	onDestroy(() => {
		disposed = true; blockController?.abort(); searchController?.abort();
		if (poll) clearTimeout(poll); if (progressTimer) clearTimeout(progressTimer);
		if (typeof window !== 'undefined') {
			window.removeEventListener('beforeunload', preventLoss); window.removeEventListener('pagehide', persistProgress);
			document.removeEventListener('visibilitychange', visibilityChanged); persistProgress();
		}
	});
</script>

<ConfirmDialog bind:show={confirmDeleteNote} title={$i18n.t('Delete note')} message={$i18n.t('Delete this reading note?')} confirmLabel={$i18n.t('Delete')} onConfirm={removeCurrentNote} />

{#if loading}<div class="flex h-full items-center justify-center"><Spinner /></div>
{:else if paper}
	<div class="flex h-full min-h-0 flex-col">
		<div class="flex shrink-0 flex-wrap items-center gap-2 border-b border-gray-100 px-3 py-2 dark:border-gray-850">
			<a href="/library" aria-label={$i18n.t('Back')} class="rounded-lg p-1.5 hover:bg-gray-100 dark:hover:bg-gray-850"><ArrowLeft size={16} /></a>
			<span class="min-w-20 flex-1 truncate text-sm font-medium" title={paper.title}>{paper.title}</span>

			<Tooltip content={$i18n.t('Notes')}><button class="reader-action" aria-label={$i18n.t('Notes')} aria-pressed={panel === 'notes'} on:click={() => panel = panel === 'notes' ? null : 'notes'}><NotebookPen size={17} /></button></Tooltip>
			<Tooltip content={$i18n.t('Evidence')}><button class="reader-action" aria-label={$i18n.t('Evidence')} aria-pressed={panel === 'search'} on:click={() => panel = panel === 'search' ? null : 'search'}><Search size={17} /></button></Tooltip>
			<Tooltip content={$i18n.t('Export PDF')}><button class="reader-action" aria-label={$i18n.t('Export PDF')} aria-pressed={panel === 'exports'} on:click={() => panel = panel === 'exports' ? null : 'exports'}><Download size={17} /></button></Tooltip>
			<Tooltip content={$i18n.t('Reading settings')}><button class="reader-action" aria-label={$i18n.t('Reading settings')} aria-pressed={panel === 'settings'} on:click={() => panel = panel === 'settings' ? null : 'settings'}><Settings2 size={17} /></button></Tooltip>
		</div>
		<div class="flex shrink-0 flex-wrap items-center gap-2 px-3 pt-2 text-xs">
			<SegmentedControl>{#each ['original','translation','bilingual'] as mode}<button aria-pressed={view === mode} on:click={() => view = mode as typeof view}>{$i18n.t({ original: 'Original', translation: 'Translation', bilingual: 'Bilingual' }[mode])}</button>{/each}</SegmentedControl>
			{#if translationDirty}<button class="reader-primary text-xs text-gray-500" on:click={() => { view = 'translation'; mobilePane = 'translation'; }}>{$i18n.t('Editing translation')}</button>{/if}
			<div class="ml-auto flex items-center gap-1">
				<button class="reader-primary" aria-pressed={panel === 'translation'} on:click={() => panel = panel === 'translation' ? null : 'translation'}><Languages size={15} />{$i18n.t('Translate')}</button>
				<button class="reader-primary" disabled={openingConversation} aria-pressed={panel === 'conversation'} on:click={() => panel === 'conversation' ? panel = null : ask()}><MessageSquare size={15} />{$i18n.t('Ask')}</button>
				<button class="reader-primary" aria-pressed={panel === 'research'} on:click={() => panel = panel === 'research' ? null : 'research'}><Network size={15} />{$i18n.t('Research')}</button>
			</div>
		</div>
		<div class="flex h-8 shrink-0 items-center gap-2 overflow-hidden px-3 text-xs text-gray-500" aria-live="polite">
			{#if error}<span class="truncate text-red-500" title={error}>{error}</span>
			{:else if activeJobs.length}<Spinner className="size-3" /><span>{$i18n.t(activeJobs[0].kind === 'translate' ? 'Translating' : activeJobs[0].kind === 'index' ? 'Preparing research' : activeJobs[0].kind === 'embed' ? 'Preparing search' : activeJobs[0].kind === 'recognize' ? 'Recognizing text' : activeJobs[0].kind === 'research' ? 'Analyzing your papers' : 'Processing PDF')}</span><span>{activeJobs[0].result?.completed ?? ''}{activeJobs[0].result?.total ? ` / ${activeJobs[0].result.total}` : ''}</span><button class="ml-auto" on:click={async () => { try { await cancelLibraryJob(localStorage.token, activeJobs[0].id); if (poll) clearTimeout(poll); await refresh(); } catch (reason) { error = message(reason); } }}>{$i18n.t('Cancel')}</button>
			{:else if jobs[0]?.status === 'failed'}<span class="truncate" title={$i18n.t(libraryTaskError(jobs[0].error))}>{$i18n.t(libraryTaskError(jobs[0].error))}</span>{#if jobs[0].kind === 'recognize'}<button class="ml-auto shrink-0" on:click={() => panel = 'recognition'}>{$i18n.t('Recognize text')}</button>{/if}
			{:else if needsRecognition}<span class="truncate" title={$i18n.t(failedRecognition ? 'Some pages could not be recognized. Retry them or choose another model.' : 'Some pages need text recognition')}>{$i18n.t(failedRecognition ? 'Some pages could not be recognized. Retry them or choose another model.' : 'Some pages need text recognition')}</span><button class="ml-auto flex shrink-0 items-center gap-1" on:click={() => panel = 'recognition'}><ScanText size={14} />{$i18n.t('Recognize text')}</button>
			{/if}
		</div>
		<div class="relative flex min-h-0 flex-1">
			<div class:reader-bilingual={view === 'bilingual'} class="reader-pages grid min-h-0 min-w-0 flex-1 {view === 'bilingual' ? 'lg:grid-cols-2' : 'grid-cols-1'}">
				{#if view === 'bilingual'}
					<div class="col-span-full flex shrink-0 items-center justify-center border-b border-gray-100 py-1.5 dark:border-gray-850 lg:hidden"><SegmentedControl><button aria-pressed={mobilePane === 'original'} on:click={() => mobilePane = 'original'}>{$i18n.t('Original')}</button><button aria-pressed={mobilePane === 'translation'} on:click={() => mobilePane = 'translation'}>{$i18n.t('Translation')}</button></SegmentedControl></div>
				{/if}
				<div class="min-h-0 min-w-0 {view === 'translation' ? 'hidden' : view === 'bilingual' && mobilePane !== 'original' ? 'hidden lg:block' : ''}">
					<PDFViewer bind:this={pdfViewer} url={paperContentUrl(paperId)} documentId={paper.document_id} initialPage={startingPage} initialView={startingView} page={targetPage} {highlights} {selectedHighlightId} className="h-full w-full" onPageChange={pageChanged} onTextSelection={(event) => { selection = event.text.trim() ? event : null; sourceFocus = null; }} onSelectionClear={() => selection = null} onHighlightClick={(highlight) => selectedHighlightId = annotations.some((item) => item.id === highlight.id) ? highlight.id : ''}>
						<div slot="selectionActions" let:selection={selectedText} class="flex items-center gap-1">
							<button class="reader-context-action" disabled={openingConversation} on:click={() => { selection = selectedText; void ask(true); }}><MessageSquare size={14} />{$i18n.t('Ask')}</button>
							<button class="reader-context-action" disabled={savingAnnotation} on:click={() => { selection = selectedText; void bookmark(); }}><BookmarkPlus size={14} />{$i18n.t('Highlight')}</button>
							<button class="reader-context-action" disabled={savingAnnotation} on:click={() => { selection = selectedText; editAnnotation(); }}><Pencil size={14} />{$i18n.t('Annotate')}</button>
						</div>
						<div slot="highlightActions" let:highlight class="flex items-center gap-1">
							{@const annotation = annotations.find((item) => item.id === highlight.id)}
							{#if annotation}
								<Tooltip content={$i18n.t('Edit annotation')}><button class="reader-action" disabled={savingAnnotation} aria-label={$i18n.t('Edit annotation')} on:click={() => editAnnotation(annotation)}><Pencil size={15} /></button></Tooltip>
								<div class="mx-1 flex items-center gap-1" role="group" aria-label={$i18n.t('Highlight color')}>{#each annotationColors as color}<Tooltip content={$i18n.t(color.label)}><button class="reader-swatch" style:--swatch={color.color} aria-label={$i18n.t(color.label)} aria-pressed={annotation.color === color.value} disabled={savingAnnotation} on:click={() => changeHighlightColor(annotation.id, color.value)}><span></span></button></Tooltip>{/each}</div>
								<Tooltip content={$i18n.t('Delete annotation')}><button class="reader-action" disabled={savingAnnotation} aria-label={$i18n.t('Delete annotation')} on:click={() => removeHighlight(annotation)}><Trash2 size={15} /></button></Tooltip>
							{/if}
						</div>
					</PDFViewer>
				</div>
				<div class="min-h-0 min-w-0 border-gray-100 dark:border-gray-850 {view === 'bilingual' ? 'lg:border-l' : ''} {view === 'original' ? 'hidden' : view === 'bilingual' && mobilePane !== 'translation' ? 'hidden lg:block' : ''}">
					<LibraryTranslationPane {paperId} page={currentPage} pageCount={paper.page_count ?? 1} {blocks} translations={pageTranslations} loading={blocksLoading} busy={starting || activeJobs.some((job) => job.kind === 'translate')} bind:dirty={translationDirty} onPageChange={jump} onTranslate={() => panel = 'translation'} onSaved={translationSaved} onShowOriginal={showOriginal} />
				</div>
			</div>
			{#if conversationOpened}
				<aside style:display={panel === 'conversation' ? 'flex' : 'none'} class="absolute inset-y-0 right-0 z-20 w-full flex-col border-l border-gray-100 bg-white dark:border-gray-850 dark:bg-gray-900 xl:static xl:w-[min(50%,40rem)] xl:shrink-0">
					<div class="flex h-10 shrink-0 items-center justify-between px-4"><span class="text-sm font-medium">{$i18n.t('Conversation')}</span><button class="reader-action" aria-label={$i18n.t('Close')} on:click={() => panel = null}><X size={16} /></button></div>
					<LibraryConversation bind:this={conversation} {paperId} title={paper.title} />
				</aside>
			{/if}
			{#if panel && panel !== 'conversation'}
				<aside class="absolute inset-y-0 right-0 z-10 flex w-full flex-col border-l border-gray-100 bg-white dark:border-gray-850 dark:bg-gray-900 lg:static lg:shrink-0 {panel === 'research' ? 'lg:w-[min(52%,44rem)]' : 'max-w-sm lg:w-80'}">
					<div class="flex h-10 shrink-0 items-center justify-between px-4"><span class="text-sm font-medium">{$i18n.t(panel === 'notes' ? 'Notes' : panel === 'search' ? 'Evidence' : panel === 'exports' ? 'Export PDF' : panel === 'translation' ? 'Translate' : panel === 'recognition' ? 'Recognize text' : panel === 'research' ? 'Research' : 'Reading settings')}</span><button class="reader-action" aria-label={$i18n.t('Close')} on:click={() => panel = null}><X size={16} /></button></div>
					<div class="min-h-0 flex-1 overflow-y-auto">
						{#if panel === 'research'}<LibraryResearch {paper} />
						{:else if panel === 'translation'}
							{#if paper.status === 'no_text'}<div class="space-y-3 p-4 text-sm"><p class="text-gray-500">{$i18n.t('Recognize the text in this PDF first')}</p><button class="rounded-lg bg-gray-100 px-3 py-2 dark:bg-gray-850" on:click={() => panel = 'recognition'}>{$i18n.t('Recognize text')}</button></div>{:else}<LibraryModelSettings bind:value={settings} purpose="translation" disabled={starting || activeJobs.some(job => job.kind === 'translate' || job.kind === 'recognize' || job.kind === 'parse')} onStart={(full) => start('translate', full)} />{/if}
						{:else if panel === 'recognition'}
							<LibraryModelSettings bind:value={settings} purpose="recognition" disabled={starting || activeJobs.some(job => job.kind === 'recognize' || job.kind === 'parse')} onStart={(full) => start('recognize', full)} />
							{#if blocks.length}<div class="space-y-4 border-t border-gray-100 p-4 dark:border-gray-850"><div class="flex items-center justify-between text-xs text-gray-500"><span>{$i18n.t('Recognized text')} · {$i18n.t('Reading page {{number}}', { number: currentPage })}</span><div class="flex gap-3"><button disabled={currentPage <= 1} on:click={() => jump(currentPage - 1)}>{$i18n.t('Previous')}</button><button disabled={currentPage >= (paper.page_count ?? 1)} on:click={() => jump(currentPage + 1)}>{$i18n.t('Next')}</button></div></div>{#each blocks as block (block.id)}<section class="space-y-2"><p class="whitespace-pre-wrap text-sm leading-relaxed">{block.text}</p><div class="flex gap-3 text-xs text-gray-500"><button class="flex items-center gap-1" disabled={openingConversation} on:click={() => { selectBlock(block); void ask(true); }}><MessageSquare size={14} />{$i18n.t('Ask')}</button><button class="flex items-center gap-1" disabled={savingAnnotation} on:click={() => { selectBlock(block); void bookmark(); }}><BookmarkPlus size={14} />{$i18n.t('Highlight')}</button></div></section>{/each}</div>{/if}
						{:else if panel === 'settings'}
							<form class="space-y-3 border-b border-gray-100 p-4 dark:border-gray-850" on:submit|preventDefault={saveDetails}>
								<label class="block text-xs text-gray-500">{$i18n.t('Title')}<input bind:value={editedTitle} required maxlength="500" class="mt-1 w-full rounded-lg bg-gray-50 p-2 text-sm text-gray-900 outline-none dark:bg-gray-850 dark:text-gray-100" /></label>
								<label class="block text-xs text-gray-500">{$i18n.t('Tags')}<input bind:value={editedTags} class="mt-1 w-full rounded-lg bg-gray-50 p-2 text-sm text-gray-900 outline-none dark:bg-gray-850 dark:text-gray-100" placeholder={$i18n.t('Separate tags with commas')} /></label>
								<button class="rounded-lg bg-gray-100 px-3 py-1.5 text-xs dark:bg-gray-850">{$i18n.t('Save')}</button>
							</form>
							<LibraryModelSettings bind:value={settings} />
								{#if paper.parse_version && Array.isArray(paper.metadata?.pages) && paper.metadata.pages.some((page) => page.extraction === 'text_layer')}
									<div class="space-y-2 border-t border-gray-100 p-4 dark:border-gray-850"><p class="text-xs leading-relaxed text-gray-500">{$i18n.t('Refresh paragraph and table layout from the original PDF. Your saved annotations are retained.')}</p><button class="reader-primary bg-gray-100 text-xs dark:bg-gray-850" disabled={starting || activeJobs.length > 0 || translationDirty} on:click={() => start('parse')}>{$i18n.t('Refresh text extraction')}</button></div>
								{/if}
								<div class="flex flex-wrap gap-3 px-4 pb-4 text-xs text-gray-500"><button on:click={() => panel = 'recognition'}>{$i18n.t('Recognize text')}</button><button disabled={starting || activeJobs.some(job => job.kind === 'index')} on:click={() => start('index')}>{$i18n.t('Build knowledge index')}</button></div>
						{:else if panel === 'exports'}<LibraryPdfExports {paperId} title={paper.title} {settings} jobs={jobs.filter(job => job.kind === 'render')} onTranslate={() => panel = 'translation'} busy={activeJobs.some((job) => job.kind === 'render')} revision={`${jobRevision}:${translationRevision}`} onStarted={refresh} />
						{:else if panel === 'notes'}
							<div class="px-4 pb-3"><SegmentedControl><button aria-pressed={noteSection === 'notes'} on:click={() => noteSection = 'notes'}>{$i18n.t('Notes')}</button><button aria-pressed={noteSection === 'annotations'} on:click={() => noteSection = 'annotations'}>{$i18n.t('Annotations')}</button></SegmentedControl></div>
							{#if noteSection === 'notes'}
							<div class="flex flex-wrap gap-2 px-4 pb-3">{#each notes as note (note.id)}<button class="max-w-40 truncate rounded-lg px-2 py-1 text-xs hover:bg-gray-100 dark:hover:bg-gray-850" aria-pressed={selectedNote?.id === note.id} on:click={() => chooseNote(note)}>{note.title}</button>{/each}<button class="reader-action" aria-label={$i18n.t('New note')} on:click={() => chooseNote(null)}><Plus size={14} /></button></div>
							<div class="px-4 pb-4"><input class="mb-3 w-full bg-transparent text-sm font-medium outline-none" bind:value={noteTitle} on:input={() => noteDirty = true} maxlength="1000" aria-label={$i18n.t('Note title')} placeholder={$i18n.t('Note title')} />{#await import('$lib/components/common/RichTextInput.svelte')}<div class="flex min-h-40 items-center justify-center"><Spinner className="size-4" /></div>{:then module}{#key selectedNote?.id}<svelte:component this={module.default} value={noteText} onChange={(value) => { if (typeof value?.md === 'string' && value.md !== noteText) { noteText = value.md; noteDirty = true; } }} documentId={`library-note:${paperId}:${selectedNote?.id ?? 'new'}`} className="input-prose min-h-40 text-sm" placeholder={$i18n.t('Write your reading notes')} />{/key}{/await}
							<div class="mt-3 flex items-center gap-2"><button class="mr-auto rounded-lg bg-gray-900 px-3 py-1.5 text-xs text-white dark:bg-white dark:text-gray-900" disabled={saving || deletingNote} on:click={saveCurrentNote}>{$i18n.t('Save')}</button>{#if selectedNote}<button class="reader-action text-gray-500" disabled={saving || deletingNote} aria-label={$i18n.t('Delete note')} on:click={() => confirmDeleteNote = true}><Trash2 size={16} /></button>{/if}<button class="reader-action" aria-label={$i18n.t('Export notes')} on:click={exportNotes}><Download size={16} /></button></div></div>
							{:else}
								{#if annotationDraft}
									<form class="space-y-3 px-4 pb-4" on:submit|preventDefault={saveAnnotation}>
										<button type="button" class="block w-full border-l-2 border-gray-200 pl-3 text-left text-xs text-gray-500 dark:border-gray-700" on:click={() => jump((annotationDraft?.page_index ?? 0) + 1)}><span>{$i18n.t('Reading page {{number}}', { number: (annotationDraft.page_index ?? 0) + 1 })}</span><span class="mt-1 block max-h-24 overflow-y-auto whitespace-pre-wrap">{annotationDraft.anchor?.quote}</span></button>
										<textarea bind:value={annotationText} on:input={() => annotationDirty = true} maxlength="50000" aria-label={$i18n.t('Annotation text')} placeholder={$i18n.t('Add your thoughts about this passage')} class="min-h-28 w-full resize-y rounded-xl bg-gray-50 p-3 text-sm outline-none dark:bg-gray-850"></textarea>
										<div class="flex items-center gap-2" role="group" aria-label={$i18n.t('Highlight color')}>
											{#each annotationColors as color}<Tooltip content={$i18n.t(color.label)}><button type="button" aria-label={$i18n.t(color.label)} aria-pressed={annotationColor === color.value} class="flex size-7 items-center justify-center rounded-full border-2 {annotationColor === color.value ? 'border-gray-600 dark:border-gray-200' : 'border-transparent'}" on:click={() => { annotationColor = color.value; annotationDirty = true; }}><span class="size-4 rounded-full" style:background={color.color}></span></button></Tooltip>{/each}
											<button type="submit" disabled={savingAnnotation} class="ml-auto rounded-lg bg-gray-900 px-3 py-1.5 text-xs text-white disabled:opacity-50 dark:bg-white dark:text-gray-900">{$i18n.t('Save')}</button>
										</div>
									</form>
								{/if}
								{#each annotations as annotation (annotation.id)}
									<div class="border-t border-gray-100 p-4 dark:border-gray-850">
										<div class="flex items-start gap-2"><button class="min-w-0 flex-1 text-left" on:click={() => jump(annotation.page_index + 1)}><span class="flex items-center gap-2 text-xs text-gray-500"><span class="size-2 rounded-full" style:background={annotationColors.find(item => item.value === annotation.color)?.color}></span>{$i18n.t('Reading page {{number}}', { number: annotation.page_index + 1 })}</span><p class="mt-2 line-clamp-5 whitespace-pre-wrap text-sm">{annotation.anchor.quote}</p></button><button class="reader-action" disabled={savingAnnotation} aria-label={$i18n.t('Edit annotation')} on:click={() => editAnnotation(annotation)}><Pencil size={14} /></button><button class="reader-action" disabled={savingAnnotation} aria-label={$i18n.t('Delete annotation')} on:click={() => removeHighlight(annotation)}><Trash2 size={14} /></button></div>
										{#if annotation.content}<p class="mt-3 whitespace-pre-wrap text-sm text-gray-600 dark:text-gray-300">{annotation.content}</p>{/if}
									</div>
								{:else}{#if !annotationDraft}<p class="px-4 py-6 text-center text-xs text-gray-500">{$i18n.t('Select text in the PDF to highlight or annotate')}</p>{/if}{/each}
							{/if}
						{:else}
							<form class="flex gap-2 p-4" on:submit|preventDefault={search}><input class="min-w-0 flex-1 rounded-xl bg-gray-50 px-3 py-2 text-sm outline-none dark:bg-gray-850" bind:value={query} placeholder={$i18n.t('Search this paper')} /><button disabled={searching || !query.trim()} aria-label={$i18n.t('Search')}><Search size={16} /></button></form>
							{#each hits as hit (hit.source_id)}<button class="block w-full border-t border-gray-100 p-4 text-left dark:border-gray-850" on:click={() => jump(hit.page)}><span class="text-xs text-gray-500">{$i18n.t('Reading page {{number}}', { number: hit.page })}</span><p class="mt-2 text-sm">{hit.text}</p></button>{/each}
						{/if}
					</div>
				</aside>
			{/if}
		</div>
	</div>
{:else}<p class="p-6 text-sm text-red-500" role="alert">{error}</p>{/if}

<style>
	.reader-pages { grid-template-rows: minmax(0, 1fr); }
	.reader-bilingual { grid-template-rows: auto minmax(0, 1fr); }
	@media (min-width: 1024px) { .reader-bilingual { grid-template-rows: minmax(0, 1fr); } }
	.reader-primary { display:flex; align-items:center; justify-content:center; gap:6px; padding:7px 9px; border-radius:8px; }
	.reader-primary:hover,.reader-primary[aria-pressed='true'] { background:rgb(128 128 128 / .12); }
	.reader-primary:disabled { opacity:.4; }
	.reader-action { display:flex; align-items:center; justify-content:center; padding:6px; border-radius:8px; }
	.reader-action:hover,.reader-action[aria-pressed='true'] { background:rgb(128 128 128 / .12); }
	.reader-action:disabled { opacity:.4; }
	.reader-context-action { display:flex; align-items:center; gap:6px; padding:7px 9px; border-radius:8px; font-size:12px; white-space:nowrap; }
	.reader-context-action:hover:not(:disabled) { background:rgb(128 128 128 / .12); }
	.reader-context-action:disabled { opacity:.4; }
	.reader-swatch { display:flex; align-items:center; justify-content:center; width:25px; height:25px; border:2px solid transparent; border-radius:50%; }
	.reader-swatch span { width:15px; height:15px; border-radius:50%; background:var(--swatch); }
	.reader-swatch[aria-pressed='true'] { border-color:currentColor; }
	.reader-swatch:hover { background:rgb(128 128 128 / .12); }
	.reader-primary:focus-visible,.reader-action:focus-visible,.reader-context-action:focus-visible,.reader-swatch:focus-visible { outline:2px solid #6b7280; outline-offset:2px; }
	.reader-primary:active:not(:disabled),.reader-action:active:not(:disabled),.reader-context-action:active:not(:disabled) { background:rgb(128 128 128 / .22); }
	.reader-primary:disabled,.reader-action:disabled,.reader-context-action:disabled,.reader-swatch:disabled { cursor:not-allowed; }
</style>
