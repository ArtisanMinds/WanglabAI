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
	import Check from 'lucide-svelte/icons/check';
	import FileText from 'lucide-svelte/icons/file-text';
	import MessageSquareText from 'lucide-svelte/icons/message-square-text';
	import { saveDownload } from '$lib/apis/files';
	import Selector from '$lib/components/common/Selector.svelte';
	import MemberSelector from '$lib/components/workspace/common/MemberSelector.svelte';
	import type { LibraryGroup } from '$lib/apis/library';
	import * as api from '$lib/apis/library/writing';
	import LibraryConversation from './LibraryConversation.svelte';
	import { describeTexLint, texDiagnostics, texErrorSummary, texLintCorrections, texLintRange } from '$lib/utils/libraryTex';
	import Modal from '$lib/components/common/Modal.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import AttachmentUploadMenu from '$lib/components/common/AttachmentUploadMenu.svelte';
	import WorkspaceFileDialog from '$lib/components/projects/WorkspaceFileDialog.svelte';
	import WorkspaceFileMenu from '$lib/components/projects/WorkspaceFileMenu.svelte';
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
	let refreshingFiles = false;
	let writingPane: 'source' | 'preview' = 'source';
	let editorWidth = 0;
	let previewWidth = 0;
	let previewPane: HTMLDivElement;
	let sourcePicker: HTMLInputElement;
	let sourceFolderPicker: HTMLInputElement;
	let members: string[] = [], viewers: string[] = [];
	let sharing: Awaited<ReturnType<typeof api.projectSharing>>;
	let sharedUsers: Record<string, { id: string; name: string; email: string; detail?: string }> = {};
	let busy = false, alive = true, error = '';
	let accessRequest = 0;
	let proofreading: (ProofreadingSnapshot & { projectId: string }) | undefined;
	let proofreadingUpdates = 0;
	let markedProofreading: typeof proofreading;
	let markedEditor: typeof editor;
	let markedProject = '';
	const proofreadingJobs = new Map<string, Promise<void>>();
	let limits: api.WritingLimits | undefined;
	let mounted = false;
	let assistantOpen = false;
	let annotationsOpen = false, proofreadingOpen = false;
	let annotationItems: api.WritingAnnotation[] = [], activeAnnotation = '';
	const annotationMarks = writingAnnotations((id) => activeAnnotation = id);
	let writingConversation: LibraryConversation;
	let selection = {start: 0, end: 0};
	let selectionFrom = 1, selectionTo = 1;
	function updateWritingSelection() {
		selection = editorSelection();
		selectionFrom = draft.slice(0, selection.start).split('\n').length;
		selectionTo = selectionFrom + draft.slice(selection.start, selection.end).split('\n').length - 1;
	}
	let storageRevision = 0;
	let selectedTemplateId = '', selectedTemplate: api.WritingTemplate | undefined, templateError = '';
	let diagnostics: ReturnType<typeof texDiagnostics> = [];
	let compileError = '', compileLog = '';
	let showLog = false, attemptedCompile = false, compiling = false, compileQueued = false;
	let activeCompile: Promise<true | string | undefined> | undefined;
	$: severeCount = diagnostics.filter(item => item.severe).length + Number(!!compileError);
	$: ordinaryCount = diagnostics.filter(item => !item.severe).length;
	let pdf: Blob | null = null, url = '', previewEntry = '', previewKey = '';
	let previewRestore: AbortController | undefined;
	let previewRevisions = '';
	function revisionsOf(project: api.WritingProject) {
		return JSON.stringify([...project.files, ...project.figures].map(f => [f.path, f.revision]).sort(([a],[b]) => String(a).localeCompare(String(b))));
	}
	let pdfViewer: PDFViewer;
	let syncRequest = 0;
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
	let recoveredDraftKey = '';
	$: selected = current?.files.find(f => f.path === path);
	$: activeFigure = current?.figures?.find(f => f.path === path);
	$: mainFiles = current ? [...current.files, ...current.figures].filter(file => /\.tex$/i.test(file.path)) : [];
	$: loadFigure(current?.id, activeFigure);
	$: dirtyTabs = new Set(autosaveRevision >= 0 ? tabs.filter(tab => autosave?.isDirty(tab.path)).map(tab => tab.path) : []);
	$: sourceLoaded = !!selected && selected.content !== null;
	$: dirty = sourceLoaded && draft !== selected.content;
	$: fileSaving = collaborationSaving || (autosaveRevision >= 0 && autosave?.isSaving(path));
	$: editable = current?.editable === true;
	$: sharedEditing = Boolean(current?.group_id || current?.shared);
	const focusableSource = EditorView.contentAttributes.of({ tabindex: '0' });
	const deferredPaste = deferredWritingPaste(() => !!activeCollaboration && !collaborationEditable && collaborationStatus !== 'unavailable');
	$: sourceReadOnly = !editable || (busy && !refreshingFiles) || !sourceLoaded || (!!activeCollaboration && !collaborationEditable);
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
	$: recoveredDraft = recoveredDrafts.get(JSON.stringify([current?.id, path]));
	$: displayedRecoveredDraft = recoveredDrafts.get(recoveredDraftKey);
	$: removedDraftPaths = current ? [...recoveredDrafts.keys()].flatMap(key => {
		const [id, filePath] = JSON.parse(key) as [string, string];
		return id === current.id && !current.files.some(file => file.path === filePath) ? [filePath] : [];
	}) : [];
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
		activeCompile = undefined; compiling = false; compileQueued = false; syncRequest++;
		compileLog = ''; compileError = ''; diagnostics = [];
		showLog = false; attemptedCompile = false;
		if (url) URL.revokeObjectURL(url);
		pdf = null; url = ''; previewEntry = ''; previewKey = '';
		syncHighlight = [];
		clearTimeout(pdfHighlightTimer);
	}
	async function readOpenProject(id: string) {
		const request = ++accessRequest;
		const stillOpen = () => alive && current?.id === id && request === accessRequest;
		try {
			const project = await api.projectFiles(token(), id);
			return stillOpen() ? project : undefined;
		} catch (reason) {
			if (!stillOpen()) return;
			if (reason?.status !== 403 && reason?.status !== 404) throw reason;
			removeRow(id);
		}
	}
	function applyAccess(project: api.WritingProject) {
		if ((project.editable === true) === (current?.editable === true)) return false;
		if (project.editable !== true) {
			syncCollaboration();
			for (const [key, edits] of collaborationEdits) {
				if (JSON.parse(key)[0] !== project.id) continue;
				const pending = edits.at(-1);
				if (pending) recoveredDrafts = new Map(recoveredDrafts).set(key, pending.after);
				collaborationEdits.delete(key);
			}
			assistantOpen = false;
			showDictionary = false;
			treeDialog = false;
			confirmEntryDelete = false;
		}
		// The snapshot carries no contents; keep the sources already read at the same revision.
		const loaded = new Map(current.files.map(file => [file.path, file]));
		adopt({ ...project, files: project.files.map(file => {
			const old = loaded.get(file.path);
			return old?.revision === file.revision && old.content !== null ? old : file;
		}) }, path);
		return true;
	}
	async function syncOpenAccess(id: string) {
		try {
			const project = await readOpenProject(id);
			if (project && !applyAccess(project) && project.editable !== true) updateOpenFiles(project);
		} catch (reason) {
			if (alive && current?.id === id) error = api.writingErrorMessage(reason, $i18n);
		}
	}
	const stopAccessWatch = invitations.onAccessChange(() => {
		if (current) void syncOpenAccess(current.id);
		list().catch((reason) => { if (alive) error = api.writingErrorMessage(reason, $i18n); });
		if (showing && modal === 'share' && managedProject) refreshSharing(managedProject.id)
			.catch((reason) => { if (alive) error = api.writingErrorMessage(reason, $i18n); });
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
			if (!current || !entry || templatesPage || showing || showHistory || showTrash || showDictionary || showRecoveredDraft || confirmTrash ||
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
		path = tab?.path ?? '';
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
	function openReferencedFile(filePath: string, line?: number, workspaceRoot?: string) {
		const prefix = workspaceRoot ? `${workspaceRoot.replace(/\/+$/, '')}/` : null;
		const relative = (prefix && filePath.startsWith(prefix) ? filePath.slice(prefix.length) : filePath).replace(/^(?:\.\/)+/, '');
		if (current?.figures.some(figure => figure.path === relative)) openTreeFigure(relative);
		else return jumpToSource(relative, line ?? 1);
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
		if (!projectId || !figure || figure.download_only) return;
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
		collaborationSaving = false;
		if (!source) return;
		const sameFile = () => alive && current?.id === source.id && path === source.path && !templatesPage;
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
				if (value === 'unavailable') {
					editor?.runCommand(clearDeferredWritingPaste);
					void syncOpenAccess(source.id);
				}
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
		autosave = item.group_id || item.shared || item.editable !== true ? undefined : new PersonalWritingAutosave(
			source => persist(source, item.id),
			(reason, filePath) => { error = api.writingErrorMessage(reason, $i18n, filePath); },
			() => { autosaveRevision++; }
		);
		entry = sameProject && [...item.files, ...item.figures].some(f => f.path === entry) ? entry :
			item.entry || item.files.find(f => f.path.toLowerCase().endsWith('.tex'))?.path || '';
		const changedPreview = !sameProject || entry !== previousEntry;
		if (changedPreview) clearPreview();
		current = item;
		updateRow(item);
		if (item.figures.some(figure => figure.path === (file || entry))) openTreeFigure(file || entry);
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
		accessRequest++;
		if (showHistory) clearHistoryLocation();
		current = null;
		showDictionary = false;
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
		if (action === 'dictionary') {
			showDictionary = true;
		} else if (action === 'share') {
			void run(async () => {
				sharing = await api.projectSharing(token(), project.id, '', 0, 30);
				members = sharing.members;
				viewers = sharing.selected.filter((item) => item.permission === 'read').map((item) => item.user_id);
				sharedUsers = Object.fromEntries(sharing.selected.map((item) => [item.user_id, sharedUser(item)]));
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
	function sharedUser(selection: api.WritingShareSelection) {
		return { ...shareUser(selection), detail: tr(selection.status === 'pending' ? 'Awaiting acceptance' : 'Accepted') };
	}
	// An invitee's answer updates the open dialog; members the owner added or removed meanwhile stay as chosen.
	async function refreshSharing(id: string) {
		const result = await api.projectSharing(token(), id, '', 0, 1);
		if (!showing || modal !== 'share' || managedProject?.id !== id) return;
		const answered = new Set(result.members);
		members = members.filter((uid) => answered.has(uid) || !sharedUsers[uid]?.detail);
		for (const item of result.selected) if (members.includes(item.user_id)) sharedUsers[item.user_id] = sharedUser(item);
	}
	function setPermission(id: string, permission: api.WritingSharePermission) {
		viewers = permission === 'read' ? [...viewers, id] : viewers.filter((uid) => uid !== id);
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
		if (alive && current?.id === projectId &&
			(!file.revision || current.files.some(item => item.path === file.path && item.revision <= saved.revision)))
			return applySavedSource(file, saved);
		return { ...file, revision: saved.revision };
	}
	function openHistory() {
		error = '';
		const url = new URL($page.url);
		url.searchParams.set('history', current.id);
		pushState(url, { ...$page.state, writingHistoryId: current.id, writingHistoryFromEditor: true });
	}
	function closeHistory() {
		if ($page.state.writingHistoryFromEditor) window.history.back();
		else clearHistoryLocation();
	}
	function clearHistoryLocation() {
		const url = new URL(location.href);
		url.searchParams.delete('history');
		const { writingHistoryId, writingHistoryFromEditor, ...state } = $page.state;
		replaceState(url, state);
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
		if (current?.editable !== true) return;
		if (collaboration) { await collaboration.save(); return; }
		await autosave?.save(path);
	}
	const parentFolder = (path: string) => path.split('/').slice(0, -1).join('/');
	const withinEntry = (path: string, item: TreeEntry) => path === item.path || (item.directory && path.startsWith(item.path + '/'));
	function openRecoveredDraft(filePath: string) {
		recoveredDraftKey = JSON.stringify([current?.id, filePath]);
		showRecoveredDraft = true;
	}
	function refreshFiles() {
		if (!current) return;
		const id = current.id;
		void run(async () => {
			refreshingFiles = true;
			try {
				const snapshot = await readOpenProject(id);
				if (snapshot && !applyAccess(snapshot)) updateOpenFiles(snapshot);
			} finally { refreshingFiles = false; }
		});
	}
	function updateOpenFiles(snapshot: api.WritingProject) {
		const id = snapshot.id;
		const previousSources = new Map(current.files.map(file => [file.path, file]));
		const latestPaths = new Set(snapshot.files.map(file => file.path));
		const figurePaths = new Set(snapshot.figures.map(figure => figure.path));
		const previousActive = previousSources.get(path);
		const activeTab = tabs.findIndex(tab => tab.path === path);
		const survives = (tab: FileTab) => (tab.figure ? figurePaths : latestPaths).has(tab.path);
		const fallbackTab = tabs.slice(activeTab + 1).find(survives) ?? tabs.slice(0, activeTab).reverse().find(survives);
		for (const file of current.files) {
			if (latestPaths.has(file.path)) continue;
			const key = JSON.stringify([id, file.path]);
			const pending = key === collaborationKey ? collaboration?.pendingEdits : collaborationEdits.get(key);
			const unsaved = file.path === path && dirty ? draft :
				autosave?.isDirty(file.path) ? autosave.content(file) : pending?.at(-1)?.after;
			if (unsaved !== undefined) recoveredDrafts = new Map(recoveredDrafts).set(key, unsaved);
			if (key === collaborationKey) syncCollaboration();
			collaborationEdits.delete(key);
			autosave?.forget(file.path);
			cursors.delete(file.path);
		}
		let size = snapshot.size_bytes;
		const files = snapshot.files.map(file => {
			const old = previousSources.get(file.path);
			if (!old) return file;
			if (old.revision > file.revision) size += (old.size_bytes ?? 0) - (file.size_bytes ?? 0);
			if (old.revision > file.revision || (old.revision === file.revision && old.content !== null) ||
				(old === previousActive && sourceLoaded && (activeCollaboration || dirty)) || autosave?.isDirty(file.path))
				return old;
			return file;
		});
		if (size !== current.size_bytes) storageRevision++;
		current = { ...current, files, figures: snapshot.figures, folders: snapshot.folders,
			annotation_counts: snapshot.annotation_counts, size_bytes: size, updated_at: Math.max(current.updated_at, snapshot.updated_at) };
		updateRow(current);
		tabs = tabs.filter(survives);
		const folderPaths = new Set<string>();
		for (const filePath of [...latestPaths, ...figurePaths, ...(snapshot.folders ?? []).map(folder => folder + '/')]) {
			for (let folder = parentFolder(filePath); folder; folder = parentFolder(folder)) folderPaths.add(folder);
		}
		while (treeFolder && !folderPaths.has(treeFolder)) treeFolder = parentFolder(treeFolder);
		if (!latestPaths.has(entry) && !figurePaths.has(entry)) entry = snapshot.entry || '';
		if (path && !latestPaths.has(path) && !figurePaths.has(path)) {
			const pane = writingPane;
			if (fallbackTab?.figure) { activateTab(fallbackTab); draft = ''; }
			else select(files.find(file => file.path === (fallbackTab?.path ?? entry)) ?? files[0]);
			writingPane = pane;
		} else {
			const active = files.find(file => file.path === path);
			if (active && active !== previousActive) {
				if (active.content === null) void loadSource(id, active);
				else draft = active.content;
			}
		}
	}
	async function downloadTreeFile(filePath: string, directory = false) {
		const project = current;
		if (!project) return;
		const name = filePath.split('/').at(-1)!;
		try {
			if (directory) {
				await downloadSources(project, filePath);
				return;
			}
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
		if (!current || !editable || !picked.length) return;
		const projectId = current.id;
		const targets = picked.map(({file, relativePath}) => ({file, target: [folder, relativePath].filter(Boolean).join('/')}));
		const replacements = targets.filter(({target}) => [...current.files, ...current.figures].some(item => item.path === target));
		if (replacements.length && !window.confirm([tr('Replace these files?'), ...replacements.map(item => item.target)].join('\n'))) return;
		if (replacements.length) {
			if (autosave) await autosave.saveAll();
			else if (collaboration?.hasLocalChanges) await collaboration.save();
		}
		const failures: string[] = [];
		let imported = 0;
		for (const {file, target} of targets) {
			if (!alive || current?.id !== projectId || !editable) break;
			try {
				if (limits && file.size > limits.upload_bytes) throw api.writingLimit('upload_bytes', limits.upload_bytes, file.size, target);
				const previous = [...current.files, ...current.figures].find(item => item.path === target);
				const saved = await api.uploadProjectFile(token(), projectId, target, previous?.revision ?? 0, file);
				if (!alive || current?.id !== projectId) return;
				const uploaded = saved.file;
				const files = current.files.filter(item => item.path !== target);
				const figures = current.figures.filter(item => item.path !== target);
				if ('content' in uploaded) files.push(uploaded);
				else figures.push(uploaded);
				current = {...current, files, figures, size_bytes: saved.size_bytes, updated_at: saved.updated_at};
				updateRow(current);
				storageRevision++;
				if ('content' in uploaded) void checkProofreading(current, uploaded);
				tabs = tabs.map(tab => tab.path === target ? {...tab, figure: !('content' in uploaded)} : tab);
				if (target === path) {
					if ('content' in uploaded) select(uploaded);
					else openTreeFigure(target);
				}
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
			await api.shareProject(token(), managedProject.id, members, viewers.filter((id) => members.includes(id)));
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
	function compile(download = false, forSync = false) {
		if (activeCompile) return activeCompile;
		if (!current || !entry || busy) return;
		const task = activeCompile = compilePreview(current.id, entry, download, forSync);
		void task.then(() => { if (activeCompile === task) activeCompile = undefined; });
		return task;
	}
	async function compilePreview(projectId: string, mainFile: string, download: boolean, forSync: boolean) {
		compiling = true; error = '';
		previewRestore?.abort();
		const controller = previewRestore = new AbortController();
		const stillCompiling = () => !controller.signal.aborted && alive && current?.id === projectId && mainFile === entry;
		const saveBeforeCompile = current?.editable === true;
		let prepared = false;
		try {
			if (saveBeforeCompile) {
				if (autosave) await autosave.saveAll();
				else await save();
			} else {
				const snapshot = await readOpenProject(projectId);
				if (!snapshot || !stillCompiling()) return;
				if (!applyAccess(snapshot)) updateOpenFiles(snapshot);
			}
			if (!stillCompiling() || !current) return;
			prepared = true;
			const item = current;
			const cachedKey = pdf && previewEntry === mainFile ? previewKey : '';
			const canReuseLocalPDF = cachedKey && saveBeforeCompile && !item.group_id && !item.shared && previewRevisions === revisionsOf(item);
			if (!download || !canReuseLocalPDF) {
				let waiting = true;
				const queue = setInterval(() => api.compileQueued(token(), projectId, mainFile, controller.signal)
					.then(queued => { if (waiting && stillCompiling()) compileQueued = queued; }, () => {}), 2000);
				const result = await api.compile(token(), item, mainFile, cachedKey, controller.signal)
					.finally(() => { waiting = false; if (stillCompiling()) compileQueued = false; clearInterval(queue); });
				if (!stillCompiling()) return;
				if (result) displayPDF(result, item, mainFile);
			}
			if (download && pdf) await saveDownload(pdf, item.title + '.pdf');
			return true as const;
		} catch (cause) {
			if (!stillCompiling() || !current) return;
			const message = api.writingErrorMessage(cause, $i18n);
			if (!prepared) { if (!forSync) error = message; return message; }
			compileLog = message.includes('\n') ? message : '';
			diagnostics = texDiagnostics(message, current.files.map(f => f.path));
			compileError = diagnostics.some(d => d.severe) ? '' : tr(texErrorSummary(message));
			previewKey = '';
			if (download) showLog = true;
			return compileError || tr('TeX compilation failed');
		} finally {
			if (previewRestore === controller) compiling = false;
			if (prepared && stillCompiling() && current) {
				attemptedCompile = true;
				if (saveBeforeCompile) {
					const source = current.files.find(file => file.path === path && /\.tex$/i.test(path)) ??
						current.files.find(file => file.path === mainFile);
					if (source) void checkProofreading(current, source);
				}
			}
		}
	}
	async function downloadSources(project: api.ProjectRow, folder?: string) {
		if (project.id === current?.id && current.editable) await (autosave ? autosave.saveAll() : save());
		const blob = await api.downloadSources(token(), project.id, folder);
		await saveDownload(blob, (folder ? folder.split('/').at(-1) : project.title) + '.zip');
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
	async function jumpToSource(filePath: string, line: number, expected?: {revision: number; active: () => boolean}) {
		if (!current) return;
		const project = current.id;
		const active = () => alive && current?.id === project && (expected?.active() ?? true);
		const source = current.files.find(file => file.path === filePath);
		if (!source && !expected) return;
		if (source?.content == null || (expected && source.revision !== expected.revision)) {
			const loaded = await api.source(token(), project, filePath);
			if (!active() || (source && !current.files.includes(source))) return;
			if (expected && loaded.revision !== expected.revision) {
				toast.warning(tr('Compile to update source and PDF positions'));
				return;
			}
			current = {...current, files: source ? current.files.map(file => file === source ? loaded : file) : [...current.files, loaded]};
			if (path === filePath) select(loaded);
		}
		openTreeSource(filePath);
		await tick();
		if (!active() || !editor || path !== filePath) return;
		const lines = draft.replace(/\r\n?/g, '\n').split('\n');
		const target = Math.min(Math.max(1, line), lines.length);
		const start = lines.slice(0, target - 1).reduce((offset, text) => offset + text.length + 1, 0);
		const end = start + lines[target - 1].length;
		editor.focusRange(start, end);
		clearTimeout(sourceHighlightTimer);
		sourceHighlightTimer = setTimeout(() => {
			const range = editor?.getSelection();
			if (active() && range?.start === start && range.end === end && path === filePath && editor.hasFocus())
				editor.focusRange(start, start);
		}, 1800);
	}
	type SyncRequest = {path: string; line: number; text: string} | {page: number; x: number; y: number};
	function locateInPDF(line?: number) {
		if (!sourceLoaded || !selected?.path.toLowerCase().endsWith('.tex')) return;
		const range = editor?.getSelection();
		if (line === undefined && range) {
			const offset = range.direction === 'backward' ? range.start : range.end;
			line = draft.replace(/\r\n?/g, '\n').slice(0, offset).split('\n').length;
		}
		if (line !== undefined) void locate({path: selected.path, line, text: draft});
	}
	function locateVisibleSource() {
		const point = pdfViewer?.currentPdfPoint();
		if (point) void locate(point);
	}
	async function locate(request: SyncRequest) {
		if (!current || !entry || busy || showHistory) return;
		const projectId = current.id, mainFile = entry, sequence = ++syncRequest;
		const active = () => alive && current?.id === projectId && entry === mainFile && syncRequest === sequence && !showHistory &&
			(!('path' in request) || (path === request.path && draft === request.text));
		const dirtySources = () => dirty || autosave?.dirty;
		const ensureCompiled = async (task = compile(false, true)) => {
			const result = await task;
			if (!active()) return false;
			if (typeof result === 'string') toast.error(result);
			return result === true;
		};
		const lookup = () => 'path' in request
			? api.locateWritingPDF(token(), projectId, mainFile, previewKey, {path: request.path, line: request.line},
				current.files.find(file => file.path === request.path)!.revision)
			: api.locateWritingSource(token(), current, mainFile, previewKey, request);
		try {
			let rebuilt = !!activeCompile;
			if (activeCompile && !await ensureCompiled(activeCompile)) return;
			if (dirtySources() || !previewKey) {
				if (!await ensureCompiled()) return;
				rebuilt = true;
			}
			if (!active() || dirtySources()) return;
			let matchedUrl = url;
			let response: Awaited<ReturnType<typeof lookup>>;
			try { response = await lookup(); }
			catch (reason) {
				if (reason?.status !== 409 || rebuilt) throw reason;
				if (!active() || !await ensureCompiled() || dirtySources()) return;
				matchedUrl = url;
				response = await lookup();
			}
			if (!active() || dirtySources() || url !== matchedUrl) return;
			const {position} = response;
			if (!position) {
				toast.info(tr('path' in request ? 'No matching PDF position' : 'No matching TeX source position'));
				return;
			}
			if ('path' in position) {
				await jumpToSource(position.path, position.line, {revision: position.revision, active: () => active() && !dirtySources()});
				return;
			}
			writingPane = 'preview';
			showLog = false;
			await tick();
			if (!active() || !await pdfViewer?.waitForDocument(matchedUrl) || !active() || url !== matchedUrl) return;
			const rect = await pdfViewer.pagePointRect(position.page, position.left, position.bottom - position.height,
				Math.max(8, position.width), Math.max(6, position.height));
			if (!rect || !active() || url !== matchedUrl) return;
			clearTimeout(pdfHighlightTimer);
			syncHighlight = [{id: 'synctex', rects: [rect], color: 'blue', interactive: false}];
			pdfHighlightTimer = setTimeout(() => syncHighlight = [], 1800);
			await pdfViewer.revealRegion(rect);
		} catch (reason) {
			if (active()) toast.error(api.writingErrorMessage(reason, $i18n));
		}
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
		if (project.editable !== true || !/\.tex$/i.test(source.path)) return;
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
	function openAssistant() {
		assistantOpen = !assistantOpen;
		if (assistantOpen) {
			annotationsOpen = false;
			updateWritingSelection();
		}
	}
	/** Add the editor selection, with its file and lines, to the writing conversation's draft. */
	async function addSelection() {
		updateWritingSelection();
		const text = draft.slice(selection.start, selection.end);
		if (!text) return;
		const lines = selectionTo === selectionFrom ? `L${selectionFrom}` : `L${selectionFrom}-${selectionTo}`;
		await writingConversation?.openDraft(`\`${path}\` ${lines}\n\`\`\`latex\n${text}\n\`\`\`\n`);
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
	function editDraft(value: string) {
		if (current?.editable !== true || sourceReadOnly) return;
		draft = value;
		if (selected && autosave) autosave.edit(selected, draft);
		else collaboration?.setValue(draft);
	}
</script>

<div class="flex h-full min-h-0">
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
							refreshing={refreshingFiles} onRefresh={refreshFiles} portal={treePortal} openSource={openTreeSource} openFigure={openTreeFigure} onFolder={(folder) => treeFolder = folder}
							onDownload={downloadTreeFile} onAction={beginTreeAction}>
							<input type="file" multiple hidden bind:this={sourcePicker}
								on:change={e => importPicked(e.currentTarget, treeFolder)} />
							<input type="file" webkitdirectory multiple hidden bind:this={sourceFolderPicker}
								on:change={e => importPicked(e.currentTarget, treeFolder)} />
							{#if editable}<AttachmentUploadMenu disabled={busy} portal={treePortal} onNewFile={() => beginTreeAction('create')}
								onNewFolder={() => beginTreeAction('mkdir')} onFiles={() => sourcePicker.click()} onFolder={() => sourceFolderPicker.click()} />{/if}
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
			<svelte:fragment slot="leading">
				{#if current}
					<button type="button" disabled={busy} on:click={showOverview}
						class="inline-flex min-h-8 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg px-1.5 text-xs text-gray-500 hover:bg-gray-100 hover:text-gray-900 focus-visible:text-gray-900 disabled:opacity-50 dark:text-gray-400 dark:hover:bg-gray-850 dark:hover:text-white dark:focus-visible:text-white">
						<ArrowLeft size={16} aria-hidden="true" />
						<span>{tr('Back to writing projects')}</span>
					</button>
				{:else}
					<div class="flex size-8 shrink-0 items-center justify-center rounded-lg bg-gray-100 text-gray-500 dark:bg-gray-850">
						<NotebookPen size={18} aria-hidden="true" />
					</div>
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
							onPeers={(peers) => writingPeers = peers} onJump={navigateToPeer} onAccessDenied={syncOpenAccess} />
					{/key}
				</div>
			</div>
					<div class="flex shrink-0 items-center gap-1">
						<button class="tool" disabled={busy || compiling || !entry} title={tr('Download PDF')} aria-label={tr('Download PDF')} on:click={() => compile(true)}><Download size={16}/></button>
						{#if owner}<button class="tool" disabled={busy} title={tr('Invite collaborators')} aria-label={tr('Invite collaborators')} on:click={() => { if (current) manageProject(current, 'share'); }}><UserRoundPlus size={16}/></button>{/if}
						<WorkspaceFileMenu name={current.title} triggerLabel={'Project actions for {{name}}'} baseActions={false} disabled={busy}
							extraActions={[{id:'dictionary', label:'Dictionary', icon:BookOpen}, ...(owner ? [{id:'delete', label:'Move to Trash', icon:Trash2}] : [])]}
							on:action={(event) => { if (current) manageProject(current, event.detail); }} />
					</div>
		</div>{/if}
		<div class="flex min-h-0 min-w-0 flex-1 flex-col px-4 pb-3 md:px-6" class:overflow-auto={!current}>
		{#if error && !showHistory}<pre role="alert" class="mb-2 max-h-44 shrink-0 overflow-auto whitespace-pre-wrap rounded-lg bg-red-50 p-2 text-xs text-red-800 dark:bg-red-950 dark:text-red-200">{error}</pre>{/if}
		{#if current}
			<div class="relative flex min-h-0 min-w-0 flex-1 flex-col">
			<div class="flex min-h-0 min-w-0 flex-1 flex-col" class:invisible={showHistory} inert={showHistory}>
			{#each removedDraftPaths as filePath (filePath)}
				<div class="mb-2 flex shrink-0 items-center gap-2 text-xs text-gray-600 dark:text-gray-400">
					<span class="truncate" title={filePath}>{filePath}</span>
					<button type="button" class="control shrink-0" on:click={() => openRecoveredDraft(filePath)}>{tr('View recovered draft')}</button>
				</div>
			{/each}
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
						<button type="button" class="tool" aria-label={tr('Locate in PDF')} title={tr('Locate in PDF')} disabled={busy || !entry || !sourceLoaded || !path.toLowerCase().endsWith('.tex')} on:click={() => locateInPDF()}><ArrowRight size={16}/></button>
					{:else}
						<button type="button" class="tool" aria-label={tr('Locate in TeX source')} title={tr('Locate in TeX source')} disabled={busy || !url || showLog} on:click={locateVisibleSource}><ArrowLeft size={16}/></button>
					{/if}
				</div>
			{/if}
			<div class="relative flex min-h-0 flex-1 border-t border-gray-100 pt-2 dark:border-gray-850" data-writing-drop="editor" use:projectDrop>
				{#if dropZone?.dataset.writingDrop === 'editor'}<UploadDropHint name={current.title} />{/if}
				<div class="flex min-h-0 min-w-0 flex-1" bind:clientWidth={editorWidth}>
				<div class="flex min-h-0 min-w-0 flex-1 flex-col overflow-auto" class:hidden={$compact && writingPane !== 'source'}>
					{#if tabs.length}
						<div role="group" aria-label={tr('Open files')} class="flex shrink-0 items-stretch gap-1 overflow-x-auto border-b border-gray-200 dark:border-gray-800">
							{#each tabs as tab (tab.path)}
								<div class="group/tab flex h-8 shrink-0 items-center rounded-t-md text-xs hover:bg-gray-100 dark:hover:bg-gray-850"
									class:bg-gray-100={path === tab.path} class:dark:bg-gray-850={path === tab.path}
									class:text-gray-900={path === tab.path} class:dark:text-white={path === tab.path}
									class:text-gray-500={path !== tab.path} class:dark:text-gray-400={path !== tab.path}>
									<button type="button" class="flex h-full max-w-48 items-center gap-1.5 rounded-tl-md px-2"
										aria-current={path === tab.path || undefined} aria-label={tab.path} title={tab.path} disabled={busy}
										on:click={() => tab.figure ? openTreeFigure(tab.path) : openTreeSource(tab.path)}>
										<LibraryWritingFileIcon path={tab.path} figure={tab.figure} />
										<span class="truncate">{tab.path.split('/').at(-1)}</span>
										{#if dirtyTabs.has(tab.path) || (path === tab.path && dirty)}<span title={tr('Unsaved changes')} class="size-1.5 shrink-0 rounded-full bg-current"></span>{/if}
									</button>
									<button type="button" class="flex h-full shrink-0 items-center px-1.5 opacity-0 hover:text-gray-900 focus-visible:opacity-100 group-hover/tab:opacity-100 dark:hover:text-white"
										title={tr('Close')} aria-label={tr('Close') + ' ' + tab.path} disabled={busy} on:click={() => closeTab(tab.path)}><X size={13} /></button>
								</div>
							{/each}
						</div>
					{/if}
					{#if selected}
					<div class="flex flex-wrap items-center justify-end gap-1 py-1">
						<span class="mr-auto text-xs text-gray-500">{tr(fileSaving ? 'Saving…' : dirty || dirtyTabs.has(path) ? 'Unsaved changes' : 'Saved')}</span>
						<button class="tool" title={tr('Save')} aria-label={tr('Save')} disabled={!editable || busy || (!dirty && !dirtyTabs.has(path))} on:click={() => run(save)}><Save size={16}/></button>
						<button type="button" class="tool relative" title={tr('Annotations')} aria-label={tr('Annotations')} aria-controls="writing-annotations"
							aria-pressed={annotationsOpen} disabled={!sourceLoaded} on:click={toggleAnnotations}><MessageSquareText size={16}/>
							{#if current.annotation_counts?.[path]}<span class="writing-count bg-gray-600 dark:bg-gray-600">{current.annotation_counts[path]}</span>{/if}
						</button>
						<button type="button" class="tool" title={tr('English proofreading')} aria-label={tr('English proofreading')}
							aria-controls="writing-proofreading" aria-pressed={proofreadingOpen}
							disabled={!proofreadingOpen && (busy || !sourceLoaded || !path.toLowerCase().endsWith('.tex') ||
								(!editable && !proofreadingList) || (!proofreadingList && !!activeCollaboration && collaborationStatus !== 'connected'))}
							on:click={proofread}><SpellCheck size={16} aria-hidden="true" /></button>
						<Tooltip content={tr('AI writing')} className="flex shrink-0">
							<button type="button" class="tool" aria-label={tr('AI writing')} aria-expanded={assistantOpen}
								aria-controls="writing-assistant" disabled={!editable || !sourceLoaded} on:click={openAssistant}>
								<Sparkles size={16} aria-hidden="true" />
							</button>
						</Tooltip>
					</div>
					{#if (activeCollaboration && collaborationStatus !== 'connected') || recoveredDraft !== undefined}
							<div class="mb-2 flex shrink-0 items-center gap-2 text-xs text-gray-600 dark:text-gray-400" role="status">
								{#if activeCollaboration}
									{#if collaborationStatus === 'connecting'}{$i18n.t('Connecting to collaboration')}
									{:else if collaborationStatus === 'reconnecting'}{$i18n.t('Reconnecting to collaboration')}
									{:else if collaborationStatus === 'unavailable'}{$i18n.t('Collaboration access is unavailable')}{/if}
								{/if}
								{#if recoveredDraft !== undefined}<button type="button" class="control" on:click={() => openRecoveredDraft(path)}>{tr('View recovered draft')}</button>{/if}
							</div>
					{/if}
					{/if}
					<div class="min-h-56 flex-1 overflow-hidden rounded-lg border border-gray-200 dark:border-gray-800">
						{#if activeFigure}
							<div class="flex h-full min-h-56 items-center justify-center bg-gray-50 dark:bg-gray-900">
								{#if activeFigure.download_only}<button type="button" class="control inline-flex items-center gap-1.5" on:click={() => downloadTreeFile(activeFigure.path)}>
									<Download size={16} />{tr('Download')}</button>
								{:else if figurePending}<Spinner className="size-5" />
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
								onChange={editDraft}
								onDoubleClick={locateInPDF}
								onCompositionStart={() => collaboration?.startComposition()}
								onCompositionEnd={(value) => collaboration?.endComposition(value)} />
						{/key}
						{:else}<div class="grid h-full min-h-56 place-items-center bg-gray-50 text-sm text-gray-500 dark:bg-gray-900">{tr('No file open')}</div>{/if}
					</div>
					{#if annotationsOpen && current && selected}
						{#key JSON.stringify([current.id, path])}
							<LibraryWritingAnnotations projectId={current.id} {path} {editable}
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
					style:width={$compact ? '100%' : previewWidth ? `${Math.min(previewWidth, editorWidth - 276)}px` : '50%'}>
					{#if !$compact}
						<PanelResizeHandle value={previewWidth ? Math.min(previewWidth, editorWidth - 276) : editorWidth / 2} min={220}
							max={editorWidth - 276} direction={-1} defaultValue={editorWidth / 2}
							label={$i18n.t('Resize PDF preview')} onResize={(width) => previewPane.style.width = width + 'px'}
							onCommit={(width) => previewWidth = width} />
						<div role="group" aria-label="SyncTeX" class="absolute left-0 top-1/2 z-[31] flex w-7 -translate-x-1/2 -translate-y-1/2 flex-col overflow-hidden rounded-full border border-gray-200 bg-gray-50 text-gray-600 shadow-sm dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300">
							<button type="button" class="sync-arrow" aria-label={tr('Locate in PDF')} title={tr('Locate in PDF')}
								disabled={busy || !entry || !sourceLoaded || !path.toLowerCase().endsWith('.tex')} on:click={() => locateInPDF()}><ArrowRight size={15}/></button>
							<button type="button" class="sync-arrow" aria-label={tr('Locate in TeX source')} title={tr('Locate in TeX source')}
								disabled={busy || !url || showLog} on:click={locateVisibleSource}><ArrowLeft size={15}/></button>
						</div>
					{/if}
					<div class="flex flex-wrap items-center gap-1 pb-2">
						<select bind:value={entry} on:change={(event) => {entry = event.currentTarget.value; clearPreview(); void restorePreview();}} disabled={busy} class="control" aria-label={tr('Main file')}>{#each mainFiles as f}<option value={f.path}>{f.path}</option>{/each}</select>
						<button class="control inline-flex items-center gap-1" disabled={busy || compiling || !entry} on:click={() => compile()}>
							{#if compiling}<Spinner className="size-3.5" />{:else}<Play size={14} />{/if}{compileQueued ? tr('Queued') : tr('Compile')}
						</button>
						<div class="flex shrink-0 items-center gap-1">
							<button type="button" class="tool relative" title={tr('Compilation logs')} aria-label={tr('Compilation logs')} aria-pressed={showLog} disabled={!attemptedCompile} on:click={() => showLog = !showLog}>
								<FileText size={16} aria-hidden="true"/>{#if severeCount || ordinaryCount}<span class="writing-count {severeCount ? 'bg-red-700' : 'bg-amber-700'}">{severeCount || ordinaryCount}</span>{/if}
							</button>
							<button type="button" class="tool" bind:this={historyButton} title={tr('Version history')} aria-label={tr('Version history')} aria-controls={showHistory ? 'writing-history' : undefined} aria-expanded={showHistory} disabled={busy} on:click={openHistory}><History size={16} aria-hidden="true" /></button>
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
											{#if issue.path && issue.line}<button class="my-1 underline" on:click={() => jumpToSource(issue.path,issue.line)}>{issue.path}:{issue.line}</button>{/if}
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
						<PDFViewer bind:this={pdfViewer} {url} documentId={JSON.stringify([current.id, previewEntry])} preserveViewOnReload className="h-full w-full" highlights={syncHighlight}
							onPdfPoint={(point) => void locate(point)} />
					</div>
					{:else if !showLog}<div class="grid min-h-56 flex-1 place-items-center rounded-lg bg-gray-50 text-sm text-gray-500 dark:bg-gray-900">{tr('PDF preview')}</div>{/if}
				</div>
				</div>
					{#if assistantOpen}
						<section id="writing-assistant" aria-label={tr('AI writing')} class="writing-assistant flex h-full min-h-0 shrink-0 flex-col border-l border-gray-200 bg-white dark:border-gray-800 dark:bg-gray-900">
							<div class="flex h-9 shrink-0 items-center gap-1 border-b border-gray-100 px-2 dark:border-gray-850">
								<h2 class="min-w-0 flex-1 truncate text-sm font-medium">{tr('AI writing')}</h2>
								<button type="button" class="tool text-xs" disabled={selection.start === selection.end} on:click={() => run(addSelection)}>{tr('Add selection')}</button>
								<button type="button" class="tool" aria-label={tr('Close')} on:click={() => assistantOpen = false}><X size={15}/></button>
							</div>
							{#key current.id}<LibraryConversation bind:this={writingConversation} title={current.title} autoOpen
								onOpenFile={openReferencedFile}
								open={(m, fresh) => api.openWritingConversation(token(), current!.id, m, fresh)}
								history={() => api.writingConversations(token(), current!.id)} />{/key}
						</section>
					{/if}
			</div>
			</div>
			{#if showHistory}
				<div class="absolute inset-0">
					<LibraryWritingHistory project={current} peers={writingPeers} {busy} {editable} restoreError={error} onRestore={restoreHistory} onBack={closeHistory}
						onExit={() => tick().then(() => historyButton?.focus({ preventScroll: true }))}>
						<svelte:fragment slot="leading">
							{#if $compact}
								<button type="button" class="tool" title={tr('File tree')} aria-label={tr('File tree')}
									aria-controls="library-writing-sidebar" aria-expanded={$compactOpen} on:click={() => compactOpen.set(true)}>
									<FolderTree size={16} aria-hidden="true" />
								</button>
							{/if}
						</svelte:fragment>
					</LibraryWritingHistory>
				</div>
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
									<Tooltip content={tr('Reject')}><button type="button" class="tool" aria-label={tr('Reject')} disabled={busy}
										on:click={() => run(() => answerInvitation(invitation, 'reject'))}><X size={16} aria-hidden="true" /></button></Tooltip>
									<Tooltip content={tr('Accept')}><button type="button" class="tool" aria-label={tr('Accept')} disabled={busy}
										on:click={() => run(() => answerInvitation(invitation, 'accept'))}>{#if decidingInvitation === invitation.id}<Spinner className="size-4" />{:else}<Check size={16} aria-hidden="true" />{/if}</button></Tooltip>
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
{#if showDictionary && managedProject}
	{#key managedProject.id}
		<LibraryWritingDictionary bind:show={showDictionary} projectId={managedProject.id} projectName={managedProject.title}
			onChange={refreshDictionaryProofreading} />
	{/key}
{/if}
{#if showRecoveredDraft && displayedRecoveredDraft !== undefined}
	<Modal bind:show={showRecoveredDraft} size="md">
		<div class="space-y-3 p-5">
			<h2 class="text-base font-medium">{tr('Recovered draft')}</h2>
			<textarea readonly value={displayedRecoveredDraft} aria-label={tr('Recovered draft')}
				class="h-56 w-full rounded-lg border border-gray-200 bg-transparent p-3 font-mono text-sm dark:border-gray-800"></textarea>
			<div class="flex justify-end gap-2">
				<button type="button" class="control" on:click={() => showRecoveredDraft = false}>{tr('Close')}</button>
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
			<MemberSelector includeGroups={false} bind:userIds={members} bind:selectedUsers={sharedUsers} loadUsers={sharingPage}
				initialUserPage={{
					users: sharing.candidates.map(shareUser),
					total: sharing.total,
					selected: sharing.selected.map(sharedUser)
				}}>
				<svelte:fragment slot="selectedUserAction" let:user>
					<Selector ariaLabel={tr('Permissions') + ' · ' + user.name}
						value={viewers.includes(user.id) ? 'read' : 'edit'}
						items={[{ value: 'edit', label: tr('Can edit') }, { value: 'read', label: tr('Can view') }]}
						searchEnabled={false}
						triggerClassName="!w-24 !h-7 !rounded-lg !px-2 !py-0 !bg-transparent hover:!bg-gray-100 dark:hover:!bg-gray-850 [&>*]:!text-xs"
						contentClassName="!min-w-36 [&_[role=option]]:py-1.5 [&_[role=option]]:text-xs"
						onSelect={(permission) => setPermission(user.id, permission === 'read' ? 'read' : 'edit')} />
				</svelte:fragment>
			</MemberSelector>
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
	.writing-assistant { width: clamp(20rem, 32%, 28rem); }
	.writing-count { position:absolute; top:-.25rem; right:-.25rem; min-width:1rem; border-radius:999px; padding:0 .25rem; text-align:center; font-size:10px; font-weight:600; line-height:1rem; color:white; }
	@container writing (max-width: 1079px) {
		.writing-assistant { position:absolute; z-index:31; inset-block:0; right:0; width:min(28rem,100%); box-shadow:-4px 0 12px rgb(0 0 0/.07); }
	}
	[data-writing-drop="editor"] { container:writing / inline-size; }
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
