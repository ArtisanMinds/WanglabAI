<script lang="ts">
	import { getContext, onDestroy, onMount, tick } from 'svelte';
	import { EditorView } from '@codemirror/view';
	import type { Readable, Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { beforeNavigate, goto, pushState, replaceState } from '$app/navigation';
	import { page } from '$app/stores';
	import { user } from '$lib/stores';
	import { toast } from 'svelte-sonner';
	import { ArrowLeft, BookOpen, FolderTree, History, NotebookPen, Pencil, Plus, Save, Play, UserRoundPlus, SpellCheck, Sparkles, Trash2, Download, X } from 'lucide-svelte';
	import ArrowRight from 'lucide-svelte/icons/arrow-right';
	import FileText from 'lucide-svelte/icons/file-text';
	import MessageSquareText from 'lucide-svelte/icons/message-square-text';
	import { saveDownload } from '$lib/apis/files';
	import Selector from '$lib/components/common/Selector.svelte';
	import MemberSelector from '$lib/components/workspace/common/MemberSelector.svelte';
	import type { LibraryGroup } from '$lib/apis/library';
	import * as api from '$lib/apis/library/writing';
	import LibraryConversation from './LibraryConversation.svelte';
	import { describeTexLint, texDiagnostics, texErrorSummary, texLintCorrections, texLintRange } from '$lib/utils/libraryTex';
	import ChatModelPicker from '$lib/components/chat/ModelSelector/Selector.svelte';
	import { reasoningEffortItems } from './LibraryGuideModelFields.svelte';
	import { buildModelSelectorItems } from '$lib/components/chat/ModelSelector/catalog';
	import ArrowUp from 'lucide-svelte/icons/arrow-up';
	import Modal from '$lib/components/common/Modal.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import AttachmentUploadMenu from '$lib/components/common/AttachmentUploadMenu.svelte';
	import WorkspaceFileDialog from '$lib/components/projects/WorkspaceFileDialog.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import UploadDropHint from '$lib/components/common/UploadDropHint.svelte';
	import { uploadItemsFromDrop, uploadItemsFromFiles, type UploadItem } from '$lib/utils/workspaceUploadItems';
	import CodeEditor from '$lib/components/common/CodeEditor.svelte';
	import PDFViewer from '$lib/components/common/PDFViewer.svelte';
	import type { PdfHighlight } from '$lib/utils/pdfReader';
	import PanelResizeHandle from '$lib/components/common/PanelResizeHandle.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import LibraryWorkspaceHeading from './LibraryWorkspaceHeading.svelte';
	import { librarySidebarContext, type LibrarySidebarState } from './LibraryWorkspaceSidebar.svelte';
	import LibraryWritingProjectList from './LibraryWritingProjectList.svelte';
	import LibraryWritingPresence from './LibraryWritingPresence.svelte';
	import LibraryWritingProjectMenu from './LibraryWritingProjectMenu.svelte';
	import LibraryWritingSidebar from './LibraryWritingSidebar.svelte';
	import LibraryWritingFileTree from './LibraryWritingFileTree.svelte';
	import LibraryWritingFileIcon from './LibraryWritingFileIcon.svelte';
	import LibraryWritingHistory from './LibraryWritingHistory.svelte';
	import LibraryWritingDictionary from './LibraryWritingDictionary.svelte';
	import LibraryWritingAnnotations from './LibraryWritingAnnotations.svelte';
	import LibraryWritingProofreading from './LibraryWritingProofreading.svelte';
	import LibraryWritingTrash from './LibraryWritingTrash.svelte';
	import { WritingCollaboration, type ProofreadingSnapshot, type WritingEdit } from './overleaf/WritingCollaboration';
	import { presenceColor, setWritingCursors, writingCursors, type WritingPeer, type WritingPosition } from './overleaf/WritingPresence';
	import { writingMath } from './overleaf/writingMath';
	import { retainProofreading, setProofreading, showProofreading, writingProofreading } from './overleaf/WritingProofreading';
	import { selectAnnotation, setAnnotations, writingAnnotations } from './overleaf/WritingAnnotations';
	import { applyDeferredWritingPaste, clearDeferredWritingPaste, deferredWritingPaste } from './overleaf/deferredWritingPaste';
	import { PersonalWritingAutosave } from './overleaf/PersonalWritingAutosave';
	import { writingInvitationsContext, type WritingInvitations } from '$lib/stores/writingInvitations';
	export let group = '';
	export let initialTemplate = '';
	export let templatesPage = false;
	const i18n = getContext<Writable<I18n>>('i18n');
	const { compact, compactOpen } = getContext<LibrarySidebarState>(librarySidebarContext);
	const researchGroups = getContext<Readable<LibraryGroup[]>>('libraryResearchGroups');
	const invitations = getContext<WritingInvitations>(writingInvitationsContext);
	const token = () => localStorage.token;
	let rows: api.ProjectRow[] = [], current: api.WritingProject | null = null;
	let path = '', entry = 'main.tex', draft = '', editor: InstanceType<typeof CodeEditor>;
	type FileTab = { path: string; figure: boolean };
	let tabs: FileTab[] = [];
	const cursors = new Map<string, ReturnType<typeof editorSelection>>();
	let autosave: PersonalWritingAutosave | undefined, autosaveRevision = 0;
	let figureKey = '', figureUrl = '', figureError = '', figurePending = false;
	let figureRequest: AbortController | undefined;
	let modal: 'create' | 'share' | 'rename' | 'move' | '' = '', showing = false, input = '';
	let showTrash = false, confirmTrash = false, destinationGroup = '';
	let historyButton: HTMLButtonElement;
	$: historyProject = $page.state.writingHistoryId;
	$: showHistory = !!current && current.id === historyProject;
	let showDictionary = false;
	let managedProject: api.ProjectRow | null = null;
	let dropZone: HTMLElement | null = null, dropFolder = '';
	type TreeEntry = { path: string; directory: boolean };
	let treeFolder = '';
	let treeAnchor: HTMLDivElement | undefined;
	$: treePortal = treeAnchor?.closest('dialog') ?? undefined;
	let treeAction: 'create' | 'mkdir' | 'rename' = 'create';
	let treeEntry: TreeEntry | null = null;
	let treeDirectory = '.';
	let treeDialog = false, confirmEntryDelete = false;
	let writingPane: 'source' | 'preview' = 'source';
	let editorWidth = 0;
	let previewWidth = 0;
	let previewPane: HTMLDivElement;
	let sourcePicker: HTMLInputElement;
	let members: string[] = [];
	let sharing: Awaited<ReturnType<typeof api.projectSharing>>;
	let busy = false, alive = true, error = '';
	let proofreading: (ProofreadingSnapshot & { projectId: string }) | undefined;
	let proofreadingUpdates = 0;
	let markedProofreading: typeof proofreading;
	let markedEditor: typeof editor;
	let markedProject = '';
	const proofreadingJobs = new Map<string, Promise<void>>();
	let limits: api.WritingLimits | undefined;
	let mounted = false;
	let completion: {text: string; diff: string[]; start: number; end: number} | null = null;
	let assistantOpen = false, instruction = '', range: 'selection' | 'file' = 'selection';
	let annotationsOpen = false, proofreadingOpen = false;
	let annotationItems: api.WritingAnnotation[] = [], activeAnnotation = '';
	const annotationMarks = writingAnnotations((id) => activeAnnotation = id);
	let intent: 'edit' | 'ask' = 'edit', answer = '', reasoningEffort: string | null = null;
	let assistantInput: HTMLTextAreaElement;
	let writingConversation: LibraryConversation;
	let previousQuestion = '';
	let selection = {start: 0, end: 0};
	// AI writing ranges follow edits made by the writer or collaborators while a request or suggestion is open.
	let writingRange: {start: number; end: number} | null = null, writingDraft = '';
	$: followWritingEdits(draft);
	function followWritingEdits(next: string) {
		const previous = writingDraft;
		writingDraft = next;
		if (previous === next) return;
		const follow = (range: {start: number; end: number}) => {
			let head = 0;
			const shortest = Math.min(previous.length, next.length);
			while (head < shortest && previous[head] === next[head]) head++;
			let tail = 0;
			while (tail < shortest - head && previous[previous.length - 1 - tail] === next[next.length - 1 - tail]) tail++;
			if (previous.length - tail <= range.start) {
				const shift = next.length - previous.length;
				return {start: range.start + shift, end: range.end + shift};
			}
			return head >= range.end ? range : null;
		};
		if (writingRange) writingRange = follow(writingRange);
		if (completion) {
			const moved = follow(completion);
			completion = moved && {...completion, ...moved};
		}
	}
	let selectionFrom = 1, selectionTo = 1;
	function updateWritingSelection() {
		selection = editorSelection();
		selectionFrom = draft.slice(0, selection.start).split('\n').length;
		selectionTo = selectionFrom + draft.slice(selection.start, selection.end).split('\n').length - 1;
	}
	let storageRevision = 0;
	let models: api.WritingModel[] = [], model = '', modelProject = '';
	$: modelItems = buildModelSelectorItems(models.map(item => ({id: item.value, name: item.label})));
	$: activeReasoning = models.find(item => item.value === model);
	$: effortItems = reasoningEffortItems(activeReasoning, $i18n.t('Model default'));
	let selectedTemplateId = '', selectedTemplate: api.WritingTemplate | undefined, templateError = '';
	let diagnostics: ReturnType<typeof texDiagnostics> = [];
	let compileError = '', compileLog = '';
	let showLog = false, attemptedCompile = false, compiling = false, compileQueued = false;
	$: severeCount = diagnostics.filter(item => item.severe).length + Number(!!compileError);
	$: ordinaryCount = diagnostics.filter(item => !item.severe).length;
	let pdf: Blob | null = null, url = '', previewEntry = '', previewKey = '';
	let previewRestore: AbortController | undefined;
	let previewRevisions = '';
	function revisionsOf(project: api.WritingProject) {
		return JSON.stringify([...project.files, ...project.figures].map(f => [f.path, f.revision]).sort(([a],[b]) => String(a).localeCompare(String(b))));
	}
	let pdfViewer: PDFViewer;
	let syncHighlight: PdfHighlight[] = [];
	let pdfHighlightTimer: ReturnType<typeof setTimeout>;
	let sourceHighlightTimer: ReturnType<typeof setTimeout>;
	let collaboration: WritingCollaboration | undefined;
	let collaborationKey = '';
	const collaborationEdits = new Map<string, WritingEdit[]>();
	let collaborationStatus: 'connecting' | 'connected' | 'reconnecting' | 'unavailable' = 'connecting';
	let collaborationEditable = false;
	let collaborationSaving = false;
	let presencePosition: WritingPosition | null = null;
	let writingPeers: WritingPeer[] = [];
	let peerJump: (WritingPosition & { projectId: string }) | undefined;
	let recoveredDrafts = new Map<string, string>();
	let showRecoveredDraft = false;
	$: selected = current?.files.find(f => f.path === path);
	$: activeFigure = current?.figures?.find(f => f.path === path);
	$: loadFigure(current?.id, activeFigure);
	$: dirtyTabs = new Set(autosaveRevision >= 0 ? tabs.filter(tab => autosave?.isDirty(tab.path)).map(tab => tab.path) : []);
	$: sourceLoaded = !!selected && selected.content !== null;
	$: dirty = sourceLoaded && draft !== selected.content;
	$: fileSaving = collaborationSaving || (autosaveRevision >= 0 && autosave?.isSaving(path));
	$: editable = current?.editable !== false;
	$: sharedEditing = Boolean(current?.group_id || current?.shared);
	const focusableSource = EditorView.contentAttributes.of({ tabindex: '0' });
	const deferredPaste = deferredWritingPaste(() => !!activeCollaboration && !collaborationEditable && collaborationStatus !== 'unavailable');
	$: sourceReadOnly = busy || !editable || !sourceLoaded || (!!activeCollaboration && !collaborationEditable);
	$: writingExtensions = [focusableSource, deferredPaste, writingCursors, writingProofreading, annotationMarks, ...(/\.tex$/i.test(path) ? writingMath : [])];
	$: if (editor && !sourceReadOnly) void finishDeferredPaste(editor, current?.id, path);
	$: ownWritingPresence = writingPeers.find(peer => peer.id === $user?.id);
	const encoder = new TextEncoder();
	$: folderBytes = current && treeFolder ? [...current.files, ...current.figures]
		.filter(file => file.path.startsWith(treeFolder + '/'))
		.reduce((bytes, file) => bytes + (file.size_bytes ?? encoder.encode('content' in file ? file.content ?? '' : '').length), 0)
		: undefined;
	$: activeCollaboration = mounted && !templatesPage && sharedEditing && editable && sourceLoaded ?
		{ id: current.id, path: selected.path } : undefined;
	$: syncCollaboration(activeCollaboration);
	$: proofreadingList = proofreading?.projectId === current?.id && proofreading?.path === path &&
		proofreading.revision === selected?.revision ? proofreading.items : null;
	$: if (mounted && !activeCollaboration && current && sourceLoaded && /\.tex$/i.test(path) &&
		(proofreading?.projectId !== current.id || proofreading?.path !== path))
		void loadProofreading(current.id, path, selected.revision);
	$: recoveredDraft = recoveredDrafts.get(collaborationKey);
	$: if (editor) editor.dispatchEffect(setWritingCursors.of(
		writingPeers.filter(peer => peer.id !== $user?.id && peer.position?.path === path)));
	$: if (editor) editor.dispatchEffect(setAnnotations.of(annotationsOpen ? annotationAnchors(annotationItems) : []));
	$: if (editor) editor.dispatchEffect(selectAnnotation.of(annotationsOpen ? activeAnnotation : ''));
	$: if (editor && current && selected)
		updateProofreadingMarks(editor, current.id, selected, dirty, proofreading, editable, $i18n);
	$: if (editor && sourceLoaded && peerJump?.path === path && peerJump.projectId === current?.id)
		void jumpToPeerPosition(peerJump);
	$: owner = current?.owner_id === $user?.id;
	$: scopeQuery = group ? '?' + new URLSearchParams({ group }) : '';
	$: writingHref = '/library/tex' + scopeQuery;
	$: templateLibraryHref = '/library/tex/templates' + scopeQuery;
	$: destinations = $researchGroups.map((item) => ({ value: item.id, label: item.name }));
	$: if (templatesPage && !busy && current) closeProject();
	const tr = (key: string) => $i18n.t(key);
	const leave = () => (!dirty && !autosave?.dirty) || window.confirm(tr('Discard unsaved changes?'));
	beforeNavigate(({ to, cancel }) => {
		if (templatesPage || (initialTemplate && to && to.url.pathname + to.url.search === writingHref)) return;
		if (!leave()) cancel();
	});
	function clearPreview() {
		previewRestore?.abort(); previewRestore = undefined; previewRevisions = '';
		compileLog = ''; compileError = ''; diagnostics = [];
		showLog = false; attemptedCompile = false;
		if (url) URL.revokeObjectURL(url);
		pdf = null; url = ''; previewEntry = ''; previewKey = '';
		syncHighlight = [];
		clearTimeout(pdfHighlightTimer);
	}
	// Sharing changes refresh the list; a collaborator removed from the open project leaves it at once.
	async function syncAccess() {
		await list();
		const open = current;
		if (!open) return;
		const project = await api.project(token(), open.id)
			.catch((reason) => { if (reason?.status === 403 || reason?.status === 404) return null; throw reason; });
		if (current?.id !== open.id) return;
		if (!project) closeProject();
		else if (project.editable !== open.editable) adopt(project, path);
	}
	const stopAccessWatch = invitations.onAccessChange(() => {
		syncAccess().catch((reason) => { if (alive) error = api.writingErrorMessage(reason, $i18n); });
	});
	onDestroy(() => {
		stopAccessWatch();
		alive = false; collaboration?.destroy(); autosave?.dispose(); clearFigure(); clearPreview();
		clearTimeout(sourceHighlightTimer);
	});
	async function list() {
		const result = await api.projects(token(), group);
		rows = result.items;
		limits = result.limits;
	}
	onMount(() => {
		mounted = true;
		const linkedHistory = new URL(location.href).searchParams.get('history');
		if (linkedHistory && !templatesPage && !$page.state.writingHistoryId)
			replaceState('', { ...$page.state, writingHistoryId: linkedHistory });
		void run(async () => {
			await list();
			if (linkedHistory && historyProject === linkedHistory && !templatesPage) {
				const id = linkedHistory;
				const project = await api.project(token(), id);
				if (alive && historyProject === id) await revealProject(project, false);
			}
		});
		const saveAndCompile = (event: KeyboardEvent) => {
			if (!current || templatesPage || showing || showHistory || showTrash || showDictionary || showRecoveredDraft || confirmTrash ||
				event.defaultPrevented || event.isComposing || !(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey ||
				event.key.toLowerCase() !== 's' || (event.target instanceof Element && event.target.closest('[role="dialog"], dialog[open]'))) return;
			event.preventDefault();
			event.stopImmediatePropagation();
			if (!event.repeat) void compile();
		};
		window.addEventListener('keydown', saveAndCompile, true);
		return () => window.removeEventListener('keydown', saveAndCompile, true);
	});
	$: if (mounted) void syncInitialTemplate(initialTemplate);
	$: if (!showing && selectedTemplateId) {
		resetTemplateCreation();
		clearInitialTemplate();
	}
	async function run(action: () => Promise<void>) {
		if (busy) return;
		busy = true; error = '';
		try { await action(); }
		catch (reason) { if (alive) error = api.writingErrorMessage(reason, $i18n); }
		finally { busy = false; }
	}
	function activateTab(tab?: FileTab) {
		if (path !== tab?.path) { annotationsOpen = proofreadingOpen = false; annotationItems = []; activeAnnotation = ''; }
		if (path !== tab?.path && editor && selected?.path === path && current?.files.some(file => file.path === path))
			cursors.set(path, editorSelection());
		if (path !== tab?.path) presencePosition = null;
		if (tab && !tabs.some(item => item.path === tab.path)) tabs = [...tabs, tab];
		if (path !== tab?.path) proofreading = undefined;
		path = tab?.path ?? ''; resetEditActions(); assistantOpen = false;
		answer = ''; instruction = ''; previousQuestion = '';
		writingPane = 'source';
	}
	function select(file?: api.Source) {
		activateTab(file && { path: file.path, figure: false });
		draft = file ? autosave?.content(file) ?? file.content ?? '' : '';
		if (file && current) {
			if (file.content === null) void loadSource(current.id, file);
			else void restoreCursor(current.id, file.path);
		}
	}
	async function restoreCursor(projectId: string, filePath: string) {
		const cursor = cursors.get(filePath);
		if (!cursor) return;
		await tick();
		if (alive && current?.id === projectId && path === filePath) editor?.replaceExternalDocument(draft, cursor);
	}
	function openTreeSource(sourcePath: string) {
		treeFolder = parentFolder(sourcePath);
		if (path !== sourcePath && current) select(current.files.find(file => file.path === sourcePath));
		writingPane = 'source';
		compactOpen.set(false);
		const projectId = current?.id;
		void tick().then(() => {
			if (alive && current?.id === projectId && path === sourcePath && writingPane === 'source') editor?.focus();
		});
	}
	async function finishDeferredPaste(view: typeof editor, projectId: string | undefined, filePath: string) {
		await tick();
		if (alive && editor === view && current?.id === projectId && path === filePath && !sourceReadOnly)
			view.runCommand(applyDeferredWritingPaste);
	}
	function navigateToPeer(position: WritingPosition) {
		if (!current?.files.some(source => source.path === position.path) || busy) return;
		openTreeSource(position.path);
		peerJump = { ...position, projectId: current.id };
	}
	async function jumpToPeerPosition(position: NonNullable<typeof peerJump>) {
		await tick();
		if (peerJump !== position || current?.id !== position.projectId || path !== position.path) return;
		peerJump = undefined;
		editor?.focusPosition(position.line, position.column);
	}
	function openTreeFigure(figurePath: string) {
		treeFolder = parentFolder(figurePath);
		activateTab({ path: figurePath, figure: true });
		draft = '';
		compactOpen.set(false);
	}
	function closeTab(filePath: string) {
		const index = tabs.findIndex(tab => tab.path === filePath);
		tabs = tabs.filter(tab => tab.path !== filePath);
		if (path !== filePath) return;
		const next = tabs[index] ?? tabs[index - 1];
		if (next?.figure) openTreeFigure(next.path);
		else select(current?.files.find(file => file.path === next?.path));
	}
	function clearFigure() {
		figureRequest?.abort();
		if (figureUrl) URL.revokeObjectURL(figureUrl);
		figureUrl = ''; figureError = ''; figurePending = false;
	}
	async function loadFigure(projectId?: string, figure?: api.Figure) {
		const key = projectId && figure ? JSON.stringify([projectId, figure.path, figure.revision]) : '';
		if (key === figureKey) return;
		figureKey = key;
		clearFigure();
		if (!projectId || !figure) return;
		const request = new AbortController();
		figureRequest = request; figurePending = true;
		try {
			const blob = await api.previewFigure(token(), projectId, figure, request.signal);
			if (!request.signal.aborted) figureUrl = URL.createObjectURL(blob);
		} catch (reason) {
			if (!request.signal.aborted) figureError = api.writingErrorMessage(reason, $i18n);
		} finally {
			if (!request.signal.aborted) figurePending = false;
		}
	}
	function sourceOffset(offset: number) {
		let position = 0;
		for (let index = 0; index < offset; index++, position++)
			if (draft[position] === '\r' && draft[position + 1] === '\n') position++;
		return position;
	}
	function editorSelection() {
		const range = editor?.getSelection();
		if (!range) return { start: 0, end: 0, direction: 'forward' as const };
		return draft.includes('\r\n') ? { ...range, start: sourceOffset(range.start), end: sourceOffset(range.end) } : range;
	}
	function editorOffset(offset: number) {
		return draft.slice(0, offset).replace(/\r\n?/g, '\n').length;
	}
	function syncCollaboration(source?: { id: string; path: string }) {
		const key = source ? JSON.stringify([source.id, source.path]) : '';
		if (key === collaborationKey) return;
		if (collaboration?.pendingEdits.length) collaborationEdits.set(collaborationKey, collaboration.pendingEdits);
		collaboration?.destroy();
		collaboration = undefined;
		collaborationKey = key;
		showRecoveredDraft = false;
		collaborationEditable = false;
		collaborationStatus = 'connecting';
		if (!source) return;
		const sameFile = () => alive && current?.id === source.id && path === source.path && !templatesPage;
		collaborationSaving = false;
		const session = new WritingCollaboration(token(), source.id, source.path, {
			saving: (pending) => { if (sameFile()) collaborationSaving = pending; },
			getSelection: () => editor?.hasFocus() ? editorSelection() : undefined,
			update: (content, selection, changes) => {
				if (!sameFile() || draft === content) return;
				draft = content;
				editor?.replaceExternalDocument(content, selection, changes);
			},
			saved: (saved) => {
				if (!sameFile()) return;
				const existing = current.files.find(file => file.path === saved.path);
				if (existing && existing.revision !== saved.revision)
					applySavedSource({ ...existing, content: saved.content }, saved);
			},
			status: (value) => {
				if (!sameFile()) return;
				collaborationStatus = value;
				collaborationEditable = session.canEdit;
				if (value === 'unavailable') editor?.runCommand(clearDeferredWritingPaste);
			},
			proofreading: (snapshot) => {
				if (sameFile() && sameProofreadingFile(source.id, snapshot.path, snapshot.revision)) {
					proofreadingUpdates++;
					updateProofreading(source.id, snapshot);
				}
			},
			backup: (content) => {
				if (sameFile()) recoveredDrafts = new Map(recoveredDrafts).set(key, content);
			},
			error: (reason) => { if (sameFile()) error = api.writingErrorMessage(reason, $i18n); }
		}, collaborationEdits.get(key));
		collaborationEdits.delete(key);
		collaboration = session;
	}
	async function loadSource(projectId: string, file: api.Source) {
		const stillSelected = () => alive && current?.id === projectId && path === file.path &&
			current.files.find(source => source.path === file.path) === file;
		try {
			const source = await api.source(token(), projectId, file.path);
			if (!stillSelected()) return;
			current = { ...current, files: current.files.map(item => item === file ? { ...file, ...source } : item) };
			draft = autosave?.content(source) ?? source.content ?? '';
			void restoreCursor(projectId, source.path);
		} catch (reason) {
			if (stillSelected()) error = api.writingErrorMessage(reason, $i18n);
		}
	}
	function updateRow(item: api.ProjectRow) {
		if (group && item.group_id !== group) return;
		const {id, title, owner_id, owner_name, group_id, size_bytes, updated_at, shared, shared_with} = item;
		const row = {id, title, owner_id, owner_name, group_id, size_bytes, updated_at, shared, shared_with};
		rows = [...rows.filter(other => other.id !== id), row]
			.sort((a, b) => b.updated_at - a.updated_at || a.id.localeCompare(b.id));
	}
	function adopt(item: api.WritingProject, file?: string) {
		const sameProject = current?.id === item.id;
		editor?.runCommand(clearDeferredWritingPaste);
		const previousPane = writingPane, previousEntry = entry;
		if (!sameProject) { tabs = []; cursors.clear(); path = ''; treeFolder = ''; }
		else tabs = tabs.filter(tab => (tab.figure ? item.figures : item.files).some(f => f.path === tab.path));
		autosave?.dispose();
		autosave = item.group_id || item.shared || item.editable === false ? undefined : new PersonalWritingAutosave(
			source => persist(source, item.id),
			(reason, filePath) => { error = api.writingErrorMessage(reason, $i18n, filePath); },
			() => { autosaveRevision++; }
		);
		entry = sameProject && item.files.some(f => f.path === entry) ? entry :
			item.entry || item.files.find(f => f.path.toLowerCase().endsWith('.tex'))?.path || '';
		const changedPreview = !sameProject || entry !== previousEntry;
		if (changedPreview) clearPreview();
		current = item;
		updateRow(item);
		if (file && item.figures.some(figure => figure.path === file)) openTreeFigure(file);
		else select(item.files.find(f => f.path === (file || entry)) ?? item.files[0]);
		if (sameProject) writingPane = previousPane;
		if (changedPreview && entry) void restorePreview();
	}
	function clearInitialTemplate() {
		if (initialTemplate) void goto(writingHref, { replaceState: true, noScroll: true, keepFocus: true });
	}
	async function revealProject(project: api.WritingProject, fromTemplates: boolean) {
		if (!alive) return;
		adopt(project);
		compactOpen.set(false);
		if (fromTemplates && templatesPage) await goto(writingHref);
	}
	async function uploadProject(picked: File[], directory: boolean) {
		if (!leave()) return;
		const fromTemplates = templatesPage;
		compactOpen.set(false);
		try {
			const oversized = limits && picked.find(file => file.size > limits.upload_bytes);
			if (oversized) throw api.writingLimit('upload_bytes', limits.upload_bytes, oversized.size, oversized.name);
			await revealProject(await api.importProject(token(), group, picked, directory), fromTemplates);
			storageRevision++;
		} catch (reason) {
			if (alive) toast.error(api.writingErrorMessage(reason, $i18n));
		}
	}
	function openDialog(kind: typeof modal) {
		compactOpen.set(false);
		modal = kind; input = ''; showing = true;
	}
	function resetTemplateCreation() {
		selectedTemplateId = '';
		selectedTemplate = undefined;
		templateError = '';
	}
	function requestCreate() {
		if (!leave()) return;
		resetTemplateCreation();
		error = '';
		openDialog('create');
	}
	async function syncInitialTemplate(templateId: string) {
		if (!templateId) {
			if (selectedTemplateId) {
				resetTemplateCreation();
				showing = false;
			}
			return;
		}
		resetTemplateCreation();
		openDialog('create');
		selectedTemplateId = templateId;
		try {
			const { items } = await api.templates(token());
			if (!alive || selectedTemplateId !== templateId) return;
			selectedTemplate = items.find(item => item.id === templateId);
			if (!selectedTemplate) templateError = 'Template not found';
		} catch (reason) {
			if (alive && selectedTemplateId === templateId)
				templateError = reason instanceof Error ? reason.message : String(reason);
		}
	}
	function openProject(project: api.ProjectRow) {
		const fromTemplates = templatesPage;
		if (project.id === current?.id && !fromTemplates) {
			compactOpen.set(false);
			return;
		}
		if (!leave()) return;
		void run(async () => {
			await revealProject(await api.project(token(), project.id), fromTemplates);
		});
	}
	function showOverview() {
		if (!leave()) return;
		closeProject();
		compactOpen.set(false);
		if (templatesPage) void goto(writingHref);
	}
	function closeProject() {
		current = null;
		showDictionary = false;
		modelProject = '';
		autosave?.dispose(); autosave = undefined;
		tabs = []; cursors.clear(); path = ''; treeFolder = '';
		draft = '';
		diagnostics = [];
		error = '';
		clearPreview();
	}
	function manageProject(project: api.ProjectRow, action: string) {
		if (busy) return;
		if (action === 'clone') {
			void run(async () => updateRow(await api.cloneProject(token(), project.id)));
			return;
		}
		managedProject = project;
		if (action === 'share') {
			void run(async () => {
				sharing = await api.projectSharing(token(), project.id, '', 0, 30);
				members = sharing.members;
				openDialog('share');
			});
		} else if (action === 'rename') {
			openDialog('rename');
			input = project.title;
		} else if (action === 'move') {
			destinationGroup = '';
			openDialog('move');
		} else if (action === 'delete') {
			confirmTrash = true;
		}
	}
	let decidingInvitation = '';
	async function answerInvitation(invitation: api.WritingInvitation, action: 'accept' | 'reject') {
		decidingInvitation = invitation.id;
		try {
			const { project_id } = await invitations.respond(invitation.id, action);
			if (alive && action === 'accept') await revealProject(await api.project(token(), project_id), false);
		} finally { decidingInvitation = ''; }
	}
	function shareUser({ user_id: id, name, email }: api.WritingShareUser) {
		return { id, name, email };
	}
	async function sharingPage(query: string, page: number, perPage: number) {
		const result = await api.projectSharing(token(), managedProject!.id, query, (page - 1) * perPage, perPage);
		return { users: result.candidates.map(shareUser), total: result.total };
	}
	async function trashProject(project: api.ProjectRow) {
		await api.remove(token(), project.id);
		removeRow(project.id);
	}
	function removeRow(id: string) {
		rows = rows.filter(row => row.id !== id);
		storageRevision++;
		if (current?.id === id) closeProject();
	}
	function applySavedSource(file: api.Source, saved: api.SavedFile) {
		const source = {...file, revision: saved.revision, size_bytes: encoder.encode(file.content ?? '').length};
		const files = file.revision ? current.files.map(f => f.path === file.path ? source : f) : [...current.files, source];
		current = {...current, size_bytes: saved.size_bytes, updated_at: saved.updated_at, files};
		updateRow(current);
		storageRevision++;
		void checkProofreading(current, source);
		return source;
	}
	async function persist(file: api.Source, projectId = current.id) {
		const saved = await api.save(token(), projectId, file);
		return alive && current?.id === projectId ? applySavedSource(file, saved) : { ...file, revision: saved.revision };
	}
	function openHistory() {
		error = '';
		const url = new URL($page.url);
		url.searchParams.set('history', current.id);
		pushState(url, { ...$page.state, writingHistoryId: current.id, writingHistoryFromEditor: true });
	}
	function closeHistory() {
		if ($page.state.writingHistoryFromEditor) {
			window.history.back();
		} else {
			const url = new URL(location.href);
			url.searchParams.delete('history');
			const { writingHistoryId, writingHistoryFromEditor, ...state } = $page.state;
			replaceState(url, state);
		}
	}
	function restoreHistory(file: api.Source) {
		if (!current) return;
		const key = JSON.stringify([current.id, file.path]);
		const shared = key === collaborationKey;
		if (!shared && (autosave?.isDirty(file.path) || (path === file.path && dirty)) && !window.confirm(tr('Discard unsaved changes?'))) return;
		const id = current.id;
		void run(async () => {
			// Shared edits are already in the room; save them so the restore becomes the next version.
			if (shared && collaboration?.hasLocalChanges) await collaboration.save();
			await autosave?.waitForSave(file.path);
			const latest = current.files.find(item => item.path === file.path) ?? { ...file, revision: 0 };
			const saved = await api.restoreSourceRevision(token(), id, latest, file.revision);
			autosave?.forget(file.path);
			if (key === collaborationKey) {
				// Rejoin at the restored revision; the server rebuilds the room for every connected peer.
				collaboration?.destroy();
				collaboration = undefined;
				collaborationKey = '';
			}
			const restored = applySavedSource({ ...file, revision: latest.revision }, saved);
			if (path === file.path) select(restored);
			closeHistory();
		});
	}
	async function save() {
		if (collaboration) { await collaboration.save(); return; }
		await autosave?.save(path);
	}
	const parentFolder = (path: string) => path.split('/').slice(0, -1).join('/');
	const withinEntry = (path: string, item: TreeEntry) => path === item.path || (item.directory && path.startsWith(item.path + '/'));
	async function downloadTreeFile(filePath: string) {
		const project = current;
		if (!project) return;
		const name = filePath.split('/').at(-1)!;
		try {
			const figure = project.figures.find(file => file.path === filePath);
			if (figure) {
				await saveDownload(await api.previewFigure(token(), project.id, figure), name);
				return;
			}
			const file = project.files.find(file => file.path === filePath);
			if (!file) return;
			const localContent = file.content !== null
				? path === filePath ? draft : autosave?.content(file) ?? file.content
				: null;
			const content = localContent ?? (await api.source(token(), project.id, filePath)).content;
			await saveDownload(new Blob([content], { type: 'text/plain;charset=utf-8' }), name);
		} catch (reason) {
			if (alive && current?.id === project.id) toast.error(api.writingErrorMessage(reason, $i18n, filePath));
		}
	}
	function beginTreeAction(action: typeof treeAction | 'delete', item: TreeEntry | null = null) {
		if (!current || !editable || busy) return;
		compactOpen.set(false);
		treeEntry = item;
		if (action === 'delete') { confirmEntryDelete = true; return; }
		treeAction = action;
		treeDirectory = (item ? parentFolder(item.path) : treeFolder) || '.';
		treeDialog = true;
	}
	async function changeTree(action: typeof treeAction | 'delete', destination = '') {
		if (!current || !editable || busy) return;
		const id = current.id;
		const item = treeEntry;
		busy = true;
		error = '';
		try {
			if (action === 'create') {
				if (autosave) await autosave.saveAll();
				else if (dirty || collaborationSaving) await save();
				const source = await persist({path: destination, revision: 0, content: ''}, id);
				if (alive && current?.id === id) openTreeSource(source.path);
				return;
			}
			if (action === 'mkdir') {
				const snapshot = await api.createFolder(token(), id, destination);
				if (alive && current?.id === id) {
					current = {...current, folders: snapshot.folders, updated_at: snapshot.updated_at};
					updateRow(current);
					treeFolder = destination;
				}
				return;
			}
			if (!item || destination === item.path) return;
			if (autosave) await autosave.saveAll();
			else if (dirty || collaborationSaving) await save();
			if (!alive || current?.id !== id) return;
			const revisions = Object.fromEntries([...current.files, ...current.figures]
				.filter(file => withinEntry(file.path, item)).map(file => [file.path, file.revision]));
			const snapshot = action === 'rename' ? await api.renameEntry(token(), id, item.path, destination, revisions)
				: await api.deleteEntry(token(), id, item.path, revisions);
			if (!alive || current?.id !== id) return;
			const remap = (oldPath: string) => withinEntry(oldPath, item)
				? action === 'rename' ? destination + oldPath.slice(item.path.length) : '' : oldPath;
			if (editor && selected?.path === path) cursors.set(path, editorSelection());
			const nextPath = remap(path);
			const nextFolder = withinEntry(treeFolder, item) ? remap(treeFolder) || parentFolder(item.path) : treeFolder;
			tabs = tabs.map(tab => ({...tab, path: remap(tab.path)})).filter(tab => tab.path);
			for (const [oldPath, cursor] of [...cursors]) {
				if (!withinEntry(oldPath, item)) continue;
				cursors.delete(oldPath);
				const newPath = remap(oldPath);
				if (newPath) cursors.set(newPath, cursor);
			}
			entry = remap(entry);
			adopt(snapshot, nextPath || tabs.at(-1)?.path);
			treeFolder = nextFolder;
			storageRevision++;
		} catch (reason) {
			const message = api.writingErrorMessage(reason, $i18n);
			if (action === 'delete') toast.error(message);
			else throw new Error(message);
		} finally { busy = false; }
	}
	function importPicked(picker: HTMLInputElement, folder = '') {
		const picked = uploadItemsFromFiles(picker.files ?? []);
		picker.value = '';
		void run(() => importItems(picked, folder));
	}
	async function importItems(picked: UploadItem[], folder: string) {
		if (!picked.length) return;
		const targets = picked.map(({file, relativePath}) => ({file, target: [folder, relativePath].filter(Boolean).join('/')}));
		const replacements = targets.filter(({target}) => [...current.files, ...current.figures].some(item => item.path === target));
		if (replacements.length && !window.confirm([tr('Replace these files?'), ...replacements.map(item => item.target)].join('\n'))) return;
		const failures: string[] = [];
		let imported = 0;
		for (const {file, target} of targets) {
			try {
				if (/\.(png|jpe?g|pdf)$/i.test(target)) {
					if (limits && file.size > limits.upload_bytes) throw api.writingLimit('upload_bytes', limits.upload_bytes, file.size, target);
					const figures = current.figures;
					const previous = figures.find(figure => figure.path === target);
					const saved = await api.uploadFigure(token(), current.id, target, previous?.revision ?? 0, file);
					figuresChanged([...figures.filter(item => item.path !== target), {path:target, size_bytes:file.size, revision:saved.revision}], saved);
					imported++;
					continue;
				}
				if (!/\.(tex|bib|bst|sty|cls|txt|csv|dat|clo|def|rtx|bbl)$/i.test(target)) throw new Error('Unsupported file type');
				if (limits && file.size > limits.edit_bytes)
					throw api.writingLimit('edit_bytes', limits.edit_bytes, file.size, target);
				const data = await file.arrayBuffer();
				let content: string;
				try { content = new TextDecoder('utf-8', {fatal:true}).decode(data); }
				catch { throw new Error('Use UTF-8 for source files'); }
				const previous = current.files.find(item => item.path === target);
				const saved = await persist({path: target, revision: previous?.revision ?? 0, content});
				if (target === path) select(saved);
				imported++;
			} catch (reason) {
				failures.push(api.writingErrorMessage(reason, $i18n, target));
			}
		}
		if (imported) toast.success($i18n.t('Uploaded {{count}} files', {count: imported}));
		if (failures.length) toast.error(failures.join('\n'));
	}
	function projectDrop(node: HTMLElement, folder = '') {
		const controller = new AbortController();
		const options = {capture:true, signal: controller.signal};
		const reset = () => { if (dropZone === node) { dropZone = null; dropFolder = ''; } };
		const target = (event: DragEvent) => (event.target as Element)?.closest<HTMLElement>('[data-upload-folder]')?.dataset.uploadFolder ?? folder;
		const over = (event: DragEvent) => {
			if (!current || !event.dataTransfer?.types.includes('Files')) return;
			event.preventDefault(); event.stopPropagation();
			event.dataTransfer.dropEffect = busy || !editable ? 'none' : 'copy';
			if (!busy && editable) { dropZone = node; dropFolder = target(event); }
		};
		node.addEventListener('dragover', over, options);
		node.addEventListener('dragleave', event => { if (!node.contains(event.relatedTarget as Node)) reset(); }, options);
		node.addEventListener('drop', event => {
			if (!current || !event.dataTransfer?.types.includes('Files')) return;
			event.preventDefault(); event.stopPropagation();
			const destination = target(event), id = current.id;
			reset();
			if (!busy && editable) {
				const items = uploadItemsFromDrop(event.dataTransfer);
				void run(async () => { const files = await items; if (alive && current?.id === id) await importItems(files, destination); });
			}
		}, options);
		window.addEventListener('dragend', reset, options);
		window.addEventListener('blur', reset, options);
		return { destroy() { reset(); controller.abort(); } };
	}
	function figuresChanged(figures: api.Figure[], saved: {size_bytes: number; updated_at: number}) {
		current = {...current, figures, size_bytes: saved.size_bytes, updated_at: saved.updated_at};
		storageRevision++;
		updateRow(current);
	}
	async function submit() {
		if (modal === 'create') {
			if (!input.trim() || (selectedTemplateId && !selectedTemplate)) return;
			const fromTemplates = templatesPage;
			await revealProject(await api.create(token(), input.trim(), group, selectedTemplateId || 'blank'), fromTemplates);
			storageRevision++;
		}
		else if (managedProject && modal === 'share') {
			const openProject = current?.id === managedProject.id;
			if (openProject && autosave) await autosave.saveAll();
			await api.shareProject(token(), managedProject.id, members);
			if (openProject) adopt(await api.project(token(), managedProject.id), path);
			else await list();
		} else if (managedProject && modal === 'rename') {
			const updated = await api.rename(token(), managedProject.id, input.trim());
			updateRow({...managedProject, ...updated});
			if (current?.id === managedProject.id) current = {...current, ...updated};
		} else if (managedProject && modal === 'move') {
			if (current?.id === managedProject.id) await (autosave ? autosave.saveAll() : save());
			await api.moveProject(token(), managedProject.id, destinationGroup);
			removeRow(managedProject.id);
		}
		showing = false;
	}
	function displayPDF(result: NonNullable<Awaited<ReturnType<typeof api.compile>>>, item: api.WritingProject, mainFile: string) {
		const previous = url;
		pdf = result.blob; url = URL.createObjectURL(pdf);
		previewKey = result.key; previewEntry = mainFile;
		previewRevisions = item.group_id || item.shared ? '' : revisionsOf(item);
		if (previous) URL.revokeObjectURL(previous);
		attemptedCompile = true; showLog = false; compileError = ''; compileLog = ''; diagnostics = [];
		if (result.logKey) void loadCompilationLog(item, result.logKey, url, result.key);
	}
	async function loadCompilationLog(item: api.WritingProject, logKey: string, previewURL: string, key: string) {
		const stillDisplayed = () => alive && url === previewURL && previewKey === key;
		try {
			const log = await api.compilationLog(token(), item.id, logKey);
			if (stillDisplayed()) {
				compileLog = log; diagnostics = texDiagnostics(log, item.files.map(f => f.path));
			}
		} catch (reason) {
			if (stillDisplayed()) error = api.writingErrorMessage(reason, $i18n);
		}
	}
	async function restorePreview() {
		if (!current || !entry) return;
		previewRestore?.abort();
		const controller = previewRestore = new AbortController();
		const item = current, mainFile = entry;
		try {
			const result = await api.projectPDF(token(), item, mainFile, 'preview', '', controller.signal);
			if (result && !controller.signal.aborted && current?.id === item.id && entry === mainFile) displayPDF(result,item,mainFile);
		} catch (reason) { if (!controller.signal.aborted && current?.id === item.id) error = api.writingErrorMessage(reason,$i18n); }
	}
	async function compile(download = false) {
		if (!current || !entry || busy || compiling) return;
		compiling = true; error = '';
		previewRestore?.abort();
		const controller = previewRestore = new AbortController();
		const projectId = current.id, mainFile = entry;
		const stillCompiling = () => !controller.signal.aborted && alive && current?.id === projectId && mainFile === entry;
		let saved = false;
		try {
			if (autosave) await autosave.saveAll();
			else await save();
			if (!stillCompiling() || !current) return;
			saved = true;
			const item = current;
			const cachedKey = pdf && previewEntry === mainFile ? previewKey : '';
			const canReuseLocalPDF = cachedKey && !item.group_id && !item.shared && previewRevisions === revisionsOf(item);
			if (!download || !canReuseLocalPDF) {
				let waiting = true;
				const queue = setInterval(() => api.compileQueued(token(), projectId, mainFile, controller.signal)
					.then(queued => { if (waiting && stillCompiling()) compileQueued = queued; }, () => {}), 2000);
				const result = await api.compile(token(), item, mainFile, cachedKey, controller.signal)
					.finally(() => { waiting = false; compileQueued = false; clearInterval(queue); });
				if (!stillCompiling()) return;
				if (result) displayPDF(result, item, mainFile);
			}
			if (download && pdf) await saveDownload(pdf, item.title + '.pdf');
		} catch (cause) {
			if (!stillCompiling() || !current) return;
			const message = api.writingErrorMessage(cause, $i18n);
			if (!saved) { error = message; return; }
			compileLog = message.includes('\n') ? message : '';
			diagnostics = texDiagnostics(message, current.files.map(f => f.path));
			compileError = diagnostics.some(d => d.severe) ? '' : tr(texErrorSummary(message));
			previewKey = '';
			if (download) showLog = true;
		} finally {
			compiling = false;
			if (saved && stillCompiling()) {
				attemptedCompile = true;
				const source = current.files.find(file => file.path === path && /\.tex$/i.test(path)) ??
					current.files.find(file => file.path === mainFile);
				if (source) void checkProofreading(current, source);
			}
		}
	}
	async function downloadSources(project: api.ProjectRow) {
		if (project.id === current?.id) await save();
		const blob = await api.downloadSources(token(), project.id);
		await saveDownload(blob, project.title + '.zip');
	}
	async function batchProjects(projects: api.ProjectRow[], action: 'source' | 'pdf' | 'trash') {
		await run(async () => {
			const failures: string[] = [];
			for (const project of projects) {
				try {
					if (action === 'trash') await trashProject(project);
					else if (action === 'source') await downloadSources(project);
					else {
						const item = await api.project(token(), project.id);
						if (!item.entry) throw new Error('Choose a TeX source file');
						const result = await api.compile(token(), item, item.entry, '');
						if (result) await saveDownload(result.blob, project.title + '.pdf');
					}
				} catch (reason) {
					failures.push(project.title + ' · ' + api.writingErrorMessage(reason, $i18n));
				}
			}
			error = failures.join('\n');
		});
	}
	async function jumpToSource(filePath: string, line: number, temporary = false) {
		if (!current) return;
		const project = current.id;
		const source = current.files.find(file => file.path === filePath);
		if (!source) return;
		if (source.content === null) {
			const loaded = await api.source(token(), project, filePath);
			if (!alive || current?.id !== project || !current.files.includes(source)) return;
			if (loaded.revision !== source.revision && temporary) {
				toast.warning(tr('Compile to update source and PDF positions'));
				return;
			}
			current = {...current, files: current.files.map(file => file === source ? loaded : file)};
			select(loaded);
		}
		openTreeSource(filePath);
		await tick();
		if (!editor || path !== filePath) return;
		const lines = draft.replace(/\r\n?/g, '\n').split('\n');
		const target = Math.min(Math.max(1, line), lines.length);
		const start = lines.slice(0, target - 1).reduce((offset, text) => offset + text.length + 1, 0);
		const end = start + lines[target - 1].length;
		editor.focusRange(start, end);
		if (temporary) {
			clearTimeout(sourceHighlightTimer);
			sourceHighlightTimer = setTimeout(() => {
				const range = editor?.getSelection();
				if (range?.start === start && range.end === end && path === filePath && editor.hasFocus())
					editor.focusRange(start, start);
			}, 1800);
		}
	}
	async function locateInPDF() {
		const range = editor?.getSelection();
		if (!range || !current || !previewKey || !selected) return;
		if (dirty || autosave?.isDirty(selected.path)) { toast.warning(tr('Compile to update source and PDF positions')); return; }
		const offset = range.direction === 'backward' ? range.start : range.end;
		const line = draft.replace(/\r\n?/g, '\n').slice(0, offset).split('\n').length;
		const {position} = await api.locateWritingPDF(token(), current.id, previewEntry, previewKey, {path: selected.path, line}, selected.revision);
		if (!position) { toast.info(tr('No matching PDF position')); return; }
		writingPane = 'preview';
		showLog = false;
		await tick();
		const rect = await pdfViewer?.pagePointRect(position.page, position.left, position.bottom - position.height,
			Math.max(8, position.width), Math.max(6, position.height));
		if (!rect) return;
		clearTimeout(pdfHighlightTimer);
		syncHighlight = [{id: 'synctex', rects: [rect], color: 'blue', interactive: false}];
		pdfHighlightTimer = setTimeout(() => syncHighlight = [], 1800);
		await pdfViewer.revealRegion(rect);
	}
	async function locateInSource(point: {page: number; x: number; y: number}) {
		if (!current || !previewKey) return;
		const {position} = await api.locateWritingSource(token(), current, previewEntry, previewKey, point);
		if (!position) { toast.info(tr('No matching TeX source position')); return; }
		if ((path === position.path && dirty) || autosave?.isDirty(position.path)) {
			toast.warning(tr('Compile to update source and PDF positions'));
			return;
		}
		await jumpToSource(position.path, position.line, true);
	}
	async function locateVisibleSource() {
		const point = pdfViewer?.currentPdfPoint();
		if (point) await locateInSource(point);
	}
	function sameProofreadingFile(projectId: string, file: string, revision: number) {
		return alive && !templatesPage && current?.id === projectId && path === file &&
			current.files.find((source) => source.path === file)?.revision === revision;
	}
	function updateProofreading(projectId: string, snapshot: ProofreadingSnapshot) {
		if (!sameProofreadingFile(projectId, snapshot.path, snapshot.revision)) return;
		proofreading = { ...snapshot, projectId };
	}
	async function loadProofreading(projectId: string, file: string, revision: number) {
		const request = ++proofreadingUpdates;
		try {
			const { items } = await api.readProofreading(token(), projectId, file, revision);
			if (request === proofreadingUpdates) updateProofreading(projectId, { path: file, revision, items });
		} catch (reason) {
			if (request === proofreadingUpdates && sameProofreadingFile(projectId, file, revision))
				toast.error(api.writingErrorMessage(reason, $i18n));
		}
	}
	function refreshDictionaryProofreading(projectId: string) {
		if (alive && current?.id === projectId && sourceLoaded && /\.tex$/i.test(path))
			void loadProofreading(projectId, path, selected.revision);
	}
	function checkProofreading(project: api.WritingProject, source: api.Source) {
		if (project.editable === false || !/\.tex$/i.test(source.path)) return;
		const { id } = project, { path, revision } = source;
		if (proofreading?.projectId === id && proofreading.path === path && proofreading.revision === revision && proofreading.items !== null) return;
		const key = JSON.stringify([id, path, revision]);
		const existing = proofreadingJobs.get(key);
		if (existing) return existing;
		const request = proofreadingUpdates;
		const job = api.lint(token(), project, path).then(({ items }) => {
			if (request === proofreadingUpdates) updateProofreading(id, { path, revision, items });
		}).catch((reason) => {
			if (sameProofreadingFile(id, path, revision)) toast.error(api.writingErrorMessage(reason, $i18n));
		}).finally(() => proofreadingJobs.delete(key));
		proofreadingJobs.set(key, job);
		return job;
	}
	async function proofread() {
		proofreadingOpen = !proofreadingOpen;
		if (!proofreadingOpen) return;
		annotationsOpen = false;
		if (proofreadingList && !dirty) return;
		if (editable && selected && !busy && collaborationStatus !== 'reconnecting') {
			await run(async () => {
				await save();
				const source = current?.files.find((file) => file.path === path);
				if (source) await checkProofreading(current, source);
			});
		}
	}
	function showLint(lint: api.Lint) {
		if (!editor?.runCommand(showProofreading(lintKey(lint)))) editor?.focusPosition(lint.line, lint.column - 1);
	}
	const lintKey = (lint: api.Lint) => JSON.stringify([lint.rule, lint.span.char_start, lint.span.char_end]);
	function updateProofreadingMarks(view: typeof editor, id: string, source: api.Source, changed: boolean,
		snapshot: typeof proofreading, canEdit: boolean, translations: I18n) {
		if (view !== markedEditor || markedProject !== id) {
			markedEditor = view;
			markedProject = id;
			markedProofreading = undefined;
			view.dispatchEffect(setProofreading.of([]));
		}
		if (!snapshot || snapshot === markedProofreading || snapshot.projectId !== id ||
			snapshot.path !== source.path || snapshot.revision !== source.revision || snapshot.items === null || source.content === null) return;
		const sameRevision = markedProofreading?.revision === snapshot.revision;
		if (changed) {
			if (sameRevision) {
				markedProofreading = snapshot;
				view.dispatchEffect(retainProofreading.of(new Set(snapshot.items.map(lintKey))));
			}
			return;
		}
		markedProofreading = snapshot;
		const content = source.content;
		const offset = (value: number) => content.slice(0, value).replace(/\r\n?/g, '\n').length;
		view.dispatchEffect(setProofreading.of(snapshot.items.flatMap((lint) => {
			const span = texLintRange(content, lint);
			if (!span) return [];
			const { title, message } = describeTexLint(lint, translations);
			return [{
				key: lintKey(lint),
				from: offset(span.start), to: offset(span.end),
				title, kind: lint.kind, message,
				actions: canEdit ? [
					...texLintCorrections(lint).map((correction) => ({
						label: translations.t(correction.label, { text: correction.text }),
						replacement: correction.text,
						run: (from: number, to: number) => void run(() => correct(correction.text, from, to))
					})),
					...(lint.kind === 'Spelling' ? [{
						label: translations.t('Add to dictionary'), run: () => void run(() => dismissLint(lint, snapshot, 'dictionary'))
					}] : []),
					{ label: translations.t('Skip'), run: () => void run(() => dismissLint(lint, snapshot, 'skip')) }
				] : []
			}];
		})));
	}
	async function dismissLint(lint: api.Lint, snapshot: NonNullable<typeof proofreading>, action: 'skip' | 'dictionary') {
		const { projectId: id, path, revision } = snapshot;
		if (!editable || !sameProofreadingFile(id, path, revision)) return;
		editor?.focus();
		const request = ++proofreadingUpdates;
		const { items } = await api.dismissProofreading(token(), id, { path, revision }, lint, action);
		if (request === proofreadingUpdates) updateProofreading(id, { path, revision, items });
	}
	async function correct(text: string, from: number, to: number) {
		if (!editable || (activeCollaboration && !collaborationEditable)) return;
		if (collaboration) {
			await collaboration.correct(sourceOffset(from), sourceOffset(to), text);
			editor?.focus();
			return;
		}
		editor.replaceRange(text, from, to);
		editor.focus();
		await save();
	}
	async function openAssistant() {
		if (assistantOpen) { assistantOpen = false; return; }
		updateWritingSelection();
		range = selection.start !== selection.end || intent === 'edit' ? 'selection' : 'file';
		assistantOpen = true;
		annotationsOpen = false;
		if (intent === 'ask') { await openWritingDraft(); return; }
		if (modelProject !== current.id) {
			const id = current.id;
			models = []; model = ''; reasoningEffort = null;
			const catalog = await api.writingModels(token(), id);
			if (!alive || current?.id !== id) return;
			models = catalog.items;
			model = catalog.preferred ?? '';
			modelProject = id;
		}
		await tick();
		assistantInput?.focus();
	}
	function toggleAnnotations() {
		annotationsOpen = !annotationsOpen;
		if (annotationsOpen) { assistantOpen = proofreadingOpen = false; updateWritingSelection(); }
	}
	async function createAnnotation(content: string) {
		const projectId = current.id, filePath = path, sourceText = draft;
		const {start, end} = editorSelection();
		await save();
		const file = current?.id === projectId && current.files.find(item => item.path === filePath);
		if (!file || filePath !== path || file.content !== sourceText || start === end) {
			throw new Error('The source changed. Select the text again.');
		}
		return api.addWritingAnnotation(token(), projectId, {path: filePath, revision: file.revision, start, end}, content);
	}
	function annotationStart(item: api.WritingAnnotation) {
		if (!item.quote) return -1;
		if (draft.slice(item.start, item.end) === item.quote) return item.start;
		const before = draft.lastIndexOf(item.quote, item.start), after = draft.indexOf(item.quote, item.start);
		if (before < 0 || after < 0) return Math.max(before, after);
		return item.start - before <= after - item.start ? before : after;
	}
	function annotationAnchors(items: api.WritingAnnotation[]) {
		return items.flatMap((item) => {
			const start = annotationStart(item);
			return start < 0 ? [] : [{ id: item.id, from: editorOffset(start), to: editorOffset(start + item.quote.length) }];
		});
	}
	function annotationLine(item: api.WritingAnnotation) {
		const start = annotationStart(item);
		return start < 0 ? null : draft.slice(0, start).split('\n').length;
	}
	function locateAnnotation(item: api.WritingAnnotation) {
		activeAnnotation = item.id;
		const start = annotationStart(item);
		if (start < 0) {
			toast.info(tr('The selected text has changed in this version'));
			return;
		}
		editor.focusRange(editorOffset(start), editorOffset(start + item.quote.length));
	}
	function setIntent(next: typeof intent) {
		if (intent === next) return;
		intent = next;
		completion = null;
		if (next === 'ask' && selection.start === selection.end) range = 'file';
		if (next === 'ask') void openWritingDraft();
	}
	async function openWritingDraft() {
		const text = draft.slice(selection.start, selection.end);
		await tick();
		await writingConversation?.openDraft(text);
	}
	async function requestWriting(direct = false) {
		const id = current.id, file = path, wholeFile = range === 'file', question = instruction.trim();
		const followUp = answer ? {previous_question:previousQuestion, previous_answer:answer.slice(0, 24000)} : {};
		const changed = () => new Error('The document changed. Start the task again.');
		completion = null;
		writingRange = {start: selection.start, end: selection.end};
		try {
			await save();
			if (!writingRange || id !== current?.id || file !== path) throw changed();
			const sent = draft, {start, end} = wholeFile ? {start: 0, end: sent.length} : writingRange;
			writingRange = {start, end};
			const result = await api.suggest(token(), current, file, {
				start: [...sent.slice(0,start)].length, end: [...sent.slice(0,end)].length, model,
				instruction: question, intent, reasoning_effort: reasoningEffort ?? activeReasoning?.default ?? null,
				...followUp
			});
			if (!alive || id !== current?.id || file !== path) return;
			if ('answer' in result) { previousQuestion = question; answer = result.answer; instruction = ''; return; }
			if (!writingRange) throw changed();
			completion = {text: result.replacement, diff: result.diff, ...writingRange};
		} finally { writingRange = null; }
		if (direct) await applyCompletion();
	}
	async function applyCompletion() {
		if (!completion) return;
		const {text, start, end} = completion;
		completion = null;
		await correct(text, editorOffset(start), editorOffset(end));
	}
	function resetEditActions() { completion = null; }
	function edited() {
		if (selected && autosave) autosave.edit(selected, draft);
		else collaboration?.setValue(draft);
	}
</script>

<div class="flex h-full min-h-0" class:hidden={showHistory}>
	<LibraryWritingSidebar {group} templatesHref={templateLibraryHref} {templatesPage} {rows}
		projectId={current?.id} projectBytes={current?.size_bytes} {folderBytes} {busy} {storageRevision} {showOverview} {openProject}
		openTrash={() => { compactOpen.set(false); showTrash = true; }}>
		<LibraryWritingProjectMenu slot="actions" {group} disabled={busy} onCreate={requestCreate}
			onFiles={(files, directory) => void run(() => uploadProject(files, directory))} templatesCurrent={templatesPage} />
		<svelte:fragment slot="files">
		{#if current}
				{#key current.id}
					<div class="relative h-full min-h-0" bind:this={treeAnchor} data-writing-drop="tree" use:projectDrop>
						<LibraryWritingFileTree files={current.files} figures={current.figures} folders={current.folders} selected={path} folder={treeFolder} {editable} disabled={busy}
							portal={treePortal} openSource={openTreeSource} openFigure={openTreeFigure} onFolder={(folder) => treeFolder = folder}
							onDownload={downloadTreeFile} onAction={beginTreeAction}>
							<input type="file" multiple hidden accept=".tex,.bib,.bst,.sty,.cls,.txt,.csv,.dat,.clo,.def,.rtx,.bbl,.png,.jpg,.jpeg,.pdf" bind:this={sourcePicker}
								on:change={e => importPicked(e.currentTarget, treeFolder)} />
							{#if editable}<AttachmentUploadMenu disabled={busy} portal={treePortal} onNewFile={() => beginTreeAction('create')}
								onNewFolder={() => beginTreeAction('mkdir')} onFiles={() => sourcePicker.click()} />{/if}
						</LibraryWritingFileTree>
						{#if dropZone?.dataset.writingDrop === 'tree'}<UploadDropHint name={dropFolder || current.title} />{/if}
					</div>
				{/key}
			{/if}
		</svelte:fragment>
	</LibraryWritingSidebar>
	{#if templatesPage}
		<div class="flex min-h-0 min-w-0 flex-1 flex-col">
			{#if error}<pre role="alert" class="mx-3 mt-3 max-h-44 shrink-0 overflow-auto whitespace-pre-wrap rounded-lg bg-red-50 p-2 text-xs text-red-800 dark:bg-red-950 dark:text-red-200">{error}</pre>{/if}
			<slot />
		</div>
	{:else}
	<section class="writing-workspace flex min-h-0 min-w-0 flex-1 flex-col overflow-auto">
		<LibraryWorkspaceHeading title={current?.title ?? $i18n.t('All projects')} titleTooltip={current?.title}
			subtitle={group ? ($researchGroups.find(item => item.id === group)?.name ?? '') : $i18n.t('My library')} level="h1" standalone>
			<svelte:fragment slot="icon">
				{#if current}
					<button class="tool" type="button" disabled={busy} title={tr('Back to writing projects')} aria-label={tr('Back to writing projects')}
						on:click={showOverview}><ArrowLeft size={18} aria-hidden="true" /></button>
				{:else}
					<NotebookPen size={18} aria-hidden="true" />
				{/if}
			</svelte:fragment>
			<svelte:fragment slot="badge">
				{#if current && owner}
					<button type="button" class="grid size-8 shrink-0 place-items-center rounded-md hover:bg-gray-100 dark:hover:bg-gray-800 [@media(hover:hover)]:opacity-0 group-hover/heading-title:!opacity-100 focus-visible:!opacity-100"
						aria-label={tr('Rename project')} title={tr('Rename project')} disabled={busy}
						on:click={() => { if (current) manageProject(current, 'rename'); }}><Pencil size={16} aria-hidden="true" /></button>
				{/if}
			</svelte:fragment>
			<svelte:fragment slot="actions">
				{#if busy}<Spinner className="size-4" />{/if}
			</svelte:fragment>
		</LibraryWorkspaceHeading>
		{#if current}<div data-writing-project-context class="flex min-w-0 shrink-0 items-center justify-between gap-2 px-4 pb-1 md:px-6">
			<div class="flex min-w-0 flex-1 items-center gap-2">
				{#if !editable}<span class="text-xs text-gray-500">{tr('Read-only')}</span>{/if}
				<div class="min-w-0" data-writing-presence>
					{#key current.id}
						<LibraryWritingPresence projectId={current.id} userId={$user?.id}
							position={sourceLoaded && presencePosition?.path === path ? presencePosition : null}
							onPeers={(peers) => writingPeers = peers} onJump={navigateToPeer} />
					{/key}
				</div>
			</div>
					<div class="flex shrink-0 items-center gap-1">
						<button class="tool" disabled={busy || compiling || !entry} title={tr('Download PDF')} aria-label={tr('Download PDF')} on:click={() => compile(true)}><Download size={16}/></button>
						{#if owner}<button class="tool" disabled={busy} title={tr('Invite collaborators')} aria-label={tr('Invite collaborators')} on:click={() => { if (current) manageProject(current, 'share'); }}><UserRoundPlus size={16}/></button>{/if}
						{#if owner}<button class="tool" disabled={busy} title={tr('Move to Trash')} aria-label={tr('Move to Trash')} on:click={() => { if (current) manageProject(current, 'delete'); }}><Trash2 size={15}/></button>{/if}
					</div>
		</div>{/if}
		<div class="flex min-h-0 min-w-0 flex-1 flex-col px-4 pb-3 md:px-6" class:overflow-auto={!current}>
		{#if error}<pre role="alert" class="mb-2 max-h-44 shrink-0 overflow-auto whitespace-pre-wrap rounded-lg bg-red-50 p-2 text-xs text-red-800 dark:bg-red-950 dark:text-red-200">{error}</pre>{/if}
		{#if current}
			{#if $compact}
				<div class="flex shrink-0 flex-wrap items-center gap-1 border-t border-gray-100 py-2 dark:border-gray-850">
					<button type="button" class="tool" title={$i18n.t('File tree')} aria-label={$i18n.t('File tree')}
						aria-controls="library-writing-sidebar" aria-expanded={$compactOpen} on:click={() => compactOpen.set(true)}>
						<FolderTree size={16} aria-hidden="true" />
					</button>
					<SegmentedControl>
						<button type="button" aria-pressed={writingPane === 'source'} on:click={() => writingPane = 'source'}>{$i18n.t('TeX source')}</button>
						<button type="button" aria-pressed={writingPane === 'preview'} on:click={() => writingPane = 'preview'}>{$i18n.t('PDF preview')}</button>
					</SegmentedControl>
					{#if writingPane === 'source'}
						<button type="button" class="tool" aria-label={tr('Locate in PDF')} title={tr('Locate in PDF')} disabled={busy || !previewKey || !sourceLoaded || !path.toLowerCase().endsWith('.tex')} on:click={() => run(locateInPDF)}><ArrowRight size={16}/></button>
					{:else}
						<button type="button" class="tool" aria-label={tr('Locate in TeX source')} title={tr('Locate in TeX source')} disabled={busy || !previewKey || showLog} on:click={() => run(locateVisibleSource)}><ArrowLeft size={16}/></button>
					{/if}
				</div>
			{/if}
			<div class="relative flex min-h-0 flex-1 border-t border-gray-100 pt-2 dark:border-gray-850" bind:clientWidth={editorWidth} data-writing-drop="editor" use:projectDrop>
				{#if dropZone?.dataset.writingDrop === 'editor'}<UploadDropHint name={current.title} />{/if}
				<div class="flex min-h-0 min-w-0 flex-1 flex-col overflow-auto" class:hidden={$compact && writingPane !== 'source'}>
					{#if tabs.length}
						<div role="group" aria-label={tr('Open files')} class="flex shrink-0 items-stretch gap-1 overflow-x-auto border-b border-gray-200 dark:border-gray-800">
							{#each tabs as tab (tab.path)}
								<div class="flex h-8 shrink-0 items-center rounded-t-md text-xs text-gray-500 dark:text-gray-400"
									class:bg-gray-100={path === tab.path} class:dark:bg-gray-850={path === tab.path}>
									<button type="button" class="flex h-full max-w-48 items-center gap-1.5 rounded-tl-md px-2 hover:bg-gray-100 dark:hover:bg-gray-850"
										aria-current={path === tab.path || undefined} aria-label={tab.path} title={tab.path} disabled={busy}
										on:click={() => tab.figure ? openTreeFigure(tab.path) : openTreeSource(tab.path)}>
										<LibraryWritingFileIcon path={tab.path} figure={tab.figure} />
										<span class="truncate" class:font-semibold={path === tab.path}>{tab.path.split('/').at(-1)}</span>
										{#if dirtyTabs.has(tab.path) || (path === tab.path && dirty)}<span title={tr('Unsaved changes')} class="size-1.5 shrink-0 rounded-full bg-current"></span>{/if}
									</button>
									<button type="button" class="tool h-full shrink-0 px-1.5" title={tr('Close')}
										aria-label={tr('Close') + ' ' + tab.path} disabled={busy} on:click={() => closeTab(tab.path)}><X size={13} /></button>
								</div>
							{/each}
						</div>
					{/if}
					{#if selected}
					<div class="flex flex-wrap items-center justify-end gap-1 py-1">
						<span class="mr-auto text-xs text-gray-500">{tr(fileSaving ? 'Saving…' : dirty || dirtyTabs.has(path) ? 'Unsaved changes' : 'Saved')}</span>
						<button class="tool" title={tr('Save')} aria-label={tr('Save')} disabled={busy || (!dirty && !dirtyTabs.has(path))} on:click={() => run(save)}><Save size={16}/></button>
						<button type="button" class="tool relative" title={tr('Annotations')} aria-label={tr('Annotations')} aria-controls="writing-annotations"
							aria-pressed={annotationsOpen} disabled={!sourceLoaded} on:click={toggleAnnotations}><MessageSquareText size={16}/>
							{#if current.annotation_counts?.[path]}<span class="writing-count bg-gray-600 dark:bg-gray-600">{current.annotation_counts[path]}</span>{/if}
						</button>
						<button type="button" class="tool" title={tr('English proofreading')} aria-label={tr('English proofreading')}
							aria-controls="writing-proofreading" aria-pressed={proofreadingOpen}
							disabled={!proofreadingOpen && (busy || !sourceLoaded || !path.toLowerCase().endsWith('.tex') ||
								(!editable && !proofreadingList) || (!proofreadingList && !!activeCollaboration && collaborationStatus !== 'connected'))}
							on:click={proofread}><SpellCheck size={16} aria-hidden="true" /></button>
						<Tooltip content={tr('Writing dictionaries')} className="flex shrink-0">
							<button type="button" class="tool" aria-label={tr('Writing dictionaries')} aria-haspopup="dialog"
								aria-expanded={showDictionary} disabled={busy} on:click={() => showDictionary = true}>
								<BookOpen size={16} aria-hidden="true" />
							</button>
						</Tooltip>
						<Tooltip content={tr('AI writing')} className="flex shrink-0">
							<button type="button" class="tool" aria-label={tr('AI writing')} aria-expanded={assistantOpen}
								aria-controls="writing-assistant" disabled={busy || !editable || !sourceLoaded} on:click={() => run(openAssistant)}>
								<Sparkles size={16} aria-hidden="true" />
							</button>
						</Tooltip>
					</div>
					{#if activeCollaboration}
						{#if collaborationStatus !== 'connected' || recoveredDraft !== undefined}
							<div class="mb-2 flex shrink-0 items-center gap-2 text-xs text-gray-600 dark:text-gray-400" role="status">
								{#if collaborationStatus === 'connecting'}{$i18n.t('Connecting to collaboration')}
								{:else if collaborationStatus === 'reconnecting'}{$i18n.t('Reconnecting to collaboration')}
								{:else if collaborationStatus === 'unavailable'}{$i18n.t('Collaboration access is unavailable')}{/if}
								{#if recoveredDraft !== undefined}<button type="button" class="control" on:click={() => showRecoveredDraft = true}>{$i18n.t('View recovered draft')}</button>{/if}
							</div>
						{/if}
					{/if}
					{/if}
					<div class="min-h-56 flex-1 overflow-hidden rounded-lg border border-gray-200 dark:border-gray-800">
						{#if activeFigure}
							<div class="flex h-full min-h-56 items-center justify-center bg-gray-50 dark:bg-gray-900">
								{#if figurePending}<Spinner className="size-5" />
								{:else if figureError}<p role="alert" class="p-3 text-sm text-red-700 dark:text-red-300">{figureError}</p>
								{:else if figureUrl && /\.pdf$/i.test(activeFigure.path)}<iframe title={activeFigure.path} src={figureUrl} class="h-full min-h-56 w-full"></iframe>
								{:else if figureUrl}<img class="max-h-full max-w-full object-contain p-3" src={figureUrl} alt={activeFigure.path} />{/if}
							</div>
						{:else if selected}
						{#key JSON.stringify([current.id, path])}
							<CodeEditor id="library-writing-source" bind:this={editor} value={draft} lang={/\.(tex|sty|cls|clo|def|rtx|bbl)$/i.test(path) ? 'tex' : ''}
								ariaLabel={$i18n.t('TeX source')} wrapCode readOnly={sourceReadOnly}
								extraExtensions={writingExtensions} caretWidth={3}
								caretColor={ownWritingPresence ? presenceColor(ownWritingPresence.color) : undefined}
								onCursorPosition={(position) => { presencePosition = { path, ...position }; if (assistantOpen || annotationsOpen) updateWritingSelection(); }}
								onChange={(value) => { draft = value; edited(); }}
								onCompositionStart={() => collaboration?.startComposition()}
								onCompositionEnd={(value) => collaboration?.endComposition(value)} />
						{/key}
						{:else}<div class="grid h-full min-h-56 place-items-center bg-gray-50 text-sm text-gray-500 dark:bg-gray-900">{tr('No file open')}</div>{/if}
					</div>
					{#if annotationsOpen && current && selected}
						{#key JSON.stringify([current.id, path])}
							<LibraryWritingAnnotations projectId={current.id} {path} revision={selected.revision} {editable}
								active={activeAnnotation} line={annotationLine}
								onItems={(file, items) => { annotationItems = items; if (current.annotation_counts?.[file] !== items.length) current = {...current, annotation_counts: {...current.annotation_counts, [file]: items.length}}; }}
								quote={draft.slice(selection.start, selection.end)} create={createAnnotation} locate={locateAnnotation} close={() => annotationsOpen = false} />
						{/key}
					{/if}
					{#if proofreadingOpen && selected}
						<LibraryWritingProofreading items={proofreadingList} show={showLint} close={() => proofreadingOpen = false} />
					{/if}
				</div>
				<div bind:this={previewPane} class="relative flex min-h-0 min-w-0 flex-col" class:hidden={$compact && writingPane !== 'preview'}
					class:ml-4={!$compact} class:pl-4={!$compact}
					style:width={$compact ? '100%' : previewWidth ? `${Math.min(previewWidth, editorWidth - 260)}px` : '50%'}>
					{#if !$compact}
						<PanelResizeHandle value={previewWidth ? Math.min(previewWidth, editorWidth - 260) : editorWidth / 2} min={220}
							max={editorWidth - 260} direction={-1} defaultValue={editorWidth / 2}
							label={$i18n.t('Resize PDF preview')} onResize={(width) => previewPane.style.width = width + 'px'}
							onCommit={(width) => previewWidth = width} />
						<div role="group" aria-label="SyncTeX" class="absolute left-0 top-1/2 z-[31] flex w-7 -translate-x-1/2 -translate-y-1/2 flex-col overflow-hidden rounded-full border border-gray-200 bg-gray-50 text-gray-600 shadow-sm dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300">
							<button type="button" class="sync-arrow" aria-label={tr('Locate in PDF')} title={tr('Locate in PDF')}
								disabled={busy || !previewKey || !sourceLoaded || !path.toLowerCase().endsWith('.tex')} on:click={() => run(locateInPDF)}><ArrowRight size={15}/></button>
							<button type="button" class="sync-arrow" aria-label={tr('Locate in TeX source')} title={tr('Locate in TeX source')}
								disabled={busy || !previewKey || showLog} on:click={() => run(locateVisibleSource)}><ArrowLeft size={15}/></button>
						</div>
					{/if}
					<div class="flex flex-wrap items-center gap-1 pb-2">
						<select bind:value={entry} on:change={(event) => {entry = event.currentTarget.value; clearPreview(); void restorePreview();}} disabled={busy} class="control" aria-label={tr('Main file')}>{#each current.files.filter(f=>f.path.toLowerCase().endsWith('.tex')) as f}<option value={f.path}>{f.path}</option>{/each}</select>
						<button class="control inline-flex items-center gap-1" disabled={busy || compiling} on:click={() => compile()}>
							{#if compiling}<Spinner className="size-3.5" />{:else}<Play size={14} />{/if}{compileQueued ? tr('Queued') : tr('Compile')}
						</button>
						<div class="flex shrink-0 items-center gap-1">
							<button type="button" class="tool relative" title={tr('Compilation logs')} aria-label={tr('Compilation logs')} aria-pressed={showLog} disabled={!attemptedCompile} on:click={() => showLog = !showLog}>
								<FileText size={16} aria-hidden="true"/>{#if severeCount || ordinaryCount}<span class="writing-count {severeCount ? 'bg-red-700' : 'bg-amber-700'}">{severeCount || ordinaryCount}</span>{/if}
							</button>
							<button type="button" class="tool" bind:this={historyButton} title={tr('Version history')} aria-label={tr('Version history')} disabled={busy} on:click={openHistory}><History size={16} aria-hidden="true" /></button>
						</div>
					</div>
					{#if showLog}
						<div class="min-h-0 flex-1 overflow-auto rounded-lg bg-gray-50 p-3 dark:bg-gray-900" aria-label={$i18n.t('Compilation logs')}>
							<h2 class="mb-2 text-sm font-semibold">{$i18n.t('Compilation logs')}</h2>
							{#if compileError}<pre role="alert" class="whitespace-pre-wrap break-words text-xs text-red-700 dark:text-red-300">{compileError}</pre>{/if}
							{#each [true,false] as severe}
								{@const items = diagnostics.filter(issue => issue.severe === severe)}
								{#if items.length}<h3 class="mt-2 text-xs font-medium">{tr(severe ? 'Errors' : 'Warnings')} · {items.length}</h3>
									{#each items as issue}
										<details class="border-b border-gray-200 py-1 text-xs dark:border-gray-800">
											<summary class="cursor-pointer break-words {severe ? 'text-red-700 dark:text-red-300' : 'text-amber-800 dark:text-amber-300'}">{issue.message}</summary>
											{#if issue.path && issue.line}<button class="my-1 underline" on:click={() => jumpToSource(issue.path,issue.line,true)}>{issue.path}:{issue.line}</button>{/if}
											<pre class="whitespace-pre-wrap break-words">{issue.raw}</pre>
										</details>
									{/each}
								{/if}
							{/each}
							{#if compileLog}
								<details><summary class="cursor-pointer text-xs text-gray-600 dark:text-gray-300">{tr('Full compilation log')}</summary><pre class="mt-2 whitespace-pre-wrap break-words text-xs">{compileLog}</pre></details>
							{/if}
						</div>
					{/if}
					{#if url}<div class="min-h-0 w-full flex-1 overflow-hidden rounded-lg border border-gray-200 dark:border-gray-800" class:hidden={showLog} aria-label={tr('PDF preview')}>
						<PDFViewer bind:this={pdfViewer} {url} documentId={previewKey} className="h-full w-full" highlights={syncHighlight}
							onPdfPoint={(point) => void run(() => locateInSource(point))} />
					</div>
					{:else if !showLog}<div class="grid min-h-56 flex-1 place-items-center rounded-lg bg-gray-50 text-sm text-gray-500 dark:bg-gray-900">{tr('PDF preview')}</div>{/if}
				</div>
					{#if assistantOpen}
						<section id="writing-assistant" aria-label={tr('AI writing')} class="writing-assistant flex h-full min-h-0 shrink-0 flex-col gap-3 overflow-y-auto border-l border-gray-200 bg-white px-3 py-2 text-xs dark:border-gray-800 dark:bg-gray-900">
							<div class="flex items-center justify-between"><h2 class="text-sm font-medium">{tr('AI writing')}</h2><button type="button" class="tool" aria-label={tr('Close')} on:click={() => assistantOpen = false}><X size={15}/></button></div>
							<div class="flex flex-wrap items-center gap-2">
								<SegmentedControl>
									<button type="button" aria-pressed={intent === 'edit'} disabled={busy} on:click={() => setIntent('edit')}>{tr('Edit')}</button>
									<button type="button" aria-pressed={intent === 'ask'} disabled={busy} on:click={() => setIntent('ask')}>{tr('Ask')}</button>
								</SegmentedControl>
								{#if intent === 'edit'}<select class="control" bind:value={range} disabled={busy} aria-label={tr('Edit scope')}>
									<option value="selection">{tr(selection.start === selection.end ? 'At cursor' : 'Selected text')}</option>
									<option value="file">{tr('Current file')}</option>
								</select>{/if}
							</div>
							{#if intent === 'ask'}
								{#key current.id}<LibraryConversation bind:this={writingConversation} title={current.title}
									open={(m) => api.openWritingConversation(token(), current!.id, m)} />{/key}
							{:else}
							<form class="flex min-h-0 flex-1 flex-col gap-3" on:submit|preventDefault={() => run(requestWriting)}>
							<span class="truncate text-gray-500" title={path}>{path}{range === 'selection' ? ` · L${selectionFrom}${selectionTo === selectionFrom ? '' : `–${selectionTo}`}` : ''}</span>
							<div class="min-h-12 flex-1 overflow-y-auto">
							{#if completion}
								<div class="overflow-auto rounded-md border border-gray-200 font-mono text-xs dark:border-gray-800" aria-label={tr('Changes')}>
									{#each completion.diff as line}<pre class="whitespace-pre-wrap break-all px-2 py-0.5" class:diff-add={line.startsWith('+')} class:diff-remove={line.startsWith('-')}>{line}</pre>{:else}<p class="p-2">{tr('No changes')}</p>{/each}
								</div>
								<div class="flex gap-2"><button type="button" class="control" disabled={busy || !completion.diff.length} on:click={() => run(applyCompletion)}>{tr('Apply changes')}</button><button type="button" class="tool" on:click={() => completion = null}>{tr('Discard')}</button></div>
							{/if}
							</div>
							<div class="chat-composer-surface mb-1 flex shrink-0 flex-col gap-2 p-2">
								<textarea bind:this={assistantInput} bind:value={instruction} maxlength="2000" rows="5" class="block min-h-28 max-h-56 w-full resize-y bg-transparent px-2 py-1 text-sm leading-5 outline-none"
									aria-label={tr(intent === 'edit' ? 'Editing instruction' : 'Question')} placeholder={tr(intent === 'edit' ? 'Editing instruction' : 'Question')}></textarea>
								<div class="flex min-w-0 items-center gap-1.5">
									<fieldset disabled={busy || !models.length} class="min-w-0 flex-1 px-1">
										<ChatModelPicker id="writing" value={model} items={modelItems} className="w-72" triggerClassName="items-center text-xs font-medium"
											placeholder={tr(models.length ? 'Select a model' : 'No models available')} onSelect={(id) => { model = id; reasoningEffort = null; }} />
									</fieldset>
									{#if activeReasoning?.levels.length}
										<fieldset disabled={busy} class="max-w-[40%]">
											<Selector ariaLabel={tr('Thinking level')} value={reasoningEffort ?? activeReasoning.default ?? ''} items={effortItems} searchEnabled={false}
												triggerClassName="bg-transparent! px-1! py-1! [&_[data-select-value]]:text-xs" onSelect={(value) => reasoningEffort = value || null} />
										</fieldset>
									{/if}
									<button type="submit" title={tr(intent === 'edit' ? 'Generate suggestion' : 'Send')} aria-label={tr(intent === 'edit' ? 'Generate suggestion' : 'Send')}
										class="grid size-8 shrink-0 place-items-center rounded-full bg-black text-white disabled:bg-gray-200 disabled:text-gray-500 dark:bg-white dark:text-black dark:disabled:bg-gray-700 dark:disabled:text-gray-400" disabled={busy || !model || !instruction.trim()}><ArrowUp size={18}/></button>
								</div>
							</div>
							{#if intent === 'edit'}<button type="button" class="tool self-end text-xs" disabled={busy || !model || !instruction.trim()} on:click={() => run(() => requestWriting(true))}>{tr('Edit directly')}</button>{/if}
							</form>
							{/if}
						</section>
					{/if}
			</div>
		{:else}
			{#if $invitations.length}
				<section aria-labelledby="writing-invitations-title" class="mb-3 border-b border-gray-200 pb-2 dark:border-gray-800">
					<h2 id="writing-invitations-title" class="mb-1 text-sm font-medium">{tr('Writing invitations')}</h2>
					<ul class="divide-y divide-gray-100 dark:divide-gray-850">
						{#each $invitations as invitation (invitation.id)}
							<li class="flex min-h-9 items-center justify-between gap-2 py-1">
								<div class="min-w-0">
									<div class="break-words text-sm">{invitation.project_title}</div>
									<div class="break-words text-xs text-gray-500">{invitation.owner_name || tr('Unknown user')}</div>
								</div>
								<div class="flex shrink-0 gap-1">
									<button type="button" class="rounded-lg px-2.5 py-1 text-xs hover:bg-gray-100 disabled:opacity-40 dark:hover:bg-gray-850" disabled={busy} on:click={() => run(() => answerInvitation(invitation, 'reject'))}>{tr('Reject')}</button>
									<button type="button" class="inline-flex items-center gap-1 rounded-lg bg-gray-900 px-2.5 py-1 text-xs text-white disabled:opacity-50 dark:bg-white dark:text-gray-900" disabled={busy} on:click={() => run(() => answerInvitation(invitation, 'accept'))}>{#if decidingInvitation === invitation.id}<Spinner className="size-3" />{/if}{tr('Accept')}</button>
								</div>
							</li>
						{/each}
					</ul>
				</section>
			{/if}
			<LibraryWritingProjectList {rows} {busy} userId={$user?.id} open={openProject} canMove={destinations.length > 0}
				batch={batchProjects} manage={manageProject}>
				<LibraryWritingProjectMenu slot="create" {group} disabled={busy} onCreate={requestCreate}
					onFiles={(files, directory) => void run(() => uploadProject(files, directory))} />
			</LibraryWritingProjectList>
		{/if}
		</div>
	</section>
	{/if}
</div>
{#if showTrash}
	<LibraryWritingTrash {group} bind:show={showTrash} onChange={(restored) => { storageRevision++; if (restored) void run(list); }} />
{/if}
{#if showHistory && current}
	<LibraryWritingHistory project={current} peers={writingPeers} {busy} {editable} restoreError={error} onRestore={restoreHistory} onBack={closeHistory}
		onExit={() => tick().then(() => historyButton?.focus({ preventScroll: true }))} />
{/if}
{#if showDictionary && current}
	{#key current.id}
		<LibraryWritingDictionary bind:show={showDictionary} projectId={current.id} projectName={current.title}
			groupName={current.group_id ? $researchGroups.find(item => item.id === current.group_id)?.name ?? tr('Research group') : undefined}
			onChange={refreshDictionaryProofreading} />
	{/key}
{/if}
{#if showRecoveredDraft && recoveredDraft !== undefined}
	<Modal bind:show={showRecoveredDraft} size="md">
		<div class="space-y-3 p-5">
			<h2 class="text-base font-medium">{$i18n.t('Recovered draft')}</h2>
			<textarea readonly value={recoveredDraft} aria-label={$i18n.t('Recovered draft')} class="h-56 w-full rounded-lg border border-gray-200 bg-transparent p-3 font-mono text-sm dark:border-gray-800"></textarea>
			<div class="flex justify-end gap-2">
				<button type="button" class="control" on:click={() => showRecoveredDraft = false}>{$i18n.t('Close')}</button>
			</div>
		</div>
	</Modal>
{/if}
<ConfirmDialog bind:show={confirmTrash} title={$i18n.t('Move to Trash')}
	message={$i18n.t('Move {{name}} to Trash?', { name: managedProject?.title ?? '' })}
	confirmLabel={$i18n.t('Move to Trash')} onConfirm={() => { if (managedProject) void run(() => trashProject(managedProject!)); }} />
<WorkspaceFileDialog bind:show={treeDialog} action={treeAction} directory={treeDirectory}
	entry={treeEntry && {path: treeEntry.path, name: treeEntry.path.split('/').at(-1)!, type: treeEntry.directory ? 'directory' : 'file', size: null}}
	savePath={(destination) => changeTree(treeAction, destination)} />
<ConfirmDialog bind:show={confirmEntryDelete} title={tr('Delete')}
	message={$i18n.t(treeEntry?.directory ? 'Delete “{{name}}” and all its contents?' : 'Delete “{{name}}”?', { name: treeEntry?.path ?? '', interpolation: { escapeValue: true } })}
	confirmLabel={tr('Delete')} onConfirm={() => changeTree('delete')} />
<Modal bind:show={showing} size="sm">
	<form class="space-y-3 p-4 text-sm" on:submit|preventDefault={() => run(submit)}>
		<h2 class="font-semibold">{tr(modal === 'create' ? 'Create project' : modal === 'move' ? 'Move to research group' : modal === 'rename' ? 'Rename project' : 'Invite collaborators')}</h2>
		{#if modal === 'share'}
			<p>{managedProject?.title}</p>
			<MemberSelector includeGroups={false} bind:userIds={members} loadUsers={sharingPage}
				initialUserPage={{
					users: sharing.candidates.map(shareUser),
					total: sharing.total,
					selected: sharing.selected.map((selection) => ({
						...shareUser(selection),
						detail: tr(selection.status === 'pending' ? 'Awaiting acceptance' : 'Accepted')
					}))
				}} />
		{:else if modal === 'move'}
			<p>{managedProject?.title}</p>
			<Selector bind:value={destinationGroup} items={destinations} ariaLabel={tr('Research group')}
				placeholder={tr('Choose a research group')} searchPlaceholder={tr('Search research groups')} />
			<p class="text-gray-500">{tr('Group members will be able to view this project. Invited collaborators keep their editing access.')}</p>
		{:else if modal === 'rename'}<input class="control w-full" aria-label={tr('Project name')} bind:value={input} maxlength="200" required />{/if}
		{#if modal === 'create'}
			{#if selectedTemplate}
				<label class="block space-y-1">
					<span>{tr('Template')}</span>
					<input class="control block w-full" readonly value={tr(selectedTemplate.name)} />
				</label>
			{:else if templateError}
				<p role="alert" class="text-red-600">{tr(templateError)}</p>
			{:else if selectedTemplateId}
				<p role="status" class="flex items-center gap-2 text-gray-500"><Spinner className="size-4" />{tr('Loading')}</p>
			{/if}
			<label class="block space-y-1">
				<span>{tr('Project name')}</span>
				<input class="control block w-full" bind:value={input} maxlength="200" required />
			</label>
		{/if}
		{#if error}<p role="alert" class="text-red-600">{error}</p>{/if}
		<div class="flex justify-end gap-2">
			<button type="button" class="control" on:click={() => showing = false}>{tr('Cancel')}</button>
			<button class="control font-medium" disabled={busy || (modal === 'create' && (!input.trim() || (selectedTemplateId && !selectedTemplate))) || (modal === 'move' && !destinationGroup) || (modal === 'rename' && (!input.trim() || input.trim() === managedProject?.title))}>
				{$i18n.t(modal === 'create' ? 'Create' : modal === 'move' ? 'Move' : 'Save')}
			</button>
		</div>
	</form>
</Modal>
<style>
	:global(.dark) .writing-workspace { --writing-presence-lightness: 72%; --writing-presence-tint: 16%; --writing-owner-color-weight: 100%; }
	.writing-assistant { width: clamp(16rem, 27%, 23rem); }
	.writing-count { position:absolute; top:-.25rem; right:-.25rem; min-width:1rem; border-radius:999px; padding:0 .25rem; text-align:center; font-size:10px; font-weight:600; line-height:1rem; color:white; }
	@container writing (max-width: 1079px) {
		.writing-assistant { position:absolute; z-index:31; inset-block:0; right:0; width:min(23rem,100%); box-shadow:-4px 0 12px rgb(0 0 0/.07); }
	}
	[data-writing-drop="editor"] { container:writing / inline-size; }
	.diff-add { background:rgb(34 197 94/.12); }
	.diff-remove { background:rgb(239 68 68/.12); }
	.tool,.control { border-radius:.5rem; padding:.35rem .5rem; }
	.tool { display:inline-flex; align-items:center; justify-content:center; min-height:32px; min-width:32px; }
	.control { background:rgb(128 128 128/.09); font-size:.8rem; }
	.tool:hover,.control:hover { background:rgb(128 128 128/.16); }
	.sync-arrow { display:grid; height:1.75rem; place-items:center; }
	.sync-arrow:hover:not(:disabled) { background:rgb(128 128 128/.16); }
	.sync-arrow:focus-visible { outline:2px solid var(--color-blue-600); outline-offset:-3px; border-radius:999px; }
	:global(.dark) .sync-arrow:focus-visible { outline-color:var(--color-blue-400); }
	.tool[aria-pressed="true"], .tool[aria-expanded="true"] { color:var(--color-blue-600); }
	:global(.dark) .tool[aria-pressed="true"], :global(.dark) .tool[aria-expanded="true"] { color:var(--color-blue-400); }
	button:disabled { opacity:.45; }
</style>
