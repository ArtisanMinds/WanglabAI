<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, onMount, onDestroy } from 'svelte';
	import { goto } from '$app/navigation';
	import { page as routePage } from '$app/stores';
	import { toast } from 'svelte-sonner';
	import PaperIcon from '$lib/components/icons/Document.svelte';
	import Plus from '$lib/components/icons/Plus.svelte';
	import Sparkles from '$lib/components/icons/Sparkles.svelte';
	import Download from '$lib/components/icons/ArrowDownTray.svelte';
	import ChevronLeft from '$lib/components/icons/ChevronLeft.svelte';
	import ChevronRight from '$lib/components/icons/ChevronRight.svelte';
	import X from '$lib/components/icons/XMark.svelte';
	import PaperGraph from '$lib/components/icons/PaperGraph.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import LibraryTagEditor from './LibraryTagEditor.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import Modal from '$lib/components/common/Modal.svelte';
	import Switch from '$lib/components/common/Switch.svelte';
	import Selector from '$lib/components/common/Selector.svelte';
	import FolderModal from '$lib/components/layout/Sidebar/Folders/FolderModal.svelte';
	import LibraryFolders from './LibraryFolders.svelte';
	import LibraryGraph from './LibraryGraph.svelte';
	import type LibraryGroup from './LibraryGroup.svelte';
	import LibraryShareDialog from './LibraryShareDialog.svelte';
	import LibraryTasks from './LibraryTasks.svelte';
	import LibraryActivity from './LibraryActivity.svelte';
	import type { LibraryWork } from '$lib/apis/library';
	import LibrarySupplementDialog from './LibrarySupplementDialog.svelte';
	import { summarize } from './LibrarySupplementBadge.svelte';
	import LibraryPaperTable from './LibraryPaperTable.svelte';
	import ColumnSettingsButton from '$lib/components/common/ColumnSettingsButton.svelte';
	import LibraryListToolbar from './LibraryListToolbar.svelte';
	import LibraryWorkspaceHeading from './LibraryWorkspaceHeading.svelte';
	import LibraryNoteOverview from './LibraryNoteOverview.svelte';
	import LibraryTimeline from './LibraryTimeline.svelte';
	import LibraryPaperInfoDialog from './LibraryPaperInfoDialog.svelte';
	import QueueList from '$lib/components/icons/QueueList.svelte';
	import LibraryIcon from '$lib/components/icons/ArchiveBox.svelte';
	import Folder from '$lib/components/icons/Folder.svelte';
	import Star from '$lib/components/icons/Star.svelte';
	import LibraryGuideStartDialog from './LibraryGuideStartDialog.svelte';
	import LibraryUploadGuideEstimate from './LibraryUploadGuideEstimate.svelte';
	import { folderTree } from '$lib/utils/folderTree';
	import { getFolders } from '$lib/apis/folders';
	import { folders as sharedFolders, user } from '$lib/stores';
	import { citationFormats, exportCitations, type LibraryGroup as ResearchGroup } from '$lib/apis/library';
	import type { LibraryGuideStart, LibraryUploadCitationRepair } from '$lib/apis/library';
	import { libraryPaperTags } from '$lib/utils/library';
	import { listPapers, uploadPaper, libraryArticleTypes, type LibraryArticleType, isLibraryDuplicate, libraryDuplicate, type LibraryGroupCopy, updatePaper, deletePaper, searchLibrary, listLibraryFolders, listLibraryTags, createLibraryFolder, updateLibraryFolder, deleteLibraryFolder, type LibraryPaper, type LibrarySearchHit, type LibraryFolder } from '$lib/apis/library';
	const i18n = getContext<Writable<I18n>>('i18n');
	export let active = true;
	export let notes = false;
	export let onPaperOpened: (id: string) => void = () => {};
	let changedInReader = false;
	export function markChanged() { changedInReader = true; }
	export function markPaperNotificationsRead(shareId?: string) { groupView?.markPaperNotificationsRead(shareId); }
	$: if (active && !notes && changedInReader) {
		changedInReader = false;
		if (groupId) void groupView?.refreshPapers();
		else if (catalogLoaded) { void Promise.all([refreshVisible(), loadTags()]).catch((reason) => { error = message(reason); }); }
	}
	let papers: LibraryPaper[] = [];
	let supplementPaper: LibraryPaper | null = null;
	let showSupplements = false;
	export function shareSupplementSummary(id: string) { return groupView?.supplementSummary(id); }
	let results: LibrarySearchHit[] = [];
	let query = '';
	let searching = false;
	let page = 1;
	let total = 0;
	let busy = true;
	let uploading = false;
	let selectedUploads: File[] = [];
	let uploadArticleType = '';
	let articleType: LibraryArticleType | '' = '';
	let articleTypes: LibraryArticleType[] = [];
	let confirmUploadSelection = false;
	let uploadAutoGuide = false;
	let uploadRepairQuote: LibraryUploadCitationRepair | undefined;
	let uploadPercent = 0;
	let uploadIndex = 0;
	let uploadTotal = 0;
	function uploadProgress(fraction: number) { uploadPercent = Math.round(fraction * 100); }
	let confirmUpload = false;
	let duplicateFilename = '';
	let duplicateOwn = true;
	let duplicateGroups: LibraryGroupCopy[] = [];
	let resolveDuplicateUpload: ((keep: boolean) => void) | undefined;
	function finishDuplicateUpload(keep: boolean) {
		resolveDuplicateUpload?.(keep);
		resolveDuplicateUpload = undefined;
	}
	let error = '';
	let input: HTMLInputElement;
	let controller: AbortController | null = null;
	let disposed = false;
	let deleting: LibraryPaper | null = null;
	let confirmDelete = false;
	let folders: LibraryFolder[] = [];
	let rootId = '';
	let storageRevision = 0;
	let folderId: string | null = null;
	let showFolderForm = false;
	let editingFolder: LibraryFolder | null = null;
	let newFolderParent: string | null = null;
	let deletingFolder: LibraryFolder | null = null;
	let confirmDeleteFolder = false;
	let mutating = false;
	let moving: { kind: 'paper' | 'folder'; id: string; name: string } | null = null;
	let showColumns = false;
	let showMove = false;
	let destination = '';
	let moveError = '';
	let dragged: { kind: 'paper' | 'folder'; id: string } | null = null;
	let dropTarget: string | null = null;
	let showGraph = false;
	let graphFolder = '@all';
	let graphPaperIds: string[] = [];
	let graphTags: string[] = [];
	let graphFavorite = false;
	let graphQuery = '';
	let graphArticleType: LibraryArticleType | '' = '';
	let tags: { name: string; count: number }[] = [];
	let selectedTags: string[] = [];
	let favoriteOnly = false;
	let infoPaper: LibraryPaper | null = null;
	let showInfo = false;
	let sort = 'added';
	let view: 'list' | 'timeline' = 'list';
	let days: {day: string; count: number}[] = [];
	let firstTimelinePage = 1;
	let lastTimelinePage = 1;
	$: totalByDay = new Map(days.map(item => [item.day, item.count]));
	function changeView(value: typeof view) {
		view = value;
		localStorage.setItem(`libraryView:${$user?.id ?? ''}`,value);
		void load(true);
	}
	async function seekDay(_day: string, offset: number) {
		const target = Math.floor(offset / 30) + 1;
		if (target >= firstTimelinePage && target <= lastTimelinePage && !busy) return;
		page = target;
		await load();
	}
	function loadNextDayPage() {
		if (busy || lastTimelinePage * 30 >= total) return;
		page = lastTimelinePage + 1;
		void load(false, true);
	}
	let selected = new Set<string>();
	let exportFormat: (typeof citationFormats)[number] = 'bibtex';
	let bulkBusy = '';
	const formatLabels: Record<string, string> = { bibtex: 'BibTeX', ris: 'RIS', csljson: 'CSL JSON', gbt7714: 'GB/T 7714', apa: 'APA' };
	let tagRequest = 0;
	export let researchGroups: ResearchGroup[] = [];
	export let loadGroups: () => Promise<void>;
	let groupId: string | null = null;
	let groupView: LibraryGroup | undefined;
	let groupTab: 'papers' | 'overview' | 'members' | 'terms' | 'requests' = 'papers';
	let groupTags: string[] = [];
	let groupSharers: string[] = [];
	let groupTagOptions: { name: string; count: number }[] = [];
	let groupPeople: { user_id: string; name: string; count: number }[] = [];
	let activeTasks = 0;
	async function updateActivity(jobs: LibraryWork, changed: boolean, tasks: number) {
		activeTasks = tasks;
		if (notes) { if (changed) changedInReader = true; return; }
		papers = papers.map(paper => paper.translation ? { ...paper, translation: { ...paper.translation, active_job: jobs[paper.id] ?? null } } : paper);
		if (changed && !busy && !groupId && !disposed) await refreshVisible();
	}
	async function refreshVisible() {
		if (view !== 'timeline') { await load(); return; }
		const previous = controller;
		const pages = [];
		for (let current = firstTimelinePage; current <= lastTimelinePage; current++) {
			if (controller !== previous || notes || groupId || disposed) return;
			const response = await listPapers(localStorage.token, query, current, previous?.signal, folderId,
				{tags:selectedTags, ...(articleType ? {article_type:articleType} : {}), ...(favoriteOnly ? {favorite:true} : {}), timeline:true, sort:sort.startsWith('added') ? sort : 'added'});
			if (controller !== previous || notes || groupId || disposed) return;
			pages.push(...response.items);
			total = response.total; articleTypes = response.article_types ?? []; days = response.days ?? [];
		}
		papers = pages;
	}
	let activity: LibraryActivity | undefined;
	let sharing: LibraryPaper | null = null;
	let showShare = false;
	function paperShared(groupId: string) {
		if (sharing) papers = papers.map((paper) => paper.document_id === sharing?.document_id
			? { ...paper, shared_group_ids: [...new Set([...(paper.shared_group_ids ?? []), groupId])] }
			: paper);
		void loadGroups();
	}
	let showTasks = false;
	let tagging: LibraryPaper | null = null;
	let showTags = false;
	let savingTags = false;
	$: if (active) applyLocation($routePage.url);
	function applyLocation(url: URL) {
		const next = url.searchParams.get('group');
		if (next !== groupId) {
			if (groupId && !next && catalogLoaded) changedInReader = true;
			groupTags = []; groupSharers = []; groupTagOptions = []; groupPeople = [];
			groupId = next;
		}
		const requested = url.searchParams.get('tab');
		groupTab = requested === 'overview' || requested === 'members' || requested === 'terms' || requested === 'requests'
			? requested : 'papers';
	}
	$: graphScope = { folder_id: graphFolder === '@all' ? null : graphFolder, tags: graphTags, ...(graphFavorite ? { favorite: true } : {}), ...(graphQuery ? { query: graphQuery } : {}), ...(graphArticleType ? {article_type: graphArticleType} : {}) };
	$: graphBookshelves = [{ value: '@all', label: $i18n.t('All papers') }, ...rows.map((row) => ({ value: row.folder.id, label: row.path.join(' / ') }))];
	function openGraph() {
		graphFolder = folderId ?? '@all'; graphPaperIds = [...selected]; graphTags = [...selectedTags];
		graphFavorite = favoriteOnly; graphQuery = query.trim(); graphArticleType = articleType; showGraph = true;
	}
	function openTags(paper: LibraryPaper) { tagging = { ...paper, tags: libraryPaperTags(paper) }; showTags = true; }
	function selectGroup(id: string | null) {
		void goto('/library' + (id ? '?' + new URLSearchParams({ group: id }) : ''), { keepFocus: true, noScroll: true });
	}
	function selectGroupTab(tab: typeof groupTab) {
		if (notes && groupId) {
			const params = new URLSearchParams({ group: groupId });
			if (tab !== 'papers') params.set('tab', tab);
			void goto(`/library?${params}`, { noScroll: true });
		} else groupTab = tab;
	}
	async function setTags(next: string[]) {
		if (!tagging || savingTags) return;
		savingTags = true;
		try { const updated = await updatePaper(localStorage.token, tagging.id, { tags: [...new Set(next)] }); tagging = updated; paperSaved(updated); }
		catch (reason) { toast.error(message(reason)); }
		finally { savingTags = false; }
	}
	let guideIds: string[] = [];
	let showGuideStart = false;
	function startGuide(ids: string[]) { guideIds = ids; showGuideStart = true; }
	function guideStarted() {
		toast.success($i18n.t('AI guide requested for {{count}} papers', { count: guideIds.length }));
		activity?.refreshNow();
	}
	$: canShare = researchGroups.some((group) => group.can_share === true);
	$: rows = folderTree(folders.map((folder) => folder.is_default ? { ...folder, name: $i18n.t('Default bookshelf') } : folder), $i18n.language);
	$: currentFolder = rows.find((row) => row.folder.id === folderId);
	$: destinations = rows.filter((row) => moving?.kind !== 'folder' || (row.folder.id !== moving.id && !row.ancestors.includes(moving.id)))
		.map((row) => ({ value: row.folder.id, label: row.path.join(' / ') }));
	async function loadFolders(syncSidebar = false) {
		const result = await listLibraryFolders(localStorage.token);
		if (disposed) return;
		// Storage loads beside the first folder list; later reloads follow uploads, moves and deletions.
		if (rootId) storageRevision++;
		folders = result.items; rootId = result.root_id;
		if (folderId && !folders.some((folder) => folder.id === folderId)) folderId = null;
		if (syncSidebar) sharedFolders.set(await getFolders(localStorage.token));
	}
	async function loadTags() {
		const generation = ++tagRequest;
		const response = await listLibraryTags(localStorage.token, folderId);
		if (!disposed && generation === tagRequest) tags = response.items;
	}
	function selectFolder(id: string | null) {
		if (catalogLoaded && !error && !notes && !groupId && !favoriteOnly && id === folderId) return;
		folderId = id; favoriteOnly = false;
		if (notes || groupId) { catalogLoaded = false; changedInReader = false; page = 1; selected = new Set(); selectGroup(null); return; }
		void load(true); void loadTags().catch((reason) => toast.error(message(reason)));
	}
	function selectTag(tag: string) { selectTags(selectedTags.includes(tag) ? selectedTags.filter((name) => name !== tag) : [...selectedTags, tag]); }
	function selectTags(next: string[]) {
		selectedTags = next;
		if (notes || groupId) { catalogLoaded = false; changedInReader = false; page = 1; selected = new Set(); selectGroup(null); return; }
		void load(true);
	}
	function showFavorites() {
		if (catalogLoaded && !error && !notes && !groupId && favoriteOnly) return;
		favoriteOnly = true; folderId = null;
		if (notes || groupId) { catalogLoaded = false; changedInReader = false; page = 1; selected = new Set(); selectGroup(null); return; }
		void load(true); void loadTags().catch((reason) => toast.error(message(reason)));
	}
	function setSort(value: string) { sort = value; localStorage.setItem(`librarySort:${$user?.id ?? ''}`, value); void load(true); }
	function editPaper(paper: LibraryPaper) { infoPaper = paper; showInfo = true; }
	function paperSaved(paper: LibraryPaper) {
		papers = papers.map((item) => item.id === paper.id ? { ...item, ...paper, translation: item.translation } : item);
		void loadTags();
		if (selectedTags.length || favoriteOnly || query.trim()) void load(true);
	}
	async function bulk(name: string, work: (ids: string[]) => Promise<void>) {
		if (bulkBusy || !selected.size) return;
		bulkBusy = name;
		try { await work([...selected]); } catch (reason) { toast.error(message(reason)); } finally { bulkBusy = ''; }
	}
	const bulkGuide = () => { if (selected.size) startGuide([...selected]); };
	const bulkExport = () => bulk('export', async (ids) => {
		const { blob, name } = await exportCitations(localStorage.token, ids, exportFormat);
		const url = URL.createObjectURL(blob); const anchor = document.createElement('a');
		anchor.href = url; anchor.download = name; anchor.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
	});
	function createFolder(parentId: string | null = null) { editingFolder = null; newFolderParent = parentId ?? folderId ?? rootId; showFolderForm = true; }
	async function saveFolder(form: { name: string; parent_id?: string | null }) {
		const folder = editingFolder ? await updateLibraryFolder(localStorage.token, editingFolder.id, { name: form.name })
			: await createLibraryFolder(localStorage.token, form.name, form.parent_id ?? newFolderParent ?? rootId);
		await loadFolders(true); selectFolder(folder.id); return folder;
	}
	function folderAction(folder: LibraryFolder, action: string) {
		if (action === 'open') selectFolder(folder.id);
		else if (action === 'create') createFolder(folder.id);
		else if (action === 'rename') { editingFolder = folder; showFolderForm = true; }
		else if (action === 'move') openMove({ kind: 'folder', id: folder.id, name: folder.name });
		else if (action === 'delete') { deletingFolder = folder; confirmDeleteFolder = true; }
	}
	function paperAction(paper: LibraryPaper, action: string) {
		if (action === 'open') void goto(`/library/papers/${encodeURIComponent(paper.id)}`);
		else if (action === 'guide') startGuide([paper.id]);
		else if (action === 'supplements') { supplementPaper = paper; showSupplements = true; }
		else if (action === 'info') editPaper(paper);
		else if (action === 'tags') void openTags(paper);
		else if (action === 'share') { sharing = paper; showShare = true; }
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
			await loadFolders(true); await Promise.all([load(), loadTags()]); showMove = false;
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
		try {
			const parent = deletingFolder.parent_id;
			await deleteLibraryFolder(localStorage.token, deletingFolder.id);
			if (folderId === deletingFolder.id) folderId = parent && parent !== rootId ? parent : null;
			await loadFolders(true); await Promise.all([load(), loadTags()]);
		}
		catch (reason) { toast.error($i18n.t(reason instanceof Error ? reason.message : String(reason))); }
		finally { deletingFolder = null; mutating = false; }
	}
	async function load(reset = false, append = false) {
		if (reset) { page = 1; selected = new Set(); }
		controller?.abort(); const request = new AbortController(); controller = request;
		busy = true; error = '';
		try {
			const scope = { folder_id: folderId, tags: selectedTags, ...(articleType ? { article_type: articleType } : {}), ...(favoriteOnly ? { favorite: true } : {}) };
			// One search box: matching papers first, then passages found by keywords and meaning.
			results = [];
			if (view === 'list' && query.trim() && page === 1) {
				searching = true;
				searchLibrary(localStorage.token, query, [], request.signal, scope)
					.then((response) => { if (controller === request) results = response.items; })
					.catch(() => {})
					.finally(() => { if (controller === request) searching = false; });
			} else searching = false;
			const timeline = view === 'timeline';
			const response = await listPapers(localStorage.token, query, page, request.signal, folderId, { ...scope, timeline, sort: timeline && !sort.startsWith('added') ? 'added' : sort });
			if (controller === request && !disposed) {
				if (append) {
					const existing = new Set(papers.map(paper => paper.id));
					papers = [...papers, ...response.items.filter(paper => !existing.has(paper.id))];
				} else papers = response.items;
				if (!append) firstTimelinePage = page;
				total = response.total; articleTypes = response.article_types ?? []; days = response.days ?? []; lastTimelinePage = page;
			}
		} catch (reason) {
			if (!request.signal.aborted) error = reason instanceof Error ? reason.message : String(reason);
		} finally { if (!request.signal.aborted && !disposed) busy = false; }
	}
	function chooseUploads() {
		if (!input.files?.length || uploading) return;
		selectedUploads = Array.from(input.files);
		input.value = '';
		uploadAutoGuide = false; uploadArticleType = '';
		confirmUploadSelection = true;
	}
	async function upload(selectedFiles: File[], autoGuide: boolean, repairQuote?: LibraryUploadCitationRepair) {
		if (!selectedFiles.length || uploading) return;
		selectedUploads = [];
		const targetFolder = folderId ?? rootId;
		const token = localStorage.token;
		const selectedArticleType = uploadArticleType;
		uploading = true;
		uploadIndex = 0; uploadTotal = selectedFiles.length;
		let added = 0;
		try {
			for (const file of selectedFiles) {
				uploadIndex++; uploadPercent = 0;
				if (disposed) break;
				try {
					let result: LibraryGuideStart;
					try {
						result = await uploadPaper(token, file, targetFolder, 'confirm', uploadProgress, autoGuide, repairQuote, selectedArticleType);
					} catch (reason) {
						if (!isLibraryDuplicate(reason)) throw reason;
						if (disposed) break;
						duplicateFilename = file.name;
						({ own: duplicateOwn, groups: duplicateGroups } = libraryDuplicate(reason));
						confirmUpload = true;
						const keep = await new Promise<boolean>((resolve) => { resolveDuplicateUpload = resolve; });
						if (!keep || disposed) continue;
						uploadPercent = 0;
						result = await uploadPaper(token, file, targetFolder, 'add', uploadProgress, autoGuide, repairQuote, selectedArticleType);
					}
					added++;
					if (result.guide === 'skipped' && !disposed) {
						const notice = result.guide_reason === 'no_model'
							? 'Added. AI guide not started: choose an AI guide model in Library settings.'
							: 'Added. AI guide not started: your balance is below the estimate.';
						toast.info(`${file.name} · ${$i18n.t(notice)}`);
					}
				} catch (reason) {
					if (!disposed) toast.error(message(reason));
				}
			}
		} finally { uploading = false; if (input) input.value = ''; }
		if (disposed) return;
		if (added) toast.success($i18n.t('Uploaded {{count}} papers', { count: added }));
		if (added) { activity?.refreshNow(); await loadFolders(); await Promise.all([load(true), loadTags()]); }
	}
	async function favorite(paper: LibraryPaper) {
		try {
			const updated = await updatePaper(localStorage.token, paper.id, { favorite: !paper.favorite });
			if (favoriteOnly) await load();
			else papers = papers.map((item) => item.id === paper.id ? { ...item, ...updated, translation: item.translation } : item);
		} catch (reason) { toast.error(String(reason)); }
	}
	async function remove() {
		if (!deleting) return;
		try { await deletePaper(localStorage.token, deleting.id); await loadFolders(); await Promise.all([load(), loadTags()]); }
		catch (reason) { toast.error(reason instanceof Error ? reason.message : String(reason)); }
		finally { deleting = null; }
	}
	$: if (!active) { showSupplements = false; showGraph = false; showInfo = false; showTasks = false; showShare = false; }
	let mounted = false;
	let personalLoaded = false;
	let catalogLoaded = false;
	$: if (groupId) personalLoaded = false;
	$: if (mounted && active && !groupId && !personalLoaded) {
		personalLoaded = true;
		void loadFolders().catch((reason) => { error = message(reason); });
	}
	$: if (mounted && active && !notes && !groupId && !catalogLoaded) {
		catalogLoaded = true;
		void Promise.all([load(), loadTags()]).catch((reason) => { error = message(reason); });
	}
	onMount(() => {
		view = localStorage.getItem(`libraryView:${$user?.id ?? ''}`) === 'timeline' ? 'timeline' : 'list';
		const savedSort = localStorage.getItem(`librarySort:${$user?.id ?? ''}`);
		if (savedSort && /^(added|title|year|journal|impact)(:(asc|desc))?$/.test(savedSort)) sort = savedSort;
		mounted = true;
	});
	const message = (reason: unknown) => $i18n.t(reason instanceof Error ? reason.message : String(reason));
	onDestroy(() => { disposed = true; controller?.abort(); finishDuplicateUpload(false); });
</script>

{#if active && !groupId}<LibraryActivity bind:this={activity} update={updateActivity} />{/if}

<style>
	.catalog-pane { container-type: inline-size; scrollbar-gutter: stable; }
</style>

<ConfirmDialog bind:show={confirmDelete} title={$i18n.t('Remove paper')} message={$i18n.t('Remove this paper and its saved notes from your library?')} confirmLabel={$i18n.t('Delete')} onConfirm={remove} />
<ConfirmDialog bind:show={confirmUploadSelection} title={$i18n.t('Upload PDF')} confirmLabel={$i18n.t('Upload')}
	onConfirm={() => upload(selectedUploads, uploadAutoGuide, uploadRepairQuote)} on:cancel={() => selectedUploads = []}>
	<div class="space-y-3 text-sm">
		<div class="space-y-2"><span class="text-xs text-gray-500">{$i18n.t('Article type')}</span><Selector bind:value={uploadArticleType} searchEnabled={false} items={[{value:'',label:$i18n.t('Detect automatically')}, ...Object.entries(libraryArticleTypes).map(([value,label]) => ({value,label}))]} ariaLabel={$i18n.t('Article type')} /></div>
		<div class="flex items-center justify-between gap-3 text-xs"><span id="bookshelf-auto-guide-label">{$i18n.t('AI guide after the PDF is read')}</span><Switch bind:state={uploadAutoGuide} ariaLabelledbyId="bookshelf-auto-guide-label" /></div>
		<LibraryUploadGuideEstimate files={selectedUploads} enabled={uploadAutoGuide} listFiles bind:repairQuote={uploadRepairQuote} />
	</div>
</ConfirmDialog>
<ConfirmDialog bind:show={confirmUpload} title={$i18n.t(duplicateOwn ? 'Already in your library' : 'Already in a research group')} cancelLabel={$i18n.t('Skip')} confirmLabel={$i18n.t('Upload anyway')} onConfirm={() => finishDuplicateUpload(true)} on:cancel={() => finishDuplicateUpload(false)}>
	<div class="space-y-2 text-sm">
		<p class="break-words text-gray-500">{duplicateFilename}</p>
		{#if duplicateOwn && duplicateGroups.length}<p class="text-gray-600 dark:text-gray-300">{$i18n.t('This PDF is already in your library.')}</p>{/if}
		{#each duplicateGroups as copy (copy.share_id)}
			<button type="button" class="flex w-full items-center gap-2 rounded-lg bg-gray-50 px-3 py-2 text-left hover:bg-gray-100 dark:bg-gray-850 dark:hover:bg-gray-800" on:click={() => { finishDuplicateUpload(false); confirmUpload = false; selectGroup(copy.group_id); }}>
				<span class="min-w-0 flex-1"><span class="block truncate">{copy.group_name} · {$i18n.t(copy.collection === 'output' ? 'Group papers' : 'Shared papers')}</span>
				<span class="block truncate text-xs text-gray-500">{copy.sharer_name === null ? $i18n.t('Group papers') : $i18n.t('Shared by {{name}}', { name: copy.sharer_name })}</span></span>
				<span class="shrink-0 text-xs text-blue-600 dark:text-blue-400">{$i18n.t('View')}</span>
			</button>
		{/each}
	</div>
</ConfirmDialog>
{#if supplementPaper}
	{@const id = supplementPaper.id}
	<LibrarySupplementDialog bind:show={showSupplements} owner={{paperId: id}} title={supplementPaper.title}
		summary={papers.find(paper => paper.id === id)?.supplement_summary} onChange={(items) => { papers = papers.map(paper => paper.id === id ? { ...paper, supplement_summary: summarize(items) } : paper); }} />
{/if}
<Modal bind:show={showGuideStart} size="sm">{#if showGuideStart}<LibraryGuideStartDialog paperIds={guideIds} subtitle={guideIds.length === 1 ? papers.find((paper) => paper.id === guideIds[0])?.title ?? '' : $i18n.t('{{count}} papers', { count: guideIds.length })} onClose={() => showGuideStart = false} onStarted={guideStarted} />{/if}</Modal>
<Modal bind:show={showGraph} size="xl"><div class="flex h-[min(86dvh,820px)] flex-col"><div class="flex shrink-0 items-center justify-between border-b border-gray-100 px-4 py-3 dark:border-gray-850"><h2 class="text-sm font-medium">{$i18n.t('Graph')}</h2><button class="rounded-lg p-1" aria-label={$i18n.t('Close')} on:click={() => showGraph = false}><X className="size-4" /></button></div><div class="flex shrink-0 flex-wrap items-center gap-2 px-4 pt-3 text-xs"><div class="w-64"><Selector bind:value={graphFolder} items={graphBookshelves} ariaLabel={$i18n.t('Bookshelf scope')} placeholder={$i18n.t('All papers')} searchPlaceholder={$i18n.t('Search bookshelves')} /></div>{#if graphPaperIds.length}<span class="text-gray-500">{$i18n.t('{{count}} selected', { count: graphPaperIds.length })}</span>{/if}{#if graphFavorite}<span class="text-gray-500">{$i18n.t('Favorites')}</span>{/if}{#each graphTags as tag}<span class="rounded-md bg-gray-100 px-2 py-1 dark:bg-gray-850">{tag}</span>{/each}{#if graphQuery}<span class="text-gray-500">{graphQuery}</span>{/if}</div><div class="min-h-0 overflow-y-auto">{#if showGraph}<LibraryGraph paperIds={graphPaperIds} scope={graphScope} allow3d />{/if}</div></div></Modal>

{#if showShare}<LibraryShareDialog bind:show={showShare} groups={researchGroups.filter((group) => group.can_share)} paper={sharing} onClose={() => showShare = false} onShared={paperShared} />{/if}
<Modal bind:show={showTasks} size="md"><div class="flex h-[min(70dvh,560px)] flex-col"><div class="flex shrink-0 items-center justify-between border-b border-gray-100 px-4 py-3 dark:border-gray-850"><h2 class="text-sm font-medium">{$i18n.t('Tasks')}</h2><button class="rounded-lg p-1" aria-label={$i18n.t('Close')} on:click={() => showTasks = false}><X className="size-4" /></button></div><div class="min-h-0 flex-1 overflow-y-auto [scrollbar-gutter:stable]">{#if showTasks}<LibraryTasks />{/if}</div></div></Modal>
<ConfirmDialog bind:show={confirmDeleteFolder} title={$i18n.t('Delete folder?')} message={$i18n.t('Delete "{{name}}"? Its papers and conversations move to the parent folder.', { name: deletingFolder?.name ?? '' })} confirmLabel={$i18n.t('Delete')} onConfirm={removeFolder} />
<FolderModal bind:show={showFolderForm} edit={Boolean(editingFolder)} folderId={editingFolder?.id ?? null} parentId={newFolderParent ?? folderId ?? rootId} availableFolders={folders} {rootId} onSubmit={saveFolder} createLabel="New bookshelf" editLabel="Rename bookshelf" />
<LibraryPaperInfoDialog bind:show={showInfo} paperId={infoPaper?.id ?? ''} onSaved={paperSaved} />
<Modal bind:show={showTags} size="sm">
	<div class="space-y-4 p-5 text-sm">
		<div class="flex items-center justify-between gap-3"><h2 class="text-base font-medium">{$i18n.t('Tags')}</h2><button type="button" class="rounded-lg p-1" aria-label={$i18n.t('Close')} on:click={() => showTags = false}><X className="size-4" /></button></div>
		{#if tagging}
			<p class="truncate text-gray-500" title={tagging.title}>{tagging.title}</p>
			<LibraryTagEditor values={tagging.tags} options={tags} disabled={savingTags} onChange={setTags} />
		{/if}
	</div>
</Modal>
<Modal bind:show={showMove} size="sm">
	<form class="space-y-4 p-5 text-sm" on:submit|preventDefault={submitMove}>
		<div class="flex items-center justify-between gap-3"><h2 class="text-base font-medium">{$i18n.t('Move to bookshelf')}</h2><button type="button" class="rounded-lg p-1" disabled={mutating} aria-label={$i18n.t('Close')} on:click={() => showMove = false}><X  className="size-4" /></button></div>
		<p class="truncate text-gray-500">{moving?.name}</p>
		<Selector bind:value={destination} items={destinations} ariaLabel={$i18n.t('Destination bookshelf')} placeholder={$i18n.t('Choose folder')} searchPlaceholder={$i18n.t('Search bookshelves')} />
		{#if moveError}<p class="text-xs text-red-500" role="alert">{moveError}</p>{/if}
		<div class="flex justify-end gap-2"><button type="button" class="rounded-lg px-3 py-2 hover:bg-gray-100 dark:hover:bg-gray-850" disabled={mutating} on:click={() => showMove = false}>{$i18n.t('Cancel')}</button><button type="submit" class="rounded-lg bg-gray-900 px-3 py-2 text-white disabled:opacity-50 dark:bg-white dark:text-gray-900" disabled={mutating || !destination}>{$i18n.t('Move')}</button></div>
	</form>
</Modal>
<div class="flex h-full min-h-0">
	<LibraryFolders {active} {folders} foldersLoaded={Boolean(rootId)} {storageRevision} {favoriteOnly} onFavorite={showFavorites} {tags} {selectedTags} onTags={selectTags} {activeTasks} onTasks={() => showTasks = true}
		{researchGroups} selectedGroup={groupId} {groupTab} {notes} onGroupTab={selectGroupTab}
		groupTags={groupTagOptions} groupSelectedTags={groupTags} {groupPeople} {groupSharers} onGroupFilter={(next) => groupView?.filter(next)} selected={folderId} busy={mutating || uploading} bind:dropTarget dragging={Boolean(dragged)} onSelect={selectFolder} onCreate={() => createFolder(rootId)} onAction={folderAction} onDragStart={(event, folder) => dragStart(event, { kind: 'folder', id: folder.id })} onDragEnd={() => { dragged = null; dropTarget = null; }} onDrop={drop} />
	{#if notes}
		{#key groupId}<LibraryNoteOverview group={groupId ?? ''} groupName={researchGroups.find((group) => group.id === groupId)?.name} />{/key}
	{:else if groupId}
	<div class="flex min-h-0 min-w-0 flex-1 flex-col">{#key groupId}{#await import('./LibraryGroup.svelte')}<div class="flex justify-center py-12"><Spinner /></div>{:then groupModule}<svelte:component this={groupModule.default} bind:this={groupView} {groupId} {active} groups={researchGroups} currentUserId={$user?.id ?? ''} onChanged={loadGroups} {onPaperOpened} sidebar
			bind:tab={groupTab} bind:selectedTags={groupTags} bind:sharers={groupSharers} bind:tagOptions={groupTagOptions} bind:sharerOptions={groupPeople} />{:catch reason}<p role="alert">{message(reason)}</p>{/await}{/key}</div>
	{:else}
	<div class="catalog-main flex min-h-0 min-w-0 flex-1 flex-col">
	<input bind:this={input} type="file" class="hidden" accept="application/pdf,.pdf" multiple on:change={chooseUploads} />
	<LibraryListToolbar bind:query placeholder={$i18n.t('Search titles, authors, journals, keywords and full text')}
		{tags} {selectedTags} tagLabel="Personal tags" sidebarTags={true} sortLabel={$i18n.t('Added')} ascending={sort === 'added:asc'} compactSort={true} {view} {total}
		onSearch={(value) => { query = value; void load(true); }} onTags={selectTags} onSort={() => setSort(sort === 'added:asc' ? 'added' : 'added:asc')} onView={changeView}>
		<svelte:fragment slot="heading">
			<LibraryWorkspaceHeading title={favoriteOnly ? $i18n.t('Favorites') : currentFolder?.folder.name ?? $i18n.t('All papers')}
				titleTooltip={currentFolder?.path.join(' / ')} subtitle={!favoriteOnly && currentFolder && currentFolder.path.length > 1 ? currentFolder.path.slice(0, -1).join(' / ') : $i18n.t('My library')}>
				<svelte:fragment slot="icon">{#if favoriteOnly}<Star className="size-[18px] text-amber-500" />{:else if currentFolder && !currentFolder.folder.is_default}<Folder className="size-[18px]" />{:else}<LibraryIcon className="size-[18px]" />{/if}</svelte:fragment>
			</LibraryWorkspaceHeading>
		</svelte:fragment>
		<svelte:fragment slot="actions">
			<Tooltip content={$i18n.t('Tasks')}><button on:click={() => showTasks = true} aria-label={$i18n.t('Tasks')} class="rounded-xl p-2 text-sm hover:bg-gray-100 dark:hover:bg-gray-850"><QueueList className="size-4" /></button></Tooltip>
			<Tooltip content={$i18n.t('Graph')}><button aria-label={$i18n.t('Graph')} on:click={openGraph} class="library-action hover:bg-gray-100 dark:hover:bg-gray-850"><PaperGraph className="size-3.5" /><span class="hidden md:inline">{$i18n.t('Graph')}</span></button></Tooltip>
			<button disabled={uploading} on:click={() => input.click()} aria-label={$i18n.t('Upload PDF')} class="library-action bg-black text-white dark:bg-white dark:text-black disabled:opacity-50">
				{#if uploading}<Spinner className="size-3.5" /><span class="tabular-nums">{uploadIndex}/{uploadTotal} · {uploadPercent < 100 ? uploadPercent + '%' : $i18n.t('Saving...')}</span>{:else}<Plus className="size-3.5" strokeWidth="2" /><span class="hidden md:inline">{$i18n.t('Upload PDF')}</span>{/if}
			</button>
		</svelte:fragment>
		<svelte:fragment slot="filters"><div class="w-36"><Selector bind:value={articleType} items={[{value:'',label:$i18n.t('All article types')}, ...Object.entries(libraryArticleTypes).filter(([value]) => articleTypes.includes(value as LibraryArticleType) || value === articleType).map(([value,label]) => ({value,label}))]} searchEnabled={false} triggerClassName="!h-7 !rounded-lg !px-2.5 !py-0 [&>*]:!text-xs" onSelect={() => load(true)} ariaLabel={$i18n.t('Article type')} /></div></svelte:fragment>
		<svelte:fragment slot="settings">{#if view === 'list' && papers.length}<ColumnSettingsButton on:open={() => showColumns = true} />{/if}</svelte:fragment>
	</LibraryListToolbar>
	{#if selected.size}
		<div class="mx-4 mb-2 flex shrink-0 flex-wrap items-center gap-1 rounded-xl bg-gray-50 px-2 py-1.5 text-xs dark:bg-gray-850 md:mx-6" role="toolbar" aria-label={$i18n.t('Selected papers')}>
			<span class="px-1 tabular-nums text-gray-500">{$i18n.t('{{count}} selected', { count: selected.size })}</span>
			<button class="flex items-center gap-1 rounded-lg px-2 py-1 hover:bg-gray-100 disabled:opacity-50 dark:hover:bg-gray-800" disabled={Boolean(bulkBusy)} on:click={bulkGuide}><Sparkles className="size-3.5" />{$i18n.t('AI guide')}</button>
			<div class="ml-auto flex items-center gap-1"><div class="w-32"><Selector bind:value={exportFormat} searchEnabled={false} items={citationFormats.map((value) => ({ value, label: formatLabels[value] }))} ariaLabel={$i18n.t('Citation format')} /></div>
				<button class="flex shrink-0 items-center gap-1 whitespace-nowrap rounded-lg px-2 py-1 hover:bg-gray-100 disabled:opacity-50 dark:hover:bg-gray-800" disabled={Boolean(bulkBusy)} on:click={bulkExport}>{#if bulkBusy === 'export'}<Spinner className="size-3" />{:else}<Download className="size-3.5" />{/if}{$i18n.t('Export citations')}</button>
				<button class="rounded-lg p-1 hover:bg-gray-100 dark:hover:bg-gray-800" aria-label={$i18n.t('Clear selection')} on:click={() => selected = new Set()}><X className="size-3.5" /></button></div>
		</div>
	{/if}
	<div class="catalog-pane min-h-0 flex-1 px-4 md:px-6" class:overflow-auto={view === 'list'} aria-busy={busy}>
		{#if error}<p class="py-3 text-sm text-red-500" role="alert">{error}</p>{/if}
		{#if busy && !papers.length}<div class="flex justify-center py-12"><Spinner /></div>
		{:else}
			{#if papers.length && view === 'timeline'}
				<LibraryTimeline {days} onSeek={seekDay} onLoadMore={loadNextDayPage} canLoadMore={!error && lastTimelinePage * 30 < total} {busy}>
						<LibraryPaperTable {papers} timeline={true} counts={totalByDay} bind:selected {sort} {canShare} showShare={researchGroups.length > 0} busy={mutating} onSort={setSort} onTag={selectTag}
							onFavorite={favorite} onAction={paperAction} onDragStart={(e,p) => dragStart(e,{kind:'paper',id:p.id})} onDragEnd={() => {dragged=null;dropTarget=null;}} />
				</LibraryTimeline>
			{:else if papers.length}
				<div role="table" aria-label={$i18n.t('Papers')} class="transition-opacity {busy ? 'pointer-events-none opacity-60' : ''}"><LibraryPaperTable {papers} bind:selected bind:showColumns {sort} {canShare} showShare={researchGroups.length > 0} busy={mutating} onSort={setSort} onTag={selectTag}
					onFavorite={favorite} onAction={paperAction}
					onDragStart={(event, paper) => dragStart(event, { kind: 'paper', id: paper.id })} onDragEnd={() => { dragged = null; dropTarget = null; }} /></div>
			{:else if !query.trim() || (!searching && !results.length)}<div class="flex flex-col items-center gap-3 py-16 text-gray-500"><PaperIcon className="size-8" /><p class="text-sm">{$i18n.t(query || selectedTags.length || favoriteOnly || articleType ? 'No results found' : 'Upload a PDF to start reading')}</p></div>{/if}
			{#if view === 'list' && query.trim() && (searching || results.length)}
				<section class="mt-5" aria-label={$i18n.t('Full text')}>
					<h3 class="mb-2 flex items-center gap-2 text-xs font-medium text-gray-500">{$i18n.t('Full text')}{#if searching}<Spinner className="size-3" />{/if}</h3>
					{#each results as hit (hit.source_id)}
						<a href={`/library/papers/${encodeURIComponent(hit.paper_id)}?page=${hit.page}`} class="mb-2 block rounded-xl border border-gray-100 px-4 py-3 hover:bg-gray-50 dark:border-gray-850 dark:hover:bg-gray-850">
							<div class="flex gap-2 text-sm font-medium"><span class="truncate">{hit.title}</span><span class="ml-auto shrink-0 text-xs text-gray-500">{$i18n.t('Page')} {hit.page}</span></div>
							<p class="mt-1.5 line-clamp-3 whitespace-pre-wrap text-sm text-gray-600 dark:text-gray-300">{hit.text}</p>
						</a>
					{/each}
				</section>
			{/if}
		{/if}
	</div>
	{#if view === 'list' && total > 30}<div class="flex shrink-0 items-center justify-center gap-4 border-t border-gray-100 p-3 text-sm dark:border-gray-850"><button disabled={page <= 1 || busy} aria-label={$i18n.t('Previous')} on:click={() => { page--; load(); }}><ChevronLeft  className="size-4" /></button><span>{page} / {Math.ceil(total / 30)}</span><button disabled={page * 30 >= total || busy} aria-label={$i18n.t('Next')} on:click={() => { page++; load(); }}><ChevronRight  className="size-4" /></button></div>{/if}
</div>
	{/if}
</div>
