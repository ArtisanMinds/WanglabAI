<script lang="ts">
	import type { Readable, Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, onMount, onDestroy, tick } from 'svelte';
	import { beforeNavigate } from '$app/navigation';
	import { toast } from 'svelte-sonner';
	import LibraryGraph from './LibraryGraph.svelte';
	import Star from '$lib/components/icons/Star.svelte';
	import GraphIcon from '$lib/components/icons/PaperGraph.svelte';
	import ArrowLeft from '$lib/components/icons/ArrowLeft.svelte';
	import BookmarkPlus from '$lib/components/icons/Bookmark.svelte';
	import Settings2 from '$lib/components/icons/AdjustmentsHorizontal.svelte';
	import Sparkles from '$lib/components/icons/Sparkles.svelte';
	import Photo from '$lib/components/icons/Photo.svelte';
	import NotebookPen from '$lib/components/icons/BookOpen.svelte';
	import X from '$lib/components/icons/XMark.svelte';
	import Download from '$lib/components/icons/ArrowDownTray.svelte';
	import Search from '$lib/components/icons/Search.svelte';
	import MessageSquare from '$lib/components/icons/ChatBubbleOval.svelte';
	import Trash2 from '$lib/components/icons/GarbageBin.svelte';
	import Pencil from '$lib/components/icons/Pencil.svelte';
	import PDFViewer from '$lib/components/common/PDFViewer.svelte';
	import PanelResizeHandle from '$lib/components/common/PanelResizeHandle.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import LibraryNotes from './LibraryNotes.svelte';
	import LibraryModelSettings from './LibraryModelSettings.svelte';
	import LibraryConversation from './LibraryConversation.svelte';
	import LibraryPdfExports from './LibraryPdfExports.svelte';
	import LibraryGuide from './LibraryGuide.svelte';
	import LibraryMaterialActions from './LibraryMaterialActions.svelte';
	import LibraryMaterials from './LibraryMaterials.svelte';
	import LibraryReferenceHover from './LibraryReferenceHover.svelte';
	import WorkspaceFileMenu from '$lib/components/projects/WorkspaceFileMenu.svelte';
	import LibraryTranslationPane from './LibraryTranslationPane.svelte';
	import LibraryDiscussion from './LibraryDiscussion.svelte';
	import LibraryPaperInfoDialog from './LibraryPaperInfoDialog.svelte';
	import { countsOf } from './LibrarySupplementTabs.svelte';
	import LibrarySupplements from './LibrarySupplements.svelte';
	import LibrarySupplementPreview from './LibrarySupplementPreview.svelte';
	import LibraryReplacePdf from './LibraryReplacePdf.svelte';
	import DocumentArrowUp from '$lib/components/icons/DocumentArrowUp.svelte';
	import Clipboard from '$lib/components/icons/Clipboard.svelte';
	import { copyToClipboard } from '$lib/utils';
	import { Paperclip } from 'lucide-svelte';
	import InfoCircle from '$lib/components/icons/InfoCircle.svelte';
	import LibraryShareDialog from './LibraryShareDialog.svelte';
	import LibrarySaveShareDialog from './LibrarySaveShareDialog.svelte';
	import LibraryIcon from '$lib/components/icons/ArchiveBox.svelte';
	import Modal from '$lib/components/common/Modal.svelte';
	import ChatBubbles from '$lib/components/icons/ChatBubbles.svelte';
	import Users from '$lib/components/icons/Users.svelte';
	import UsersSolid from '$lib/components/icons/UsersSolid.svelte';
	import { user } from '$lib/stores';
	import { libraryJobMilestones, libraryTaskError, paperBib } from '$lib/utils/library';
	import { activeLibraryGuideEmbedding, libraryGuideGraphBatches, libraryGuideRetry, libraryGuideStageLabel, libraryReaderSourceKey } from '$lib/utils/libraryGuide';
	import { confirmedMaterialRegion, imageDataUrl, materialPassage, materialRegionId } from '$lib/utils/libraryMaterials';
	import type { PdfHighlight, PdfReadingProgress, PdfViewState, PdfReadingPosition, PdfSourceRegion, PdfMaterialRegion } from '$lib/utils/pdfReader';
	import { pdfDisplayRect, pdfSourceTextLines, pdfSourceTextRect, pdfTextColumns } from '$lib/utils/pdfReader';
	import { citationExclusionRects } from '$lib/utils/libraryReferences';
	import {
		getPaper, getGroupShare, updatePaper, saveReadingProgress, paperContentUrl, getLibrarySettings, listNotes,
		listAnnotations, addAnnotation, listArtifacts, listJobs, createLibraryJob, cancelLibraryJob, retryLibraryGuideJob,
		listBlocks, listReferences, listMaterials, materialImage, searchLibrary, deleteAnnotation, updateAnnotation, getPaperDiscussion,
		clearOrphanedCorrections, type LibraryOrphanedCorrection, type LibraryDiscussion as Discussion, type LibraryGroup,
		type LibraryPaper, type LibrarySettings, type LibraryNote, type LibraryAnnotation,
		type LibraryArtifact, type LibraryJob, type LibraryBlock, type LibraryPageNote, type LibrarySearchHit, type LibraryCitationStyle, type LibraryReference, type LibraryMaterial, type LibrarySupplement
	} from '$lib/apis/library';
	export let paperId: string;
	const shareSummary = getContext<(id: string) => import('$lib/apis/library').LibrarySupplementSummary | null | undefined>('libraryShareSupplementSummary');
	const catalogChanged = getContext<() => void>('libraryCatalogChanged') ?? (() => {});
	export let initialPage: number | undefined = undefined;
	export let initialPanel: string | null = null;
	export let initialNoteId: string | null = null;
	export let originGroup = '';
	export let originShare = '';
	export let initialSupplement: { id: string; page?: number } | null = null;
	/** Return to the parent paper or group after opening a supplementary PDF. */
	export let returnTo = '';
	$: groupName = myGroups.find(group => group.id === originGroup)?.name;
	$: backUrl = supplementBack || (originGroup ? `/library?group=${encodeURIComponent(originGroup)}` : '/library');
	const i18n = getContext<Writable<I18n>>('i18n');
	let paper: LibraryPaper | null = null;
	let sharedTitle = '';
	$: readerTitle = sharedTitle || paper?.title || '';
	let settings: LibrarySettings | null = null;
	let notes: LibraryNote[] = [];
	let notesLoading = true;
	let notesRequested = false;
	async function loadNotes() {
		notesRequested = true;
		try { const result = await listNotes(localStorage.token, paperId); if (!disposed) notes = result.items; }
		catch (reason) { if (!disposed) error = message(reason); }
		finally { notesLoading = false; }
	}
	let annotations: LibraryAnnotation[] = [];
	let translations: LibraryArtifact[] = [];
	let references: LibraryReference[] = [];
	let citationStyles: LibraryCitationStyle[] = [];
	let referencesRevision: string | null = null;
	let materials: LibraryMaterial[] = [];
	let loadedMaterialsRevision: string | null = null;
	let materialsController: AbortController | null = null;
	let materialsLoading = true;
	let materialsError = '';
	const materialDraftController = new AbortController();
	let askingMaterial = '';
	async function loadMaterialRegions(revision: string) {
		loadedMaterialsRevision = revision;
		materialsLoading = true;
		materialsError = '';
		materialsController?.abort();
		const request = new AbortController(); materialsController = request;
		try {
			const result = await listMaterials(localStorage.token, paperId, request.signal);
			if (!disposed && !request.signal.aborted) materials = result.items;
		} catch (reason) { if (!disposed && !request.signal.aborted) { materials = []; materialsError = message(reason); } }
		finally { if (!disposed && !request.signal.aborted) materialsLoading = false; }
	}
	let pdfCitation: { anchor: HTMLElement; rect: DOMRect; numbers: number[]; items?: LibraryReference[]; key: string } | null = null;
	let sourceHighlight: PdfHighlight | null = null;
	let sourceHighlightTimer: ReturnType<typeof setTimeout>;
	let referenceRetry: ReturnType<typeof setTimeout>;
	async function loadReferences(revision: string, retry = true) {
		clearTimeout(referenceRetry);
		if (referencesRevision !== revision) { references = []; citationStyles = []; }
		referencesRevision = revision;
		const result = await listReferences(localStorage.token, paperId).catch(() => null);
		if (disposed || referencesRevision !== revision) return;
		if (!result) {
			if (retry) referenceRetry = setTimeout(() => void loadReferences(revision, false), 1800);
			return;
		}
		references = result.items;
		citationStyles = result.citation_styles ?? [];
	}
	function updateReferences(updated: LibraryReference[]) {
		if (!updated.length) return;
		const byIndex = new Map(updated.map(item => [item.index, item]));
		references = references.map(item => {
			const next = byIndex.get(item.index);
			return next && next.text === item.text && next.label === item.label ? next : item;
		});
	}
	function citationHovered(citation: { anchor: HTMLElement; rect: DOMRect; numbers: number[]; items?: LibraryReference[] } | null) {
		if (!citation) { pdfCitation = null; return; }
		const key = citation.items?.map(item => item.doi ?? item.label).join(',') || citation.numbers.join(',');
		if (pdfCitation?.anchor !== citation.anchor || pdfCitation.key !== key) pdfCitation = { ...citation, key };
	}
	let jobs: LibraryJob[] = [];
	let blocks: LibraryBlock[] = [];
	let blocksLoading = false;
	let readingMode: 'continuous' | 'page' = 'continuous';
	let sourcePosition: PdfReadingPosition | null = null;
	let pageCache: Record<number, { blocks: LibraryBlock[]; pageNotes?: LibraryPageNote[]; translations: LibraryArtifact[]; translationKey?: string }> = {};
	let cacheRevision = '';
	const pageRequests = new Map<number, AbortController>();
	let readerPages: HTMLDivElement;
	let readerWorkspace: HTMLDivElement;
	let sourceShare = 50;
	let panelWidth = 400;
	let pagesWidth = 800;
	let workspaceWidth = 1200;
	function rememberWidths() { localStorage.setItem('libraryReaderWidths', JSON.stringify({ sourceShare, panelWidth })); }
	function sourceMoved(position: PdfReadingPosition) { currentPage = position.page; sourcePosition = position; }
	function translationMoved(position: PdfReadingPosition) {
		currentPage = position.page; sourcePosition = null;
		void pdfViewer?.syncPosition(position);
	}
	let translationDirty = false;
	let translationRevision = 0;
	let mobilePane: 'original' | 'translation' = 'translation';
	let selectedHighlightId = '';
	let pdfViewer: PDFViewer;
	let noteDirty = false;
	let noteQueue: { text: string; page: number }[] = [];
	let annotationsSection: HTMLElement;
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
	let translationOpened = false;
	$: if (view !== 'original') translationOpened = true;
	let panel: 'notes' | 'settings' | 'search' | 'exports' | 'conversation' | 'guide' | 'discussion' | 'graph' | 'supplements' | null = null;
	let supplementsOpened = Boolean(initialSupplement);
	let manageSupplements = false;
	let supplementSection: 'files' | 'figures' = 'files';
	let activeSupplement: { item: LibrarySupplement; page: number } | null = null;
	let previewTrigger: HTMLElement | null = null;
	let supplementsButton: HTMLButtonElement;
	$: if (panel === 'supplements') supplementsOpened = true;
	function toggleSupplements(manage: boolean) {
		if (panel === 'supplements' && manageSupplements === manage) { panel = null; return; }
		manageSupplements = manage;
		supplementSection = 'files';
		panel = 'supplements';
	}
	function previewSupplement(item: LibrarySupplement, page: number) {
		if (!activeSupplement && document.activeElement instanceof HTMLElement) previewTrigger = document.activeElement;
		pdfCitation = null;
		pdfViewer?.clearTextSelection();
		activeSupplement = { item, page };
	}
	async function closeSupplement() {
		if (!activeSupplement) return;
		activeSupplement = null;
		if (panel === 'supplements' && !window.matchMedia('(min-width: 1024px)').matches) panel = null;
		await tick();
		const trigger = previewTrigger?.getClientRects().length ? previewTrigger : supplementsButton;
		previewTrigger = null;
		trigger?.focus({ preventScroll: true });
	}
	function supplementChanges(items: LibrarySupplement[]) {
		catalogChanged();
		if (!activeSupplement) return;
		const item = items.find((entry) => entry.id === activeSupplement?.item.id);
		if (item) activeSupplement = { ...activeSupplement, item };
		else void closeSupplement();
	}
	// A group reading shows the share's published files; my own paper shows mine.
	$: supplementShare = originShare || String(paper?.metadata?.group_share_id ?? '');
	$: supplementOwner = supplementShare ? { shareId: supplementShare } : { paperId };
	$: supplementOf = paper?.metadata?.supplement_of as { paper_id?: string; title?: string } | undefined;
	$: supplementBack = returnTo.startsWith('/library') ? returnTo : supplementOf?.paper_id ? `/library/papers/${encodeURIComponent(supplementOf.paper_id)}` : '';
	let discussions: Discussion[] = [];
	const researchGroups = getContext<Readable<LibraryGroup[]>>('libraryResearchGroups');
	let discussionGroups: LibraryGroup[] = [];
	// A group share's reading uses the groups returned with its discussion; my own copy uses the layout's list.
	$: myGroups = supplementShare ? discussionGroups : $researchGroups;
	let discussionQuote = '';
	let showShare = false;
	let showInfo = false;
	let showSave = false;
	let replacer: LibraryReplacePdf;
	let replacing = false;
	let replacedHint = false;
	let showCorrections = false;
	let correctionsHidden = false;
	$: orphanedCorrections = (paper?.metadata?.orphaned_corrections ?? []) as LibraryOrphanedCorrection[];
	// Annotations made on an earlier PDF whose text is no longer at the same place are listed, not drawn.
	$: previousVersion = (annotation: LibraryAnnotation) => Boolean(annotation.document_id && annotation.document_id !== paper?.document_id);
	let savedShare = false;
	let shareRevision = 0;
	function paperShared(groupId: string) {
		catalogChanged();
		shareRevision++;
		if (disposed) return;
		paper = { ...paper, shared_group_ids: [...new Set([...(paper.shared_group_ids ?? []), groupId])] };
		void loadDiscussion();
	}
	// Group discussion belongs to a group share's reading, never to my own copy of the PDF.
	async function loadDiscussion() {
		const share = supplementShare;
		try {
			if (!share) { discussions = []; return; }
			const result = await getPaperDiscussion(localStorage.token, paperId);
			discussions = result.items.filter((item) => item.id === share); discussionGroups = result.groups;
		}
		catch { discussions = []; discussionGroups = []; }
	}
	let conversationOpened = false;
	let conversation: LibraryConversation;
	let openingConversation = false;
	let error = '';
	let loading = true;
	let starting = false;
	let query = '';
	let hits: LibrarySearchHit[] = [];
	let searching = false;
	let searchController: AbortController | null = null;
	let blockController: AbortController | null = null;
	let mounted = false;
	let disposed = false;
	let poll: ReturnType<typeof setTimeout> | null = null;
	let retryingGuide = false;
	let guideRetryEpoch = 0;
	let progressTimer: ReturnType<typeof setTimeout> | null = null;
	let pendingProgress: LibraryPaper['read_progress'] | null = null;
	let progressWrite: Promise<void> = Promise.resolve();
	$: needsRecognition = paper?.status === 'no_text' || (Array.isArray(paper?.metadata?.needs_ocr_pages) && paper.metadata.needs_ocr_pages.length > 0);
	$: activeJobs = jobs.filter((job) => ['queued', 'running'].includes(job.status));
	// The status line follows only the AI guide skill: its pages, then the knowledge graph it starts.
	$: guideJob = activeJobs.find((job) => job.kind === 'guide') ?? activeJobs.find((job) => job.kind === 'index') ?? null;
	$: guideProgress = (guideJob?.result ?? {}) as { stage?: string; done?: number[]; total?: number; cost?: number; completed?: number };
	$: graphBatches = guideJob?.status === 'running' ? libraryGuideGraphBatches(guideJob.result) : null;
	$: lastGuide = jobs.find((job) => job.kind === 'guide') ?? null;
	$: guideEmbedding = activeLibraryGuideEmbedding(jobs, paper?.source_version);
	$: guideError = libraryGuideRetry(lastGuide, paper?.page_count)?.message ?? libraryTaskError(lastGuide?.error);
	$: materialsRevision = JSON.stringify([paper?.source_version ?? paper?.parse_version,
		jobs.filter((job) => job.kind === 'guide' && job.status === 'completed').map((job) => job.id)]);
	$: graphRevision = JSON.stringify([materialsRevision, jobs.filter((job) => job.kind === 'index' && job.status === 'completed').map((job) => job.id)]);
	$: indexRevision = jobs.filter((job) => job.kind === 'embed' && job.status === 'completed').map((job) => job.id).join('|');
	$: if (mounted && materialsRevision !== referencesRevision) void loadReferences(materialsRevision);
	$: if (mounted && materialsRevision !== loadedMaterialsRevision) void loadMaterialRegions(materialsRevision);
	$: if (mounted && panel === 'notes' && !notesRequested) void loadNotes();
	$: materialColumns = new Map(Object.entries(pageCache).map(([number, data]) => [Number(number), pdfTextColumns(data.blocks
		.filter(block => !block.kind || ['text', 'paragraph', 'body'].includes(block.kind))
		.flatMap(block => pdfSourceTextLines(block.meta?.source_lines, Number(number)).map(line => pdfSourceTextRect(line.page, line.bbox))))]));
	$: materialRegions = materials.map(item => confirmedMaterialRegion(item, $i18n.t, materialColumns.get(item.page_index + 1))).filter((region): region is PdfMaterialRegion => region !== null);
	$: referenceByNumber = new Map(references.filter(item => item.number !== null).map(item => [item.number as number, item]));
	$: canShare = myGroups.some((group) => group.can_share);
	$: sharedByMe = Boolean(paper?.shared_group_ids?.length);
	$: shareLabel = $i18n.t(sharedByMe ? 'Already shared' : 'Share to research group');
	$: moreActions = supplementOf ? [] : [
		{ id: 'exports', label: 'Export PDF', icon: Download },
		{ id: 'settings', label: 'Translation settings', icon: Settings2 },
		...(paper?.metadata?.group_share_id ? [] : [{ id: 'replace', label: 'Replace PDF', icon: DocumentArrowUp }])
	];
	$: pageTranslations = translations.filter((item) => item.data.target_language === settings?.target_language);
	$: blocks = pageCache[currentPage]?.blocks ?? [];
	$: translations = Object.values(pageCache).flatMap(page => page.translations);
	$: blocksLoading = !pageCache[currentPage];
	$: pageRotations = Object.fromEntries((Array.isArray(paper?.metadata?.pages) ? paper.metadata.pages : []).map(page => [page.page_index + 1, Number(page.rotation ?? 0)]));
	$: pageAspects = Object.fromEntries((Array.isArray(paper?.metadata?.pages) ? paper.metadata.pages : [])
		.filter(page => page.width > 0 && page.height > 0).map(page => [page.page_index + 1, Number(page.width) / Number(page.height)]));
	$: translationKey = JSON.stringify([settings?.translation_model_id, settings?.target_language, settings?.glossary]);
	$: highlights = [...annotations.filter((item) => !previousVersion(item)).map((item): PdfHighlight => ({ id: item.id, rects: item.anchor.rects ?? [], color: ['yellow','green','blue','pink','purple'].includes(item.color) ? item.color as PdfHighlight['color'] : 'yellow' })), ...(sourceHighlight ? [sourceHighlight] : []) ];
	$: sourceRegions = Object.values(pageCache).flatMap(page => page.blocks.flatMap(block =>
		pdfSourceTextLines(block.meta?.source_lines, block.page_index + 1).map((line, index): PdfSourceRegion => ({
			id: `${block.id}:${index}`, page: line.page, text: line.text, rect: pdfSourceTextRect(line.page, line.bbox)
		}))));
	$: nonCitationRegions = Object.values(pageCache).flatMap(page => [
		...(page.pageNotes ?? []),
		...page.blocks.filter(block => ['formula', 'reference', 'table'].includes(block.kind ?? ''))
	].flatMap(citationExclusionRects));
	$: sourceTextLines = Object.values(pageCache).flatMap(page => page.blocks
		.filter(block => block.meta?.source_text_extraction === 'ocr')
		.flatMap(block => pdfSourceTextLines(block.meta?.source_lines, block.page_index + 1)));
	$: jobRevision = JSON.stringify([paper?.source_version ?? paper?.parse_version,
		jobs.map((job) => `${job.id}:${job.status}:${job.result?.completed ?? ''}`)]);
	$: sourceDataKey = libraryReaderSourceKey(paper, jobs);
	$: translatedDataKey = JSON.stringify([translationKey, jobs.filter(job => job.kind === 'translate'
		&& (job.status === 'completed' || job.result?.completed)).map(job => [job.id, job.status, job.result?.completed])]);
	$: if (mounted) void loadBlocks(currentPage, sourceDataKey, view === 'original' || !settings ? '' : translatedDataKey, readingMode);
	$: if (mounted && initialPage !== undefined) jump(initialPage);

	async function loadBlocks(page: number, sourceKey: string, targetKey: string, mode: typeof readingMode) {
		if (sourceKey !== cacheRevision) {
			cacheRevision = sourceKey;
			for (const request of pageRequests.values()) request.abort();
			pageRequests.clear(); pageCache = {};
		}
		const numbers = targetKey ? [page, page - 1, ...(mode === 'continuous' ? [page + 1] : [])] : [page];
		await Promise.all(numbers.filter(number => number >= 1 && number <= (paper?.page_count ?? 1)).map(async number => {
			const cached = pageCache[number];
			if ((cached && (!targetKey || cached.translationKey === targetKey)) || pageRequests.has(number)) return;
			const request = new AbortController(); pageRequests.set(number, request);
			try {
				const [response, artifacts] = await Promise.all([
					cached ? null : listBlocks(localStorage.token, paperId, number - 1, request.signal),
					targetKey ? listArtifacts(localStorage.token, paperId, 'translation', number - 1, request.signal, 0, true) : null
				]);
				if (!request.signal.aborted && sourceKey === cacheRevision) {
					pageCache = { ...pageCache, [number]: {
						blocks: response?.items ?? cached?.blocks ?? [], pageNotes: response ? response.page_notes : cached?.pageNotes,
						translations: (artifacts?.items ?? []).filter(item => item.data.target_language === settings?.target_language),
						translationKey: targetKey
					} };
					if (number === currentPage) error = '';
				}
			} catch (reason) { if (!request.signal.aborted && number === currentPage) error = message(reason); }
			finally {
				if (pageRequests.get(number) === request) {
					pageRequests.delete(number);
					if (pageCache[number] && !disposed && view !== 'original' && settings && targetKey !== translatedDataKey)
						void loadBlocks(currentPage, sourceDataKey, translatedDataKey, readingMode);
				}
			}
		}));
	}
	const message = (reason: unknown) => reason instanceof Error ? reason.message : String(reason);
	async function prepareConversation() {
		if (disposed) return;
		conversationOpened = true;
		await tick();
		if (!disposed) void conversation?.prepare();
	}
	async function refresh(knownJobs?: LibraryJob[]) {
		const revision = shareRevision;
		const retryEpoch = guideRetryEpoch;
		const [updatedPaper, taskList] = await Promise.all([
			getPaper(localStorage.token, paperId, undefined, true), knownJobs ? { items: knownJobs } : listJobs(localStorage.token, paperId)
		]);
		if (disposed || retryEpoch !== guideRetryEpoch) return;
		// Annotations follow a newly extracted PDF text when their quote is still in place.
		if (updatedPaper.source_version !== paper?.source_version) void listAnnotations(localStorage.token, paperId)
			.then((value) => { if (!disposed) annotations = value.items; }).catch(() => {});
		paper = revision === shareRevision ? updatedPaper : { ...updatedPaper, shared_group_ids: paper.shared_group_ids };
		updateJobs(taskList.items);
	}
	function updateJobs(items: LibraryJob[]) {
		if (jobs.some((job) => ['queued', 'running'].includes(job.status) &&
			items.some((current) => current.id === job.id && current.status !== job.status))) catalogChanged();
		jobs = items;
		if (poll) clearTimeout(poll); poll = null;
		if (jobs.some((job) => ['running', 'queued'].includes(job.status))) poll = setTimeout(checkJobs, 2500);
	}
	async function retryGuide(jobId: string) {
		if (retryingGuide) return;
		retryingGuide = true;
		try {
			const job = await retryLibraryGuideJob(localStorage.token, jobId);
			if (disposed) return;
			guideRetryEpoch++;
			updateJobs([job, ...jobs.filter((item) => item.id !== job.id)]);
		} catch (reason) {
			if (!disposed) toast.error(message(reason));
		} finally {
			retryingGuide = false;
		}
	}
	async function checkJobs() {
		poll = null;
		const retryEpoch = guideRetryEpoch;
		try {
			const taskList = await listJobs(localStorage.token, paperId);
			if (disposed || retryEpoch !== guideRetryEpoch) return;
			if (libraryJobMilestones(taskList.items) === libraryJobMilestones(jobs)) updateJobs(taskList.items);
			else await refresh(taskList.items);
		}
		catch (reason) { if (!disposed && !poll) { error = message(reason); poll = setTimeout(checkJobs, 5000); } }
	}
	function persistProgress() {
		if (!pendingProgress) return;
		const progress = pendingProgress; pendingProgress = null;
		progressWrite = progressWrite.catch(() => {}).then(async () => {
			await saveReadingProgress(localStorage.token, paperId, progress);
		}).catch((reason) => { if (!disposed) error = message(reason); });
	}
	function pageChanged(event: PdfReadingProgress) {
		currentPage = event.page;
		pendingProgress = { page: event.page, page_count: event.pageCount, progress: event.progress,
			scale: event.scale, left: event.left, top: event.top };
		if (progressTimer) clearTimeout(progressTimer);
		progressTimer = setTimeout(persistProgress, 600);
	}
	function jump(page: number) { currentPage = page; sourcePosition = { page, x: 0, y: 0 }; void pdfViewer?.syncPosition(sourcePosition); }
	function translationSaved(artifact: LibraryArtifact) {
		const number = (artifact.data.page_index ?? 0) + 1;
		const cached = pageCache[number];
		if (cached) pageCache = { ...pageCache, [number]: { ...cached, translations: [artifact, ...cached.translations.filter(item => item.id !== artifact.id)] } };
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
	async function refreshExtraction() {
		starting = true;
		try { await createLibraryJob(localStorage.token, paperId, 'parse', null); if (poll) clearTimeout(poll); await refresh(); }
		catch (reason) { toast.error(message(reason)); }
		finally { starting = false; }
	}
	async function guideStarted() { view = view === 'original' ? 'bilingual' : view; if (poll) clearTimeout(poll); await refresh(); }
	async function ask(quote?: { text: string; page: number; endPage: number; translated: boolean }) {
		if (openingConversation || askingMaterial) return;
		openingConversation = true;
		try {
			conversationOpened = true; panel = 'conversation';
			await tick();
			if (!quote || !paper) { await conversation.openDraft(); return; }
			const number = quote.endPage === quote.page ? String(quote.page) : `${quote.page}–${quote.endPage}`;
			const label = `${$i18n.t(quote.translated ? 'Translation' : 'Selected text')} · ${$i18n.t('Reading page {{number}}', { number })}`;
			const accepted = await conversation.openWithPassage({ ...quote, paperId, filename: paper.filename || paper.title, label });
			if (!accepted) toast.error($i18n.t('Could not add the passage to the draft. Try again.'));
		} finally { openingConversation = false; }
	}
	async function askMaterial(item: LibraryMaterial | undefined) {
		if (askingMaterial || openingConversation) return;
		if (!paper || !item || !confirmedMaterialRegion(item, $i18n.t)) return;
		askingMaterial = materialRegionId(item);
		const passage = materialPassage(item, $i18n.t, {paperId, documentId: paper.document_id, filename: paper.filename || paper.title});
		let crop = '';
		try {
			let image: string | undefined;
			if (item.kind === 'figure' || !item.text.trim()) {
				crop = await materialImage(localStorage.token, paperId, item.index, materialDraftController.signal, [item.page_index, ...item.bbox].join(','));
				image = await imageDataUrl(crop);
			}
			if (disposed || paperId !== passage.paperId) return;
			conversationOpened = true; panel = 'conversation'; await tick();
			const accepted = await conversation.openWithPassage(passage, image);
			if (!accepted && !disposed) toast.error($i18n.t('Could not add the passage to the draft. Try again.'));
		} catch (reason) { if (!disposed) toast.error(message(reason)); }
		finally { if (crop) URL.revokeObjectURL(crop); askingMaterial = ''; }
	}
	async function locateSource(page: number, bbox?: number[], blockId?: string) {
		void closeSupplement();
		if (panel === 'supplements' && !window.matchMedia('(min-width: 1024px)').matches) panel = null;
		if (view === 'translation') view = 'bilingual';
		mobilePane = 'original';
		jump(page);
		clearTimeout(sourceHighlightTimer); sourceHighlight = null;
		if (!bbox || bbox.length !== 4 || bbox.some(value => !Number.isFinite(value))) return;
		const [left, top, right, bottom] = bbox;
		if (right <= left || bottom <= top || (right - left) * (bottom - top) >= .95) return;
		const block = blockId ? pageCache[page]?.blocks.find(block => block.id === blockId) : null;
		const lines = pdfSourceTextLines(block?.meta?.source_lines, page);
		const rects = lines.length ? lines.map(line => pdfSourceTextRect(page, line.bbox)) : [pdfSourceTextRect(page, bbox)];
		if (rects.length) sourceHighlight = { id: 'library-source-region', interactive: false, color: 'blue', rects };
		clearTimeout(sourceHighlightTimer); sourceHighlightTimer = setTimeout(() => sourceHighlight = null, 4500);
		await tick();
		const rect = pdfDisplayRect(rects[0] ?? pdfSourceTextRect(page, bbox), pageRotations[page] ?? 0);
		await pdfViewer?.syncPosition({ page, x: rect.x, y: Math.max(0, rect.y - .025) });
	}
	function askText(text: string, page: number) { void ask({ text, page, endPage: page, translated: false }); }
	function askTranslation(text: string, page: number, endPage: number) {
		void ask({ text, page: Math.min(page, endPage), endPage: Math.max(page, endPage), translated: true });
	}
	function addToNotes(text: string, page: number) {
		noteQueue = [...noteQueue, { text: text.slice(0, 8000), page }];
		panel = 'notes'; selection = null; pdfViewer?.clearTextSelection();
	}
	function moreAction(id: string) {
		if (id !== 'replace') { panel = id as typeof panel; return; }
		if (translationDirty || annotationDirty) toast.info($i18n.t('Save your changes first'));
		else if (activeJobs.length) toast.info($i18n.t('Wait for the current task to finish before replacing the PDF'));
		else replacer.open();
	}
	async function pdfReplaced() {
		catalogChanged();
		startingPage = currentPage; startingView = null;
		replacedHint = true; correctionsHidden = false;
		if (poll) clearTimeout(poll);
		await refresh();
		panel = 'guide';
	}
	async function clearCorrections() {
		try {
			await clearOrphanedCorrections(localStorage.token, paperId);
			const { orphaned_corrections: _, ...metadata } = paper?.metadata ?? {};
			paper = { ...paper, metadata };
			showCorrections = false;
		} catch (reason) { toast.error(message(reason)); }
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
		panel = 'notes'; void tick().then(() => annotationsSection?.scrollIntoView({ block: 'nearest' }));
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
		try {
			const widths = JSON.parse(localStorage.getItem('libraryReaderWidths') ?? '{}');
			if (Number.isFinite(widths.sourceShare)) sourceShare = Math.max(25, Math.min(75, widths.sourceShare));
			if (Number.isFinite(widths.panelWidth)) panelWidth = Math.max(280, widths.panelWidth);
		} catch { /* Invalid saved widths use the default layout. */ }
		window.addEventListener('beforeunload', preventLoss);
		window.addEventListener('pagehide', persistProgress);
		document.addEventListener('visibilitychange', visibilityChanged);
		void (async () => {
			try {
				// The PDF only needs the paper record; side panels load independently.
				void getLibrarySettings(localStorage.token, paperId).then(value => { if (!disposed) settings = value; }).catch(reason => { if (!disposed) error = message(reason); });
				void listAnnotations(localStorage.token, paperId).then(value => { if (!disposed) annotations = value.items; }).catch(reason => { if (!disposed) error = message(reason); });
				const retryEpoch = guideRetryEpoch;
				void listJobs(localStorage.token, paperId).then(value => {
					if (!disposed && retryEpoch === guideRetryEpoch) updateJobs(value.items);
				}).catch(reason => { if (!disposed && retryEpoch === guideRetryEpoch) error = message(reason); });
				const value = await getPaper(localStorage.token, paperId, undefined, true);
				if (disposed) return;
				paper = value;
				const shareId = originShare || String(value.metadata?.group_share_id ?? '');
				if (shareId) void getGroupShare(localStorage.token, shareId).then(share => {
					if (!disposed) sharedTitle = share.title;
				}).catch(reason => { if (!disposed) error = message(reason); });
				startingPage = initialPage ?? (value.read_progress.page || 1); currentPage = startingPage;
				startingView = initialPage !== undefined ? { scale: value.read_progress.scale } : { ...value.read_progress };
				mounted = true;
				if (initialPanel === 'info') showInfo = true;
				else if (['notes', 'graph', 'supplements'].includes(initialPanel ?? '')
					|| (initialPanel === 'guide' && !value.metadata?.supplement_of)) panel = initialPanel as typeof panel;
				void loadDiscussion().then(() => { if (initialPanel === 'discussion' && discussions.length) panel = 'discussion'; });
			} catch (reason) { error = message(reason); }
			finally { loading = false; }
		})();
	});
	onDestroy(() => {
		disposed = true; clearTimeout(referenceRetry); blockController?.abort(); searchController?.abort();
		materialsController?.abort(); materialDraftController.abort();
		clearTimeout(sourceHighlightTimer);
		for (const request of pageRequests.values()) request.abort();
		if (poll) clearTimeout(poll); if (progressTimer) clearTimeout(progressTimer);
		if (typeof window !== 'undefined') {
			window.removeEventListener('beforeunload', preventLoss); window.removeEventListener('pagehide', persistProgress);
			document.removeEventListener('visibilitychange', visibilityChanged); persistProgress();
		}
	});
</script>

<svelte:window on:keydown={(event) => {
	if (event.key === 'Escape' && activeSupplement && !event.defaultPrevented && !document.querySelector('.modal')) void closeSupplement();
}} />

{#if pdfCitation}{#key pdfCitation.anchor}{#key pdfCitation.key}<LibraryReferenceHover {paperId} onResolved={updateReferences} anchor={pdfCitation.anchor} rect={pdfCitation.rect} items={pdfCitation.items ?? pdfCitation.numbers.flatMap(number => referenceByNumber.get(number) ?? [])} missing={pdfCitation.numbers.filter(number => !referenceByNumber.has(number))} onClose={() => pdfCitation = null} />{/key}{/key}{/if}

{#if showShare && paper && canShare}<LibraryShareDialog bind:show={showShare} groups={myGroups.filter(group => group.can_share)} paper={paper} onClose={() => showShare = false} onShared={paperShared} />{/if}
<LibraryReplacePdf bind:this={replacer} bind:busy={replacing} {paperId} onReplaced={pdfReplaced} />
<LibraryPaperInfoDialog bind:show={showInfo} {paperId} shareId={supplementShare}
	onSaved={(saved) => { paper = { ...paper, ...saved }; catalogChanged(); }}
	onShareSaved={(saved) => { sharedTitle = saved.title; catalogChanged(); }} />
<Modal bind:show={showCorrections} size="md">
	<div class="flex max-h-[80dvh] flex-col">
		<div class="flex shrink-0 items-center justify-between gap-3 border-b border-gray-100 px-4 py-3 dark:border-gray-850"><h2 class="text-sm font-medium">{$i18n.t('Edited translations to reapply')}</h2><button class="reader-action" aria-label={$i18n.t('Close')} on:click={() => showCorrections = false}><X className="size-4" /></button></div>
		<p class="shrink-0 px-4 pt-3 text-xs leading-relaxed text-gray-500">{$i18n.t('The text of these paragraphs changed when the PDF text was extracted again. Copy your translation into the paragraph’s translation to keep it.')}</p>
		<div class="min-h-0 flex-1 divide-y divide-gray-100 overflow-y-auto px-4 dark:divide-gray-850">
			{#each orphanedCorrections as item, index (index)}
				<div class="space-y-2 py-3 text-sm">
					<div class="flex items-center gap-2 text-xs text-gray-500">
						{#if item.page_index !== null}<button class="hover:text-gray-900 dark:hover:text-white" on:click={() => { showCorrections = false; jump((item.page_index ?? 0) + 1); }}>{$i18n.t('Reading page {{number}}', { number: item.page_index + 1 })}</button>{/if}
						<Tooltip content={$i18n.t('Copy')}><button class="reader-action ml-auto" aria-label={$i18n.t('Copy')} on:click={async () => { if (await copyToClipboard(item.translation)) toast.success($i18n.t('Copied to clipboard')); }}><Clipboard className="size-3.5" /></button></Tooltip>
					</div>
					<p class="line-clamp-4 whitespace-pre-wrap text-xs text-gray-500">{item.source}</p>
					<p class="whitespace-pre-wrap">{item.translation}</p>
				</div>
			{/each}
		</div>
		<div class="flex shrink-0 justify-end border-t border-gray-100 px-4 py-3 dark:border-gray-850"><button class="reader-primary text-xs text-gray-500" on:click={clearCorrections}>{$i18n.t('Clear this list')}</button></div>
	</div>
</Modal>
<Modal bind:show={showSave} size="sm">{#if showSave && paper}<LibrarySaveShareDialog shareId={originShare} title={paper.title} onClose={() => showSave = false} onSaved={() => { savedShare = true; catalogChanged(); }} />{/if}</Modal>

{#if loading}<div class="flex h-full items-center justify-center"><Spinner /></div>
{:else if paper}
	<div class="reader-shell flex h-full min-h-0 flex-col overflow-hidden">
		<div class="reader-titlebar flex h-12 shrink-0 items-center gap-2 border-b border-gray-100 px-3 dark:border-gray-850">
			<a href={backUrl} aria-label={$i18n.t('Back')} class="rounded-lg p-1.5 hover:bg-gray-100 dark:hover:bg-gray-850"><ArrowLeft className="w-[16px] h-[16px]" /></a>
			<a href={backUrl} class="max-w-40 truncate text-xs text-gray-500 hover:text-gray-900 dark:hover:text-white">{returnTo.split('?')[0] === '/library/notes' ? $i18n.t('Notes') : supplementBack ? $i18n.t('Back to paper') : originGroup ? groupName || $i18n.t('Research group') : $i18n.t('My Library')}</a>
			<span class="min-w-20 flex-1 truncate text-sm font-medium" title={readerTitle}>{readerTitle}</span>
			{#if supplementOf?.title}<svelte:element this={supplementBack ? 'a' : 'span'} href={supplementBack || undefined} style="flex-shrink:1" class="hidden min-w-0 max-w-56 truncate text-xs text-gray-500 hover:text-gray-900 md:block dark:hover:text-white" title={supplementOf.title}>{$i18n.t('Supplementary material of {{title}}', { title: supplementOf.title })}</svelte:element>{/if}

			{#if discussions.length}<Tooltip content={$i18n.t('Group discussion')}><button class="reader-action" aria-label={$i18n.t('Group discussion')} aria-pressed={panel === 'discussion'} on:click={() => panel = panel === 'discussion' ? null : 'discussion'}><ChatBubbles className="w-[17px] h-[17px]" /></button></Tooltip>{/if}
			<Tooltip content={$i18n.t('Evidence')}><button class="reader-action" aria-label={$i18n.t('Evidence')} aria-pressed={panel === 'search'} on:click={() => panel = panel === 'search' ? null : 'search'}><Search className="w-[17px] h-[17px]" /></button></Tooltip>
			{#if !originGroup && !paper.metadata?.group_share_id && (myGroups.length || sharedByMe)}<Tooltip content={shareLabel}><button class="reader-action {sharedByMe ? 'text-blue-600 dark:text-blue-400' : ''}" disabled={!canShare} aria-label={shareLabel} on:click={() => showShare = true}>{#if sharedByMe}<UsersSolid className="size-[17px]" />{:else}<Users className="size-[17px]" />{/if}</button></Tooltip>{/if}
			{#if originShare && !savedShare && paper.metadata?.group_share_id === originShare}<Tooltip content={$i18n.t('Add to my bookshelf')}><button class="reader-action" aria-label={$i18n.t('Add to my bookshelf')} on:click={() => showSave = true}><LibraryIcon className="size-[17px]" /></button></Tooltip>{/if}
			<Tooltip content={$i18n.t(paper.favorite ? 'Remove from favorites' : 'Add to favorites')}><button class="reader-action" class:text-amber-500={paper.favorite} aria-label={$i18n.t(paper.favorite ? 'Remove from favorites' : 'Add to favorites')} aria-pressed={paper.favorite} on:click={async () => { try { const updated = await updatePaper(localStorage.token, paperId, { favorite: !paper.favorite }); paper = { ...paper, ...updated }; catalogChanged(); } catch (reason) { toast.error(message(reason)); } }}><Star className="w-[17px] h-[17px]" /></button></Tooltip>
			<Tooltip content={$i18n.t('Graph')}><button class="reader-action" aria-label={$i18n.t('Graph')} aria-pressed={panel === 'graph'} on:click={() => panel = panel === 'graph' ? null : 'graph'}><GraphIcon className="w-[17px] h-[17px]" /></button></Tooltip>
			<Tooltip content={$i18n.t('Manage supplementary materials')}><button class="reader-action" aria-label={$i18n.t('Manage supplementary materials')} aria-pressed={panel === 'supplements' && manageSupplements} on:click={() => toggleSupplements(true)}><Paperclip class="w-[17px] h-[17px]" /></button></Tooltip>
			<Tooltip content={$i18n.t('Paper information')}><button class="reader-action" aria-label={$i18n.t('Paper information')} aria-haspopup="dialog" on:click={() => showInfo = true}><InfoCircle className="w-[17px] h-[17px]" /></button></Tooltip>
			{#if moreActions.length}<WorkspaceFileMenu name={paper.title} baseActions={false} extraActions={moreActions} on:action={(event) => moreAction(event.detail)} />{/if}
		</div>
		<div class="reader-modebar flex h-11 shrink-0 items-center gap-2 overflow-x-auto px-3 text-xs">
			{#if !supplementOf}<SegmentedControl>{#each ['original','translation','bilingual'] as mode}<button aria-pressed={view === mode} on:click={() => view = mode as typeof view}>{$i18n.t({ original: 'Original', translation: 'Translation', bilingual: 'Bilingual' }[mode])}</button>{/each}</SegmentedControl>{/if}
			<SegmentedControl>{#each ['continuous', 'page'] as mode}<button aria-pressed={readingMode === mode} on:click={() => readingMode = mode as typeof readingMode}>{$i18n.t(mode === 'continuous' ? 'Continuous scroll' : 'Paginated')}</button>{/each}</SegmentedControl>
			{#if translationDirty}<button class="reader-primary text-xs text-gray-500" on:click={() => { view = 'translation'; mobilePane = 'translation'; }}>{$i18n.t('Editing translation')}</button>{/if}
			<div class="ml-auto flex items-center gap-1">
					{#if !supplementOf}<button class="reader-primary" aria-pressed={panel === 'guide'} on:click={() => panel = panel === 'guide' ? null : 'guide'}><Sparkles className="w-[15px] h-[15px]" />{$i18n.t('AI guide')}</button>{/if}
					<button class="reader-primary" disabled={openingConversation} aria-pressed={panel === 'conversation'} on:pointerenter={prepareConversation} on:focus={prepareConversation} on:click={() => panel === 'conversation' ? panel = null : ask()}><MessageSquare className="w-[15px] h-[15px]" />{$i18n.t('Q&A')}</button>
					<button class="reader-primary" aria-pressed={panel === 'notes'} on:click={() => panel = panel === 'notes' ? null : 'notes'}><NotebookPen className="w-[15px] h-[15px]" />{$i18n.t('Notes')}</button>
					<button bind:this={supplementsButton} class="reader-primary" aria-pressed={panel === 'supplements' && !manageSupplements} on:click={() => toggleSupplements(false)}><Photo className="w-[15px] h-[15px]" />{$i18n.t('Supplementary materials')}</button>
			</div>
		</div>
		{#if error || (!supplementOf && (guideJob || guideEmbedding || lastGuide?.status === 'failed' || (orphanedCorrections.length && !correctionsHidden) || (needsRecognition && !paper.metadata?.guide)))}
		<div class="flex h-8 shrink-0 items-center gap-2 overflow-hidden px-3 text-xs text-gray-500" aria-live="polite">
				{#if error}<span class="truncate text-red-500" title={error}>{error}</span>
				{:else if guideJob}<Spinner className="size-3" /><button class="truncate" on:click={() => panel = 'guide'}>{$i18n.t('AI guide')} · {$i18n.t(guideJob.status === 'queued' ? 'Queued' : libraryGuideStageLabel(guideJob.kind === 'index' ? 'graph' : guideProgress.stage))}</button>
					{#if guideJob.kind === 'guide' && guideProgress.stage === 'pages' && guideProgress.total}<span class="shrink-0 tabular-nums">{guideProgress.done?.length ?? 0} / {guideProgress.total}</span>
					{:else if graphBatches}<span class="shrink-0 tabular-nums">{$i18n.t('Extracted {{done}} of {{total}} batches', graphBatches)}</span>{/if}
					<button class="ml-auto" on:click={async () => { try { if (guideJob) await cancelLibraryJob(localStorage.token, guideJob.id); if (poll) clearTimeout(poll); await refresh(); } catch (reason) { error = message(reason); } }}>{$i18n.t('Cancel')}</button>
				{:else if guideEmbedding}<Spinner className="size-3" /><button class="truncate" on:click={() => panel = 'guide'}>{$i18n.t('Preparing search')}{#if guideEmbedding.status === 'queued'} · {$i18n.t('Queued')}{/if}</button>
				{:else if lastGuide?.status === 'failed'}<span class="truncate" title={$i18n.t(guideError)}>{$i18n.t('AI guide')} · {$i18n.t(guideError)}</span>{#if panel !== 'guide'}<button class="ml-auto shrink-0" on:click={() => panel = 'guide'}>{$i18n.t('Open AI guide')}</button>{/if}
				{:else if orphanedCorrections.length && !correctionsHidden}<span class="truncate">{$i18n.t('{{count}} of your edited translations are in paragraphs that changed', { count: orphanedCorrections.length })}</span><button class="ml-auto shrink-0" on:click={() => showCorrections = true}>{$i18n.t('View')}</button><button class="shrink-0 rounded p-0.5" aria-label={$i18n.t('Dismiss')} on:click={() => correctionsHidden = true}><X className="size-3.5" /></button>
				{:else if needsRecognition && !paper.metadata?.guide}<span class="truncate">{$i18n.t('Some pages have no text layer. AI guide reads them from the page images.')}</span><button class="ml-auto flex shrink-0 items-center gap-1" on:click={() => panel = 'guide'}><Sparkles className="w-[14px] h-[14px]" />{$i18n.t('AI guide')}</button>
				{/if}
		</div>
		{/if}
		<div bind:this={readerWorkspace} bind:clientWidth={workspaceWidth} class="reader-workspace relative flex min-h-0 flex-1 overflow-hidden" style:--reader-panel-width={`${panelWidth}px`}>
			<div bind:this={readerPages} bind:clientWidth={pagesWidth} style:--reader-source-share={`${sourceShare}%`} class:reader-bilingual={view === 'bilingual'} class="reader-pages relative isolate grid min-h-0 min-w-0 flex-1 grid-cols-1">
				{#if view === 'bilingual'}
					<div inert={Boolean(activeSupplement)} class="col-span-full flex shrink-0 items-center justify-center border-b border-gray-100 py-1.5 dark:border-gray-850 lg:hidden"><SegmentedControl><button aria-pressed={mobilePane === 'original'} on:click={() => mobilePane = 'original'}>{$i18n.t('Original')}</button><button aria-pressed={mobilePane === 'translation'} on:click={() => mobilePane = 'translation'}>{$i18n.t('Translation')}</button></SegmentedControl></div>
				{/if}
				<div inert={Boolean(activeSupplement)} class="min-h-0 min-w-0 {view === 'translation' ? 'hidden' : view === 'bilingual' && mobilePane !== 'original' ? 'hidden lg:block' : ''}">
					<PDFViewer bind:this={pdfViewer} url={paperContentUrl(paperId)} documentId={paper.document_id} initialPage={startingPage} initialView={startingView} {readingMode} onPositionChange={sourceMoved} citationNumbers={[...referenceByNumber.keys()]} citationReferences={references} {citationStyles} {nonCitationRegions} onCitationHover={citationHovered} page={targetPage} {materialRegions} {sourceRegions} {sourceTextLines} {highlights} {selectedHighlightId} className="h-full w-full" onPageChange={pageChanged} onTextSelection={(event) => { selection = event.text.trim() ? event : null; }} onSelectionClear={() => selection = null} onHighlightClick={(highlight) => selectedHighlightId = annotations.some((item) => item.id === highlight.id) ? highlight.id : ''}>
						<div slot="selectionActions" let:selection={selectedText} class="flex flex-wrap items-center gap-1">
							<button class="reader-context-action" disabled={openingConversation || !!askingMaterial} on:click={() => { void ask({ text: selectedText.text, page: selectedText.page, endPage: selectedText.endPage, translated: false }); pdfViewer?.clearTextSelection(); }}><MessageSquare className="w-[14px] h-[14px]" />{$i18n.t('Q&A')}</button>
							<button class="reader-context-action" disabled={savingAnnotation} on:click={() => { selection = selectedText; void bookmark(); }}><BookmarkPlus className="w-[14px] h-[14px]" />{$i18n.t('Highlight')}</button>
							<button class="reader-context-action" disabled={savingAnnotation} on:click={() => { selection = selectedText; editAnnotation(); }}><Pencil className="w-[14px] h-[14px]" />{$i18n.t('Annotate')}</button>
							<button class="reader-context-action" on:click={() => addToNotes(selectedText.text, selectedText.page)}><NotebookPen className="w-[14px] h-[14px]" />{$i18n.t('Add to notes')}</button>
							{#if discussions.length}<button class="reader-context-action" on:click={() => { discussionQuote = selectedText.text.trim().slice(0, 4000); panel = 'discussion'; pdfViewer?.clearTextSelection(); }}><ChatBubbles className="w-[14px] h-[14px]" />{$i18n.t('Discuss')}</button>{/if}
						</div>
						<div slot="materialActions" let:region class="min-w-0">
							<LibraryMaterialActions label={region.label} page={region.page} busy={askingMaterial === region.id} disabled={openingConversation || !!askingMaterial}
								onAsk={() => askMaterial(materials.find(item => materialRegionId(item) === region.id))} />
						</div>
						<div slot="sourceActions" let:region class="flex items-center gap-1">
							<span class="px-2 text-xs text-gray-500">{$i18n.t('Reading page {{number}}', { number: region.page })}</span>
							<button class="reader-context-action" disabled={openingConversation || !!askingMaterial} on:click={() => askText(region.text, region.page)}><MessageSquare className="w-[14px] h-[14px]" />{$i18n.t('Q&A')}</button>
							<button class="reader-context-action" on:click={() => addToNotes(region.text, region.page)}><NotebookPen className="w-[14px] h-[14px]" />{$i18n.t('Add to notes')}</button>
						</div>
						<div slot="highlightActions" let:highlight class="flex items-center gap-1">
							{@const annotation = annotations.find((item) => item.id === highlight.id)}
							{#if annotation}
								<Tooltip content={$i18n.t('Edit annotation')}><button class="reader-action" disabled={savingAnnotation} aria-label={$i18n.t('Edit annotation')} on:click={() => editAnnotation(annotation)}><Pencil className="w-[15px] h-[15px]" /></button></Tooltip>
								<div class="mx-1 flex items-center gap-1" role="group" aria-label={$i18n.t('Highlight color')}>{#each annotationColors as color}<Tooltip content={$i18n.t(color.label)}><button class="reader-swatch" style:--swatch={color.color} aria-label={$i18n.t(color.label)} aria-pressed={annotation.color === color.value} disabled={savingAnnotation} on:click={() => changeHighlightColor(annotation.id, color.value)}><span></span></button></Tooltip>{/each}</div>
								<Tooltip content={$i18n.t('Delete annotation')}><button class="reader-action" disabled={savingAnnotation} aria-label={$i18n.t('Delete annotation')} on:click={() => removeHighlight(annotation)}><Trash2 className="w-[15px] h-[15px]" /></button></Tooltip>
							{/if}
						</div>
					</PDFViewer>
				</div>
				<div inert={Boolean(activeSupplement)} class="min-h-0 min-w-0 {view === 'original' ? 'hidden' : view === 'bilingual' && mobilePane !== 'translation' ? 'hidden lg:block' : ''}">
					{#if translationOpened}<LibraryTranslationPane targetLanguage={settings?.target_language ?? ''} sourceLanguage={paperBib(paper).language ?? ''} onReferencesResolved={updateReferences} {references} {citationStyles} onLocate={locateSource} {readingMode} pages={pageCache} {sourcePosition} figures={materials} {pageAspects} onAskMaterial={askMaterial} {askingMaterial} materialAskDisabled={openingConversation} onAskText={askTranslation} onNoteText={addToNotes} onPositionChange={translationMoved} {paperId} page={currentPage} pageCount={paper.page_count ?? 1} {blocks} translations={pageTranslations} loading={blocksLoading} bind:dirty={translationDirty} onPageChange={jump} onSaved={translationSaved} />{/if}
				</div>
				{#if view === 'bilingual' && !activeSupplement}<PanelResizeHandle className="hidden lg:block" label={$i18n.t('Resize reading panes')} position="var(--reader-divider-start)" value={pagesWidth * sourceShare / 100} min={pagesWidth * .25} max={pagesWidth * .75} defaultValue={pagesWidth / 2} deferResize onResize={width => sourceShare = width / pagesWidth * 100} onCommit={rememberWidths} />{/if}
				{#if activeSupplement}
					{@const selected = activeSupplement}
					<div class="absolute inset-0 z-30 bg-white dark:bg-gray-900">
						{#key `${selected.item.id}:${selected.page}`}
							<LibrarySupplementPreview owner={supplementOwner} item={selected.item} page={selected.page} inline onClose={closeSupplement} />
						{/key}
					</div>
				{/if}
			</div>
			{#if conversationOpened}
				<aside style:display={panel === 'conversation' ? 'flex' : 'none'} class="reader-side-panel reader-conversation-panel min-h-0 overflow-hidden absolute inset-y-0 right-0 z-20 w-full flex-col border-l border-gray-100 bg-white dark:border-gray-850 dark:bg-gray-900 xl:relative xl:shrink-0">
					<PanelResizeHandle className="hidden xl:block" label={$i18n.t('Resize side panel')} value={Math.min(panelWidth, workspaceWidth * .65)} min={280} max={workspaceWidth * .65} defaultValue={400} direction={-1} deferResize onResize={width => panelWidth = width} onCommit={rememberWidths} />
					<div class="flex h-10 shrink-0 items-center justify-between px-4"><span class="text-sm font-medium">{$i18n.t('Q&A')}</span><button class="reader-action" aria-label={$i18n.t('Close')} on:click={() => panel = null}><X className="w-[16px] h-[16px]" /></button></div>
					<LibraryConversation bind:this={conversation} {paperId} title={paper.title} />
				</aside>
			{/if}
			{#if supplementsOpened}
				<aside class="reader-side-panel absolute inset-y-0 right-0 z-10 min-h-0 w-full flex-col overflow-hidden border-l border-gray-100 bg-white dark:border-gray-850 dark:bg-gray-900 lg:relative lg:shrink-0 {panel !== 'supplements' ? 'hidden' : activeSupplement ? 'hidden lg:flex' : 'flex'}">
					<PanelResizeHandle className="hidden lg:block" label={$i18n.t('Resize side panel')} value={Math.min(panelWidth, workspaceWidth * .65)} min={280} max={workspaceWidth * .65} defaultValue={400} direction={-1} deferResize onResize={width => panelWidth = width} onCommit={rememberWidths} />
					<div class="flex h-10 shrink-0 items-center justify-between px-4">
						<h2 class="text-sm font-medium">{$i18n.t(manageSupplements ? 'Manage supplementary materials' : 'Supplementary materials')}</h2>
						<button class="reader-action" aria-label={$i18n.t('Close')} on:click={() => panel = null}><X className="size-4" /></button>
					</div>
					{#if !manageSupplements}
						<div class="shrink-0 px-4 pb-2">
							<SegmentedControl>
								<button aria-pressed={supplementSection === 'files'} on:click={() => supplementSection = 'files'}>{$i18n.t('Supplementary files')}</button>
								<button aria-pressed={supplementSection === 'figures'} on:click={() => supplementSection = 'figures'}>{$i18n.t('Figures, tables and equations')}</button>
							</SegmentedControl>
						</div>
					{/if}
					<div class="reader-panel-scroll min-h-0 flex-1 overflow-y-auto overscroll-contain pb-12">
						<div class="p-4" class:hidden={!manageSupplements && supplementSection !== 'files'}>
							{#key supplementShare}
								<LibrarySupplements owner={supplementOwner} initial={initialSupplement} initialCounts={countsOf(supplementShare ? shareSummary?.(supplementShare) : paper.supplement_summary)}
									manage={manageSupplements} onPreview={previewSupplement} onChange={supplementChanges} />
							{/key}
						</div>
						{#if !manageSupplements && supplementSection === 'figures'}
							<LibraryMaterials {paperId} items={materials} loading={materialsLoading} failed={materialsError} onJump={locateSource} onStartGuide={supplementOf ? undefined : () => panel = 'guide'} />
						{/if}
					</div>
				</aside>
			{/if}
			{#if panel && panel !== 'conversation' && panel !== 'supplements'}
				<aside class="reader-side-panel min-h-0 overflow-hidden absolute inset-y-0 right-0 z-10 flex w-full flex-col border-l border-gray-100 bg-white dark:border-gray-850 dark:bg-gray-900 lg:relative lg:shrink-0">
					<PanelResizeHandle className="hidden lg:block" label={$i18n.t('Resize side panel')} value={Math.min(panelWidth, workspaceWidth * .65)} min={280} max={workspaceWidth * .65} defaultValue={400} direction={-1} deferResize onResize={width => panelWidth = width} onCommit={rememberWidths} />
					<div class="flex h-10 shrink-0 items-center justify-between px-4"><span class="text-sm font-medium">{$i18n.t(panel === 'graph' ? 'Graph' : panel === 'discussion' ? 'Group discussion' : panel === 'notes' ? 'Notes' : panel === 'search' ? 'Evidence' : panel === 'exports' ? 'Export PDF' : panel === 'guide' ? 'AI guide' : 'Translation settings')}</span><button class="reader-action" aria-label={$i18n.t('Close')} on:click={() => panel = null}><X className="w-[16px] h-[16px]" /></button></div>
					<div class="reader-panel-scroll min-h-0 flex-1 overflow-y-auto overscroll-contain" class:pb-12={panel !== 'guide'}>
						{#if panel === 'graph'}<LibraryGraph paperIds={[paperId]} revision={graphRevision} {indexRevision} {originGroup} onAsk={askText} />
						{:else if panel === 'discussion'}<LibraryDiscussion bind:items={discussions} bind:quote={discussionQuote} initialShareId={supplementShare} managerGroupIds={myGroups.filter(group => group.role === 'manager').map(group => group.id)} {currentPage} currentUserId={$user?.id ?? ''} onJump={jump} />
						{:else if panel === 'guide'}{#if replacedHint}<p class="mx-4 mt-4 rounded-xl bg-gray-50 p-3 text-xs leading-relaxed text-gray-600 dark:bg-gray-850 dark:text-gray-300">{$i18n.t('This is a new version of the PDF. Saved AI guide pages belong to the exact PDF file, so every page of the new version is read and billed again. Check the estimate before you start.')}</p>{/if}<LibraryGuide {paperId} {paper} bind:settings {jobs} onStarted={guideStarted} onJump={jump} retrying={retryingGuide} onRetry={retryGuide} />
						{:else if panel === 'settings'}
							<LibraryModelSettings {paperId} bind:value={settings} />
								{#if paper.parse_version && Array.isArray(paper.metadata?.pages) && paper.metadata.pages.some((page) => page.extraction === 'text_layer')}
									<div class="space-y-2 border-t border-gray-100 p-4 dark:border-gray-850"><p class="text-xs leading-relaxed text-gray-500">{$i18n.t('Refresh paragraph and table layout from the original PDF. Annotations and edited translations are kept; an edit whose paragraph text changes is listed for you to reapply.')}</p><button class="reader-primary bg-gray-100 text-xs dark:bg-gray-850" disabled={starting || activeJobs.length > 0 || translationDirty} on:click={refreshExtraction}>{$i18n.t('Refresh text extraction')}</button></div>
								{/if}
						{:else if panel === 'exports'}<LibraryPdfExports {paperId} title={paper.title} filename={paper.filename} jobs={jobs.filter(job => job.kind === 'render')} onTranslate={() => panel = 'guide'} busy={activeJobs.some((job) => job.kind === 'render')} revision={`${jobRevision}:${translationRevision}`} onStarted={refresh} />
						{:else if panel === 'notes'}
							{#if notesLoading}<div class="flex justify-center py-6"><Spinner className="size-4" /></div>{:else}<LibraryNotes {paperId} {initialNoteId} paperTitle={paper.title} bind:notes {annotations} bind:queue={noteQueue} bind:dirty={noteDirty} onSaved={(note) => { notes = [note, ...notes.filter((item) => item.id !== note.id)]; if (panel !== 'notes') noteDirty = false; }} />{/if}
							<section bind:this={annotationsSection} class="border-t border-gray-100 pt-3 dark:border-gray-850" aria-label={$i18n.t('Annotations')}>
								<h3 class="px-4 pb-2 text-xs font-medium text-gray-500">{$i18n.t('Annotations')}{#if annotations.length} · {annotations.length}{/if}</h3>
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
										<div class="flex items-start gap-2"><button class="min-w-0 flex-1 text-left" on:click={() => jump(annotation.page_index + 1)}><span class="flex items-center gap-2 text-xs text-gray-500"><span class="size-2 rounded-full" style:background={annotationColors.find(item => item.value === annotation.color)?.color}></span>{$i18n.t('Reading page {{number}}', { number: annotation.page_index + 1 })}{#if previousVersion(annotation)}<span class="rounded bg-gray-100 px-1.5 py-0.5 dark:bg-gray-850">{$i18n.t('From the previous version')}</span>{/if}</span><p class="mt-2 line-clamp-5 whitespace-pre-wrap text-sm">{annotation.anchor.quote}</p></button><button class="reader-action" disabled={savingAnnotation} aria-label={$i18n.t('Edit annotation')} on:click={() => editAnnotation(annotation)}><Pencil className="w-[14px] h-[14px]" /></button><button class="reader-action" disabled={savingAnnotation} aria-label={$i18n.t('Delete annotation')} on:click={() => removeHighlight(annotation)}><Trash2 className="w-[14px] h-[14px]" /></button></div>
										{#if annotation.content}<p class="mt-3 whitespace-pre-wrap text-sm text-gray-600 dark:text-gray-300">{annotation.content}</p>{/if}
									</div>
								{:else}{#if !annotationDraft}<p class="px-4 py-6 text-center text-xs text-gray-500">{$i18n.t('Select text to highlight, annotate or add to notes')}</p>{/if}{/each}
							</section>
						{:else}
							<form class="flex gap-2 p-4" on:submit|preventDefault={search}><input class="min-w-0 flex-1 rounded-xl bg-gray-50 px-3 py-2 text-sm outline-none dark:bg-gray-850" bind:value={query} placeholder={$i18n.t('Search this paper')} /><button disabled={searching || !query.trim()} aria-label={$i18n.t('Search')}><Search className="w-[16px] h-[16px]" /></button></form>
							{#each hits as hit (hit.source_id)}<button class="block w-full border-t border-gray-100 p-4 text-left dark:border-gray-850" on:click={() => jump(hit.page)}><span class="text-xs text-gray-500">{$i18n.t('Reading page {{number}}', { number: hit.page })}</span><p class="mt-2 text-sm">{hit.text}</p></button>{/each}
						{/if}
					</div>
				</aside>
			{/if}
		</div>
	</div>
{:else}<p class="p-6 text-sm text-red-500" role="alert">{error}</p>{/if}

<style>
	.reader-titlebar > :global(*) { flex-shrink: 0; }
	.reader-titlebar > span { flex-shrink: 1; }
	.reader-modebar { scrollbar-width: none; }
	.reader-modebar > :global(*) { flex-shrink: 0; white-space: nowrap; }
	.reader-panel-scroll { scroll-padding-block: 16px; }
	.reader-pages {
		grid-template-rows: minmax(0, 1fr);
		--reader-scroll-thumb: #858585;
		--reader-scroll-track: #ededed;
	}
	:global(.dark) .reader-pages {
		--reader-scroll-thumb: #787878;
		--reader-scroll-track: #252525;
	}
	.reader-pages :global(:is(.pdf-scrollport, .translation-scrollport)) {
		scrollbar-color: var(--reader-scroll-thumb) var(--reader-scroll-track);
		scrollbar-width: thin;
	}
	@supports selector(::-webkit-scrollbar) {
		/* Chromium uses native scrollbar parts when either standard property is non-auto. */
		.reader-pages :global(:is(.pdf-scrollport, .translation-scrollport)) {
			scrollbar-color: auto;
			scrollbar-width: auto;
		}
		.reader-pages :global(:is(.pdf-scrollport, .translation-scrollport)::-webkit-scrollbar-thumb) {
			background: var(--reader-scroll-thumb);
			border: 0;
		}
		.reader-pages :global(:is(.pdf-scrollport, .translation-scrollport)::-webkit-scrollbar-track),
		.reader-pages :global(:is(.pdf-scrollport, .translation-scrollport)::-webkit-scrollbar-corner) {
			background: var(--reader-scroll-track);
		}
		.reader-pages :global(:is(.pdf-scrollport, .translation-scrollport)::-webkit-scrollbar-button) {
			display: none;
			width: 0;
			height: 0;
		}
	}
	.reader-bilingual { grid-template-rows: auto minmax(0, 1fr); }
	@media (min-width: 1024px) {
		.reader-bilingual {
			--reader-pane-gap: 12px;
			--reader-divider-start: calc(var(--reader-source-share) - var(--reader-pane-gap) / 2);
			grid-template-rows: minmax(0, 1fr);
			grid-template-columns: minmax(0, var(--reader-divider-start)) minmax(0, 1fr);
			column-gap: var(--reader-pane-gap);
		}
		.reader-side-panel:not(.reader-conversation-panel) { width: min(65%, var(--reader-panel-width)); }
	}
	@media (min-width: 1280px) { .reader-conversation-panel { width: min(65%, var(--reader-panel-width)); } }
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
