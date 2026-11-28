<script lang="ts">
	import { createEventDispatcher, getContext, onMount } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { DropdownMenu } from 'bits-ui';
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import { formatFileSize } from '$lib/utils';
	import { pendingChatActions, queueChatAction } from '$lib/utils/chatActions';
	import { uploadItemsFromFiles, uploadItemsFromDrop, type UploadItem } from '$lib/utils/workspaceUploadItems';
	import FolderIcon from '$lib/components/icons/Folder.svelte';
	import { deleteFileById, saveDownload } from '$lib/apis/files';
	import { importLibraryWorkspaceFile, type LibraryDuplicatePolicy, type LibraryPaper } from '$lib/apis/library';
	import {
		emptyWorkspaceTrash,
		getPersonalFiles,
		getWorkspaceFiles,
		prepareWorkspaceFolder,
		getWorkspaceStorage,
		getWorkspaceSourceChats,
		recycleWorkspaceEntry,
		restoreWorkspaceEntry,
		workspaceDownloadUrl,
		writeWorkspaceFile,
		type WorkspaceDirectory,
		type WorkspaceFile,
		type WorkspaceScope,
		type WorkspaceSourceChat,
		type WorkspaceOverview,
		type WorkspacePreparation,
		type WorkspaceStorage as StorageInfo
	} from '$lib/apis/projects';
	import Checkbox from '$lib/components/common/Checkbox.svelte';
	import Modal from '$lib/components/common/Modal.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import FileTypeIcon from '$lib/components/common/FileTypeIcon.svelte';
	import FileThumbnail from '$lib/components/common/FileThumbnail.svelte';
	import IconButton from '$lib/components/common/IconButton.svelte';
	import Pagination from '$lib/components/common/Pagination.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import ArrowPath from '$lib/components/icons/ArrowPath.svelte';
	import ArrowLeft from '$lib/components/icons/ArrowLeft.svelte';
	import ArrowDownTray from '$lib/components/icons/ArrowDownTray.svelte';
	import UploadDropHint from '$lib/components/common/UploadDropHint.svelte';
	import AttachmentUploadMenu from '$lib/components/common/AttachmentUploadMenu.svelte';
	import ArrowUturnLeft from '$lib/components/icons/ArrowUturnLeft.svelte';
	import ChevronRight from '$lib/components/icons/ChevronRight.svelte';
	import ChevronDown from '$lib/components/icons/ChevronDown.svelte';
	import GarbageBin from '$lib/components/icons/GarbageBin.svelte';
	import Search from '$lib/components/icons/Search.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';
	import ChatBubble from '$lib/components/icons/ChatBubble.svelte';
	import BarsArrowUp from '$lib/components/icons/BarsArrowUp.svelte';
	import Check from '$lib/components/icons/Check.svelte';
	import ChartBar from '$lib/components/icons/ChartBar.svelte';
	import WorkspaceFileMenu from './WorkspaceFileMenu.svelte';
	import WorkspaceFileDialog from './WorkspaceFileDialog.svelte';
	import WorkspaceUploads from './WorkspaceUploads.svelte';

	export let projectId: number | null = null;
	export let folderId: string | null = null;
	export let name = '';
	export let overview: WorkspaceOverview | null = null;
	export let allWorkspaces = false;
	export let workspaceDirectories: WorkspaceDirectory[] = [];
	type Entry = WorkspaceFile & { scope: WorkspaceScope; trash_id?: string; deleted_at?: number };
	type Crumb = { name: string; path: string; chatId: string | null };
	const i18n = getContext('i18n');
	const dispatch = createEventDispatcher();
	let entries: Entry[] = [];
	let storage: StorageInfo | null = null;
	let directory = '.';
	let chatId: string | null = null;
	let crumbs: Crumb[] = [];
	let query = '';
	let tab: 'files' | 'trash' = 'files';
	let loading = false;
	let busy = false;
	let error = '';
	let workspaceRows: WorkspaceDirectory[];
	let request: AbortController | null = null;
	const directoryCache = new Map<string, { time: number; entries: WorkspaceFile[]; storage?: StorageInfo | null; unavailable_directories?: number }>();
	const preparedFolders = new Map<string, WorkspacePreparation>();
	let mounted = false;
	let loadedScope = '';
	let listedScope = '';
	let listedTab = '';
	let sortBy: 'name' | 'size' | 'modified' | 'created' | 'type' | 'status' = 'modified';
	let descending = true;
	let fileType = '';
	let availability = '';
	let showUsage = false;
	let page = 1;
	let selected = new Set<string>();
	let selectionAnchor: string | null = null;
	let downloads = new Set<string>();
	let showConfirm = false;
	let pendingDelete: Entry[] | null = null;
	let purgeEntries: Entry[] = [];
	let showForm = false;
	let formAction: 'create' | 'mkdir' | 'rename' | 'move' = 'mkdir';
	let formEntry: Entry | null = null;
	let formScope: WorkspaceScope = { projectId: null };
	let formDirectory = '.';
	let formLocation = '';
	let uploadInput: HTMLInputElement;
	let folderUploadInput: HTMLInputElement;
	let uploadQueue: WorkspaceUploads;
	let dragDepth = 0;
	let dropEntry: Entry | null = null;
	let dropTarget: HTMLElement;
	let Preview: typeof import('$lib/components/common/FileItemModal.svelte').default | null = null;
	let previewItem;
	let previewSave: ((content: string, signal: AbortSignal) => Promise<void>) | undefined;
	let previewImport: ((policy: LibraryDuplicatePolicy) => Promise<LibraryPaper>) | undefined;
	let showPreview = false;
	let unavailableDirectories = 0;
	let sourceEntry: Entry | null = null;
	let showSources = false;
	let sourceLoading = false;
	let sourceError = '';
	let sourcePartial = false;
	let sourceChats: WorkspaceSourceChat[] = [];
	let sourceChatToDelete: WorkspaceSourceChat | null = null;
	let showSourceDeleteConfirm = false;
	let linkedChats: Record<string, WorkspaceSourceChat[]> = {};
	let sourcesController: AbortController | null = null;
	$: if (!showSources) cancelSourceSearch();
	$: scopeKey = allWorkspaces ? 'all' : `${projectId ?? ''}:${folderId ?? ''}`;
	$: scope = { projectId, folderId, chatId };
	$: viewKey = JSON.stringify([scopeKey, chatId, directory, tab]);
	$: personal = projectId === null && folderId === null;
	$: folderUsage = overview?.workspaces.find(item => item.key === (folderId ? `folder:${folderId}` : `project:${projectId}`));
	$: usage = allWorkspaces
		? overview && { used_bytes: overview.quota_used_bytes, deleted_bytes: entries.reduce((sum, entry) => sum + (entry.size ?? 0), 0) }
		: personal && chatId === null
		? overview && { used_bytes: overview.personal_bytes, deleted_bytes: overview.personal_deleted_bytes }
		: ((!chatId && folderUsage) || storage);
	$: collator = new Intl.Collator($i18n.language, { numeric: true });
	$: dateFormatter = new Intl.DateTimeFormat($i18n.language, {
		dateStyle: 'medium',
		timeStyle: 'short'
	});
	$: search = query.trim().toLocaleLowerCase();
	$: workspaceUsage = new Map(overview?.workspaces.map((item) => [item.key, item.used_bytes]) ?? []);
	$: workspaceRows = [
		{ key: 'personal', name: $i18n.t('Conversation files'), scope: { projectId: null, folderId: null } },
		...workspaceDirectories,
		...(overview?.workspaces.flatMap(({ key, name }) => key.startsWith('project:') && name
			? [{ key, name, scope: { projectId: Number(key.slice(8)), folderId: null } }]
			: []) ?? [])
	].filter((item: WorkspaceDirectory) => (item.path ?? item.name).toLocaleLowerCase().includes(search));
	$: fileTypes = [...new Set(entries.filter((entry) => entry.type !== 'directory').map(extension))].sort();
	$: missingFiles = entries.filter((entry) => entry.content_available === false);
	$: typeUsage = [...entries.reduce((groups, entry) => {
		const type = entry.type === 'directory' ? 'Folders' : extension(entry);
		const value = groups.get(type) ?? { type, count: 0, bytes: 0 };
		value.count += 1;
		value.bytes += entry.content_available === false ? 0 : entry.size ?? 0;
		groups.set(type, value);
		return groups;
	}, new Map<string, { type: string; count: number; bytes: number }>()).values()].sort((a, b) => b.bytes - a.bytes);
	$: filtered = entries
		.filter((entry) => (entry.name.toLocaleLowerCase().includes(search)
			|| (allWorkspaces && [entry.workspace_name, entry.path].some((value) => value?.toLocaleLowerCase().includes(search))))
			&& (!fileType || extension(entry) === fileType)
			&& (!availability || availability === fileStatus(entry)))
		.sort((a, b) => {
			const folders = Number(b.type === 'directory') - Number(a.type === 'directory');
			if (folders) return folders;
			const order =
				sortBy === 'name'
					? collator.compare(a.name, b.name)
					: sortBy === 'size'
						? (a.size ?? 0) - (b.size ?? 0)
						: sortBy === 'type'
							? collator.compare(extension(a), extension(b))
							: sortBy === 'status'
								? collator.compare(fileStatus(a), fileStatus(b))
								: timestamp(sortBy === 'created' ? a.created ?? a.modified : tab === 'trash' ? a.deleted_at : a.modified) -
									timestamp(sortBy === 'created' ? b.created ?? b.modified : tab === 'trash' ? b.deleted_at : b.modified);
			return (descending ? -order : order) || collator.compare(a.name, b.name);
		});
	$: page = Math.min(page, Math.max(1, Math.ceil(filtered.length / 50)));
	$: visible = filtered.slice((page - 1) * 50, page * 50);
	$: selectableVisible = visible.filter(canSelect);
	$: chosen = entries.filter((entry) => canSelect(entry) && selected.has(entryKey(entry)));
	$: visibleSelected = selectableVisible.filter((entry) => selected.has(entryKey(entry))).length;
	$: if (mounted && loadedScope !== scopeKey) {
		showPreview = false;
		previewSave = undefined;
		loadedScope = scopeKey;
		crumbs = [];
		query = '';
		fileType = '';
		availability = '';
		tab = 'files';
		storage = null;
		void load('.', null, false);
	}

	function entryKey(entry: Entry) {
		return `${entry.file_id ?? JSON.stringify(entry.scope)}:${entry.trash_id ?? entry.path}`;
	}
	function displayName(entry: Entry) {
		return entry.name;
	}
	function extension(entry: Entry) {
		return entry.name.includes('.') ? entry.name.split('.').pop()!.toUpperCase() : $i18n.t('Other');
	}
	function fileStatus(entry: Entry) {
		return entry.content_available === false ? entry.text_available ? 'text' : 'missing' : 'available';
	}
	function changeSort(value: typeof sortBy) {
		if (sortBy === value) descending = !descending;
		else {
			sortBy = value;
			descending = value === 'modified' || value === 'created' || value === 'size';
		}
		page = 1;
	}
	function fileUrl(entry: Entry, archive = false) {
		return entry.file_id && !entry.trash_id && !archive
			? `${WEBUI_API_BASE_URL}/files/${entry.file_id}/content`
			: workspaceDownloadUrl(
					entry.scope,
					entry.path,
					entry.trash_id,
					archive,
					archive ? entry.name : undefined,
					entry.source_chat_id
				);
	}
	function timestamp(value: number | string | undefined) {
		return typeof value === 'number'
			? value > 1e12
				? value
				: value * 1000
			: value
				? Date.parse(value)
				: 0;
	}
	function errorMessage(reason: unknown) {
		return reason instanceof Error ? reason.message : String(reason);
	}

	async function load(path = directory, targetChatId = chatId, refresh = true) {
		if (refresh) directoryCache.clear();
		request?.abort();
		showSources = false;
		cancelSourceSearch();
		const controller = new AbortController();
		request = controller;
		if (
			listedScope !== scopeKey ||
			listedTab !== tab ||
			path !== directory ||
			targetChatId !== chatId
		) {
			entries = [];
			selected = new Set();
			selectionAnchor = null;
			page = 1;
		}
		loading = true;
		error = '';
		directory = path;
		chatId = targetChatId;
		const target = { projectId, folderId, chatId: targetChatId };
		const targetKey = scopeKey;
		const targetTab = tab;
		const targetAll = allWorkspaces;
		const cacheKey = JSON.stringify([targetKey, targetChatId, targetTab, path]);
		const library =
			!targetAll &&
			target.projectId === null &&
			target.folderId === null &&
			targetChatId === null &&
			path === '.';
		try {
			let result: {
				entries: WorkspaceFile[];
				storage?: StorageInfo | null;
				unavailable_directories?: number;
			};
			if (target.folderId) {
				const prepared = await prepareWorkspaceFolder(localStorage.token, target);
				if (controller.signal.aborted) return;
				if (prepared && preparedFolders.get(target.folderId) !== prepared) {
					if (preparedFolders.has(target.folderId)) {
						for (const key of directoryCache.keys())
							if (JSON.parse(key)[0] === targetKey) directoryCache.delete(key);
					}
					preparedFolders.set(target.folderId, prepared);
				}
			}
			const cached = directoryCache.get(cacheKey);
			if (targetAll && targetTab === 'files') result = { entries: [] };
			else if (cached && Date.now() - cached.time < 15000) result = cached;
			else if (targetAll) result = await getPersonalFiles(localStorage.token, true, controller.signal, true);
			else if (library)
				result = await getPersonalFiles(
					localStorage.token,
					targetTab === 'trash',
					controller.signal
				);
			else if (targetTab === 'trash') {
				const usage = await getWorkspaceStorage(localStorage.token, target, controller.signal);
				result = { entries: usage.trash, storage: usage };
			} else
				result = await getWorkspaceFiles(localStorage.token, target, path, controller.signal,
					!(path === '.' && !targetChatId && folderUsage?.directories) && (refresh || storage === null || listedScope !== targetKey));
			if (controller.signal.aborted) return;
			if (result !== cached) directoryCache.set(cacheKey, { ...result, time: Date.now() });
			const oldest = directoryCache.keys().next().value;
			if (directoryCache.size > 100 && oldest !== undefined) directoryCache.delete(oldest);
			unavailableDirectories = result.unavailable_directories ?? 0;
			entries = result.entries.map((entry) => ({
				...entry,
				...(targetTab === 'files' && !targetChatId && path === '.' && entry.type === 'directory' && folderUsage?.directories?.[entry.name] !== undefined
					? { size: folderUsage.directories[entry.name] } : {}),
				scope: {
					projectId: entry.project_id ?? target.projectId,
					folderId: entry.folder_id ?? target.folderId,
					chatId: entry.chat_id === undefined ? target.chatId : entry.chat_id
				}
			}));
			storage = library ? null : (result.storage === undefined ? storage : result.storage);
			listedScope = targetKey;
			listedTab = targetTab;
			const keys = new Set(entries.map(entryKey));
			selected = new Set([...selected].filter((key) => keys.has(key)));
		} catch (reason) {
			if (!controller.signal.aborted) error = errorMessage(reason);
		} finally {
			if (request === controller) loading = false;
		}
	}

	async function open(entry: Entry) {
		if (entry.type === 'directory') {
			const targetChatId = entry.scope.chatId ?? null;
			crumbs = [...crumbs, { name: displayName(entry), path: entry.path, chatId: targetChatId }];
			query = '';
			await load(entry.path, targetChatId, false);
		} else {
			const item = {
				id: entry.file_id,
				type: entry.file_id && !entry.trash_id ? 'file' : 'workspace_file',
				name: entry.name,
				size: entry.size,
				url: fileUrl(entry),
				meta: { content_type: entry.content_type }
			};
			Preview ??= (await import('$lib/components/common/FileItemModal.svelte')).default;
			previewItem = item;
			const targetKey = scopeKey;
			const targetScope = { ...entry.scope };
			const targetPath = entry.path;
			const token = localStorage.token;
			previewImport = !entry.file_id && !entry.trash_id && targetScope.chatId && entry.content_available !== false
				? (policy) => importLibraryWorkspaceFile(token, targetScope.chatId!, targetPath, policy)
				: undefined;
			previewSave = !entry.file_id && !entry.trash_id && entry.type === 'workspace_file' && entry.content_available !== false
				? async (content, signal) => {
					if (scopeKey !== targetKey || localStorage.token !== token || !showPreview || previewItem.url !== item.url)
						throw new Error($i18n.t('Failed to save file'));
					await writeWorkspaceFile(token, targetScope, targetPath, content, signal);
					if (scopeKey === targetKey && localStorage.token === token && !signal.aborted) {
						directoryCache.clear();
						dispatch('change');
						void load(directory, chatId, true);
					}
				}
				: undefined;
			showPreview = true;
		}
	}

	function navigate(index: number) {
		const crumb = crumbs[index];
		crumbs = crumbs.slice(0, index + 1);
		query = '';
		void load(crumb?.path ?? '.', crumb?.chatId ?? null, false);
	}

	function canSelect(entry: Entry) {
		return !entry.read_only;
	}

	function toggleSelection(entry: Entry, range = false) {
		if (!canSelect(entry)) return;
		const key = entryKey(entry);
		const anchor = visible.findIndex((item) => entryKey(item) === selectionAnchor);
		const index = visible.indexOf(entry);
		const next = new Set(selected);
		if (range && anchor >= 0) {
			for (const item of visible.slice(Math.min(anchor, index), Math.max(anchor, index) + 1))
				if (canSelect(item)) next.add(entryKey(item));
		} else if (next.has(key)) next.delete(key);
		else next.add(key);
		selectionAnchor = key;
		selected = next;
	}

	async function download(entry: Entry) {
		const key = entryKey(entry);
		if (downloads.has(key)) return;
		downloads = new Set([...downloads, key]);
		try {
			const archive = entry.type === 'directory';
			const response = await fetch(fileUrl(entry, archive), {
				headers: { Authorization: `Bearer ${localStorage.token}` }
			});
			await saveDownload(response, `${entry.name}${archive ? '.zip' : ''}`);
		} catch (reason) {
			toast.error(`${entry.name}: ${errorMessage(reason)}`);
		} finally {
			downloads = new Set([...downloads].filter((item) => item !== key));
		}
	}

	async function confirmDelete() {
		if (busy) return;
		busy = true;
		const view = viewKey;
		const targets = (pendingDelete ?? purgeEntries).filter(canSelect);
		const failures: string[] = [];
		const purges = new Map<string, { scope: WorkspaceScope; sourceChatId?: string; ids: string[]; names: string[] }>();
		try {
			for (const entry of targets) {
				if (entry.trash_id) {
					const key = JSON.stringify([entry.scope, entry.source_chat_id]);
					const batch = purges.get(key) ?? { scope: entry.scope, sourceChatId: entry.source_chat_id, ids: [], names: [] };
					batch.ids.push(entry.trash_id);
					batch.names.push(entry.name);
					purges.set(key, batch);
					continue;
				}
				try {
					if (entry.file_id) await deleteFileById(localStorage.token, entry.file_id);
					else await recycleWorkspaceEntry(localStorage.token, entry.scope, entry.path);
				} catch (reason) {
					failures.push(`${entry.name}: ${errorMessage(reason)}`);
				}
			}
			for (const { scope, sourceChatId, ids, names } of purges.values()) {
				try {
					await emptyWorkspaceTrash(localStorage.token, scope, ids, sourceChatId);
				} catch (reason) {
					failures.push(`${names.join(', ')}: ${errorMessage(reason)}`);
				}
			}
			if (view === viewKey) await load();
			dispatch('change');
			if (failures.length) toast.error(failures.join('\n'));
		} finally {
			busy = false;
		}
	}

	async function restore(targets: Entry[]) {
		if (busy) return;
		busy = true;
		const view = viewKey;
		const failures: string[] = [];
		try {
			for (const entry of targets) {
				try {
					await restoreWorkspaceEntry(localStorage.token, entry.scope, entry.trash_id!, entry.source_chat_id);
				} catch (reason) {
					failures.push(`${entry.name}: ${errorMessage(reason)}`);
				}
			}
			if (view === viewKey) await load();
			dispatch('change');
			if (failures.length) toast.error(failures.join('\n'));
		} finally {
			busy = false;
		}
	}

	function edit(action: typeof formAction, entry: Entry | null = null) {
		formAction = action;
		formEntry = entry;
		formScope = { ...(entry?.scope ?? scope) };
		formDirectory = entry ? entry.path.split('/').slice(0, -1).join('/') || '.' : directory;
		formLocation = name;
		showForm = true;
	}

	function fileAction(action: string, entry: Entry) {
		if (action !== 'open' && !canSelect(entry)) return;
		if (action === 'open') void open(entry);
		else if (action === 'restore') void restore([entry]);
		else if (action === 'rename' || action === 'move') edit(action, entry);
		else if (action === 'delete') {
			pendingDelete = [entry];
			showConfirm = true;
		}
	}

	async function showSourceChats(entry: Entry) {
		cancelSourceSearch();
		const controller = new AbortController();
		sourcesController = controller;
		sourceEntry = entry;
		showSources = true;
		sourceLoading = true;
		sourceError = '';
		sourcePartial = false;
		sourceChats = [];
		try {
			const key = entryKey(entry);
			let partial = false;
			const result = linkedChats[key] ?? await getWorkspaceSourceChats(
				localStorage.token, entry.scope, entry.path, entry.file_id ?? entry.source_file_id,
				controller.signal, (metadata) => { partial = metadata.partial; }
			);
			if (controller.signal.aborted) return;
			sourceChats = result;
			sourcePartial = partial;
			if (!partial) linkedChats = { ...linkedChats, [key]: result };
		} catch (reason) {
			if (!controller.signal.aborted) sourceError = errorMessage(reason);
		} finally {
			if (sourcesController === controller) sourceLoading = false;
		}
	}

	function currentFolderEntry(): Entry {
		const currentChatId = projectId !== null || folderId ? null : chatId;
		return {
			path: directory,
			name: crumbs.length ? crumbs[crumbs.length - 1].name : name || $i18n.t('Files'),
			type: 'directory',
			size: null,
			scope: { projectId, folderId, chatId: currentChatId }
		};
	}

	function showWorkspaceChats() {
		void showSourceChats(currentFolderEntry());
	}

	async function downloadWorkspace() {
		await download(currentFolderEntry());
	}

	function cancelSourceSearch() {
		sourcesController?.abort();
		sourcesController = null;
		sourceEntry = null;
		sourceLoading = false;
	}

	function sourceLabel(entry: Entry, values: typeof linkedChats) {
		const related = values[entryKey(entry)];
		if (!related) return $i18n.t('Related chats');
		if (!related.length) return $i18n.t('No linked chats');
		return related.slice(0, 3).map(chat => `${chat.title || $i18n.t('New Chat')}\n${dateFormatter.format(timestamp(chat.updated_at))}`).join('\n');
	}

	function upload(files: UploadItem[]) {
		if (personal || !files.length || tab === 'trash' || loading || busy) return;
		uploadQueue.add(
			files,
			scope,
			directory,
			[name, ...crumbs.map((crumb) => crumb.name)].join(' / ')
		);
		if (uploadInput) uploadInput.value = '';
		if (folderUploadInput) folderUploadInput.value = '';
	}

	function dropFiles(event: DragEvent, entry?: Entry) {
		if (!event.dataTransfer?.types.includes('Files')) return;
		event.preventDefault();
		event.stopPropagation();
		dragDepth = 0;
		dropEntry = null;
		if (entry?.read_only || personal || tab === 'trash' || loading || busy) return;
		const target = { ...(entry?.scope ?? scope) };
		const path = entry?.type === 'directory' ? entry.path : directory;
		const location = [name, ...crumbs.map((crumb) => crumb.name), ...(entry?.type === 'directory' ? [entry.name] : [])].join(' / ');
		void uploadItemsFromDrop(event.dataTransfer).then(files => {
			if (mounted && files.length) uploadQueue.add(files, target, path, location);
		}).catch(reason => toast.error(errorMessage(reason)));
	}

	function sameScope(target: WorkspaceScope) {
		return (
			target.projectId === projectId &&
			(target.folderId ?? null) === folderId &&
			(target.chatId ?? null) === chatId
		);
	}

	onMount(() => {
		mounted = true;
		const resetDrag = () => { dragDepth = 0; dropEntry = null; };
		const leaveWindow = (event: DragEvent) => {
			if (event.relatedTarget === null && (event.target === document.documentElement
				|| event.target === document.body || event.target === document
				|| event.clientX <= 0 || event.clientY <= 0
				|| event.clientX >= window.innerWidth || event.clientY >= window.innerHeight)) resetDrag();
		};
		const dragOutside = (event: DragEvent) => {
			if (event.target instanceof Node && !dropTarget?.contains(event.target)) resetDrag();
		};
		const cancelKey = (event: KeyboardEvent) => { if (event.key === 'Escape') resetDrag(); };
		const visibility = () => { if (document.hidden) resetDrag(); };
		window.addEventListener('dragleave', leaveWindow, true);
		window.addEventListener('dragover', dragOutside, true);
		window.addEventListener('drop', resetDrag, true);
		window.addEventListener('dragend', resetDrag);
		window.addEventListener('blur', resetDrag);
		window.addEventListener('pointermove', resetDrag);
		window.addEventListener('pointerdown', resetDrag);
		window.addEventListener('keydown', cancelKey);
		document.addEventListener('visibilitychange', visibility);
		return () => {
			mounted = false;
			window.removeEventListener('dragleave', leaveWindow, true);
			window.removeEventListener('dragover', dragOutside, true);
			window.removeEventListener('drop', resetDrag, true);
			window.removeEventListener('dragend', resetDrag);
			window.removeEventListener('blur', resetDrag);
			window.removeEventListener('pointermove', resetDrag);
			window.removeEventListener('pointerdown', resetDrag);
			window.removeEventListener('keydown', cancelKey);
			document.removeEventListener('visibilitychange', visibility);
			request?.abort();
			cancelSourceSearch();
		};
	});
</script>

<ConfirmDialog
	bind:show={showConfirm}
	title={$i18n.t(
		pendingDelete
			? pendingDelete.some((entry) => entry.file_id || entry.trash_id)
				? 'Delete permanently'
				: 'Move to Trash'
			: 'Empty Trash'
	)}
	confirmLabel={$i18n.t(
		pendingDelete
			? pendingDelete.some((entry) => entry.file_id || entry.trash_id)
				? 'Delete permanently'
				: 'Move to Trash'
			: 'Empty Trash'
	)}
	onConfirm={confirmDelete}
>
	<div class="space-y-3 text-sm text-gray-500 dark:text-gray-400">
		{#if pendingDelete}
			<p>
				{$i18n.t(
					pendingDelete.some((entry) => entry.file_id || entry.trash_id)
						? 'Permanently delete {{count}} selected items? This cannot be undone.'
						: 'Move {{count}} items to Trash?',
					{ count: pendingDelete.length }
				)}
			</p>
			<ul class="max-h-40 overflow-y-auto">
				{#each pendingDelete as entry}<li class="flex items-center gap-2 py-1">
						<FileTypeIcon name={entry.name} directory={entry.type === 'directory'} /><span
							class="truncate">{entry.name}</span
						>
					</li>{/each}
			</ul>
		{:else}<p>{$i18n.t('Permanently delete all files in this Trash?')}</p>{/if}
	</div>
</ConfirmDialog>
<WorkspaceFileDialog
	bind:show={showForm}
	action={formAction}
	entry={formEntry}
	scope={formScope}
	directory={formDirectory}
	location={formLocation}
	on:complete={(event) => {
		directoryCache.clear();
		if (sameScope(event.detail)) void load();
		dispatch('change');
	}}
/>
<ConfirmDialog
	bind:show={showSourceDeleteConfirm}
	title={$i18n.t('Delete chat?')}
	on:confirm={() => {
		if (!sourceChatToDelete) return;
		const chat = sourceChatToDelete;
		queueChatAction(chat.id, 'delete', $i18n.t.bind($i18n), {
			title: chat.title,
			onCommitted: () => {
				sourceChats = sourceChats.filter((item) => item.id !== chat.id);
				linkedChats = {};
			}
		});
	}}
>
	<div class="text-sm text-gray-500 flex-1 line-clamp-3">
		{$i18n.t('This will delete')} <span class="font-semibold">{sourceChatToDelete?.title || $i18n.t('New Chat')}</span>.
	</div>
</ConfirmDialog>
<Modal bind:show={showSources} size="sm">
	<div class="p-5">
		<div class="flex items-center justify-between gap-3 mb-3">
			<h2 class="text-base font-medium">{$i18n.t('Related chats')}</h2>
			<IconButton label={$i18n.t('Close')} on:click={() => (showSources = false)}
				><XMark className="size-4" /></IconButton
			>
		</div>
		<div class="flex items-center gap-2 text-sm text-gray-500 mb-4 min-w-0">
			<FileTypeIcon name={sourceEntry?.name ?? ''} /><span class="truncate"
				>{sourceEntry?.name}</span
			>
		</div>
		{#if !sourceLoading && (sourcePartial || sourceError)}
			<div class="text-sm mb-3" role="alert">
				<p class="text-red-500">{sourcePartial ? $i18n.t('Search results are incomplete') : sourceError}</p>
				<button class="underline mt-2" on:click={() => sourceEntry && showSourceChats(sourceEntry)}>{$i18n.t('Retry')}</button>
			</div>
		{/if}
		{#if sourceLoading}<div class="py-5 flex justify-center"><Spinner className="size-5" /></div>
		{:else if !sourceChats.length && !sourcePartial && !sourceError}<p class="text-sm text-gray-500 py-3">
				{$i18n.t('No linked chats')}
			</p>
		{:else if sourceChats.length}<div class="max-h-72 overflow-y-auto">
				{#each sourceChats.filter((chat) => !$pendingChatActions.has(chat.id)) as chat}<div class="flex items-center rounded-md hover:bg-gray-100 dark:hover:bg-gray-800"><a
						href={`/c/${chat.id}`}
						class="flex min-w-0 flex-1 items-center gap-2 p-2"
						><ChatBubble className="size-4 shrink-0" /><span class="min-w-0 flex-1">
							<span class="block truncate text-sm">{chat.title || $i18n.t('New Chat')}</span>
							<time class="block mt-1 text-xs text-gray-500" datetime={new Date(timestamp(chat.updated_at)).toISOString()}>{dateFormatter.format(timestamp(chat.updated_at))}</time>
						</span></a>
					<IconButton label={$i18n.t('Delete')} on:click={() => { sourceChatToDelete = chat; showSourceDeleteConfirm = true; }}><GarbageBin className="size-4" /></IconButton>
				</div>{/each}
			</div>{/if}
	</div>
</Modal>

<Modal bind:show={showUsage} size="sm">
	<div class="p-5 text-gray-700 dark:text-gray-200">
		<div class="flex items-center justify-between gap-3 mb-5">
			<h2 class="text-base font-medium">{$i18n.t('Storage details')}</h2>
			<IconButton label={$i18n.t('Close')} on:click={() => (showUsage = false)}><XMark className="size-4" /></IconButton>
		</div>
		<dl class="grid grid-cols-2 gap-y-3 text-sm mb-5">
			<dt class="text-gray-500">{$i18n.t('Files on disk')}</dt><dd class="text-right tabular-nums">{usage ? formatFileSize(Math.max(0, usage.used_bytes - usage.deleted_bytes - (personal && chatId === null ? overview?.personal_files.cached_bytes ?? 0 : 0))) : loading ? '...' : '—'}</dd>
			<dt class="text-gray-500">{$i18n.t('Trash')}</dt><dd class="text-right tabular-nums">{usage ? formatFileSize(usage.deleted_bytes) : loading ? '...' : '—'}</dd>
			{#if personal && chatId === null && overview?.personal_files.cached_bytes}
				<dt class="text-gray-500">{$i18n.t('Attachment cache')}</dt><dd class="text-right tabular-nums">{formatFileSize(overview.personal_files.cached_bytes)}</dd>
			{/if}
			{#if personal && chatId === null && overview?.personal_files.missing_count}
				<dt class="text-gray-500">{$i18n.t('Originals unavailable')}</dt><dd class="text-right tabular-nums">{overview.personal_files.missing_count.toLocaleString($i18n.language)}</dd>
				<dt class="text-gray-500">{$i18n.t('Extracted text retained')}</dt><dd class="text-right tabular-nums">{overview.personal_files.text_only_count.toLocaleString($i18n.language)}</dd>
				<dt class="text-gray-500">{$i18n.t('Recorded size of unavailable files')}</dt><dd class="text-right tabular-nums">{formatFileSize(overview.personal_files.missing_bytes)}</dd>
			{/if}
		</dl>
		<h3 class="text-xs text-gray-500 mb-2">{$i18n.t('Current folder')}</h3>
		<div class="max-h-64 overflow-y-auto">
			{#each typeUsage as item}
				<div class="flex items-center gap-3 py-2 border-t border-gray-100 dark:border-gray-800 text-xs">
					<FileTypeIcon name={`file.${item.type.toLowerCase()}`} directory={item.type === 'Folders'} />
					<span class="flex-1">{item.type === 'Folders' ? $i18n.t('Folders') : item.type}</span>
					<span class="text-gray-500 tabular-nums">{item.count}</span>
					<span class="w-20 text-right tabular-nums">{formatFileSize(item.bytes)}</span>
				</div>
			{/each}
		</div>
	</div>
</Modal>
{#if Preview && showPreview}<svelte:component
		this={Preview}
		bind:show={showPreview}
		item={previewItem}
		saveContent={previewSave}
		importToLibrary={previewImport}
	/>{/if}

<section
	bind:this={dropTarget}
	class="storage text-sm text-gray-700 dark:text-gray-200"
	aria-label={$i18n.t('Files')}
	aria-busy={loading || busy}
	on:dragenter={(event) => {
		if (event.dataTransfer?.types.includes('Files')) {
			event.preventDefault();
			event.stopPropagation();
			if (!personal && tab === 'files' && !loading && !busy) dragDepth++;
		}
	}}
	on:dragover={(event) => {
		if (event.dataTransfer?.types.includes('Files')) {
			event.preventDefault();
			event.stopPropagation();
			event.dataTransfer.dropEffect = personal || tab === 'trash' || loading || busy ? 'none' : 'copy';
			const row = event.target instanceof Element ? event.target.closest('[data-workspace-file]') : null;
			dropEntry = event.dataTransfer.dropEffect === 'none' ? null : visible.find(entry => entry.type === 'directory' && !entry.read_only
				&& entryKey(entry) === row?.getAttribute('data-workspace-key')) ?? null;
		}
	}}
	on:dragleave={(event) => {
		dragDepth = Math.max(0, dragDepth - 1);
		if (event.relatedTarget instanceof Node && !dropTarget.contains(event.relatedTarget)) dragDepth = 0;
		if (dragDepth === 0) dropEntry = null;
	}}
	on:drop={(event) => dropFiles(event)}
>
	<header
		class="flex h-14 min-w-0 shrink-0 items-center gap-2 border-b border-gray-100 dark:border-gray-800"
	>
		<div class="mobile-back">
			<IconButton label={$i18n.t('File folders')} on:click={() => dispatch('back')}
				><ArrowLeft className="size-4" /></IconButton
			>
		</div>
		<nav
			class="flex min-w-0 flex-1 items-center gap-1.5 overflow-hidden"
			aria-label={$i18n.t('File folders')}
		>
			{#if !crumbs.length}<h2
					class="min-w-0 truncate text-base font-medium text-gray-900 dark:text-gray-100"
					title={name}
				>
					{name}
				</h2>
			{:else}
				<button
					type="button"
					class="max-w-32 truncate text-gray-500 hover:text-gray-900 dark:hover:text-white"
					title={name}
					disabled={loading || busy}
					on:click={() => navigate(-1)}>{name}</button
				>
				{#each crumbs as crumb, index}
					<ChevronRight className="size-3 shrink-0 text-gray-400" />
					<button
						type="button"
						class="min-w-0 truncate last:font-medium"
						title={crumb.name}
						disabled={loading || busy || index === crumbs.length - 1}
						on:click={() => navigate(index)}
						aria-current={index === crumbs.length - 1 ? 'page' : undefined}>{crumb.name}</button
					>
				{/each}
			{/if}
		</nav>
		<div class="flex shrink-0 items-center gap-0.5">
			{#if tab === 'files' && (!personal || chatId !== null)}
				<IconButton
					label={$i18n.t('Related chats')}
					disabled={loading || busy}
					on:click={showWorkspaceChats}><ChatBubble className="size-4" /></IconButton
				>
				<IconButton
					label={$i18n.t('Download folder as ZIP: {{name}}', { name: crumbs.length ? crumbs[crumbs.length - 1].name : name })}
					disabled={loading || busy || downloads.has(entryKey(currentFolderEntry()))}
					on:click={() => void downloadWorkspace()}>
					{#if downloads.has(entryKey(currentFolderEntry()))}<Spinner className="size-4" />{:else}<ArrowDownTray className="size-4" />{/if}
				</IconButton>
			{/if}
			{#if tab === 'files' && !allWorkspaces}
				<AttachmentUploadMenu disabled={personal || busy || loading}
					disabledReason={personal ? $i18n.t('Conversation files collects files from your chats. Upload in a chat or open a folder to add files.') : ''}
					onNewFile={() => edit('create')} onNewFolder={() => edit('mkdir')}
					onFiles={() => uploadInput.click()} onFolder={() => folderUploadInput.click()} />
			{/if}
			<IconButton
				label={$i18n.t('Refresh')}
				disabled={loading || busy}
				on:click={() => {
					void load();
					dispatch('refresh');
				}}
				>{#if loading || busy}<Spinner className="size-4" />{:else}<ArrowPath
						className="size-4"
					/>{/if}</IconButton
			>
		</div>
		<input
			class="hidden"
			type="file"
			multiple
			disabled={personal}
			bind:this={uploadInput}
			on:change={() => upload(uploadItemsFromFiles(Array.from(uploadInput.files ?? [])))}
		/>
		<input class="hidden" type="file" webkitdirectory multiple disabled={personal} bind:this={folderUploadInput}
			on:change={() => upload(uploadItemsFromFiles(Array.from(folderUploadInput.files ?? [])))} />
	</header>
	<div
		class="usage-summary flex shrink-0 flex-wrap items-center gap-x-4 gap-y-2 border-b border-gray-100 py-3 text-xs dark:border-gray-800"
		aria-label={$i18n.t('Storage used')}
	>
		<div>
			<span class="text-gray-500">{$i18n.t('Storage used')}</span><span
				class="ml-2 tabular-nums font-medium"
				>{usage ? formatFileSize(usage.used_bytes) : loading ? '...' : '—'}</span
			>
		</div>
		{#if !allWorkspaces || tab === 'trash'}<div>
			<span class="text-gray-500">{$i18n.t('Trash')}</span><span
				class="ml-2 tabular-nums font-medium"
				>{usage ? formatFileSize(usage.deleted_bytes) : loading ? '...' : '—'}</span
			>
		</div>{/if}
		<div class="ml-auto flex items-center gap-2">
			{#if personal && !allWorkspaces}<span class="text-gray-500">{$i18n.t('Separate storage')}</span>
			{:else}<div>
					<span class="text-gray-500">{$i18n.t('Available')}</span><span
						class="ml-2 tabular-nums font-medium"
						>{overview ? formatFileSize(overview.available_bytes) : loading ? '...' : '—'}</span
					>
				</div>{/if}
			{#if !allWorkspaces}<IconButton label={$i18n.t('Storage details')} className="-my-2" on:click={() => (showUsage = true)}><ChartBar className="size-4" /></IconButton>{/if}
		</div>
	</div>
	<div class="flex h-12 min-w-0 shrink-0 items-center gap-3">
		{#if chosen.length}
			<span class="shrink-0 text-xs text-gray-500"
				>{$i18n.t('{{count}} selected', { count: chosen.length })}</span
			>
			<div class="flex items-center gap-0.5">
				{#if tab === 'trash'}
					<IconButton
						label={$i18n.t('Restore selected files')}
						disabled={busy || loading}
						on:click={() => restore(chosen)}><ArrowUturnLeft className="size-4" /></IconButton
					>
					<IconButton
						label={$i18n.t('Delete selected files')}
						disabled={busy || loading}
						on:click={() => {
							pendingDelete = chosen;
							showConfirm = true;
						}}><GarbageBin className="size-4" /></IconButton
					>
				{:else}
					<IconButton
						label={$i18n.t('Download selected files')}
						disabled={busy || loading || !chosen.some((entry) => entry.type !== 'directory' && entry.content_available !== false)}
						on:click={async () => {
							for (const entry of chosen.filter((entry) => entry.type !== 'directory' && entry.content_available !== false))
								await download(entry);
						}}><ArrowDownTray className="size-4" /></IconButton
					>
					<IconButton
						label={$i18n.t('Delete selected files')}
						disabled={busy || loading}
						on:click={() => {
							pendingDelete = chosen;
							showConfirm = true;
						}}><GarbageBin className="size-4" /></IconButton
					>
				{/if}
				<IconButton label={$i18n.t('Clear selection')} on:click={() => (selected = new Set())}
					><XMark className="size-4" /></IconButton
				>
			</div>
		{:else}
			<div
				class="flex h-full shrink-0 items-center gap-4"
				role="tablist"
				aria-label={$i18n.t('Files')}
			>
				{#each ['files', 'trash'] as value}
					<button
						type="button"
						role="tab"
						aria-selected={tab === value}
						disabled={busy}
						class="h-full border-b-2 pt-0.5 text-[13px] {tab === value
							? 'border-gray-700 text-gray-900 dark:border-gray-300 dark:text-gray-100'
							: 'border-transparent text-gray-500 hover:text-gray-900 dark:hover:text-white'}"
						on:click={() => {
							if (tab !== value) {
								tab = value as typeof tab;
								crumbs = [];
								query = '';
								fileType = '';
								availability = '';
								void load('.', null, false);
							}
						}}>{$i18n.t(value === 'files' ? 'Files' : 'Trash')}</button
					>
				{/each}
			</div>
		{/if}
		<label
			class="ml-auto flex min-w-0 max-w-56 flex-1 items-center gap-2 rounded-lg bg-gray-50 px-2.5 py-1.5 text-gray-500 focus-within:ring-1 focus-within:ring-gray-200 dark:bg-gray-850 dark:focus-within:ring-gray-700"
		>
			<Search className="size-3.5 shrink-0" /><input
				class="w-full min-w-0 bg-transparent text-xs outline-none placeholder:text-gray-400"
				type="search"
				bind:value={query}
				on:input={() => (page = 1)}
				placeholder={$i18n.t(allWorkspaces && tab === 'files' ? 'Search folders' : 'Search files')}
				aria-label={$i18n.t(allWorkspaces && tab === 'files' ? 'Search folders' : 'Search files')}
			/>
		</label>
		{#if !allWorkspaces || tab === 'trash'}<DropdownMenu.Root>
			<DropdownMenu.Trigger class="inline-flex size-8 shrink-0 items-center justify-center rounded-md text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-800" aria-label={$i18n.t('Sort files')} title={$i18n.t('Sort files')}><BarsArrowUp className="size-4" /></DropdownMenu.Trigger>
			<DropdownMenu.Content class="z-[9999] w-48 rounded-lg border border-gray-100 bg-white p-1 shadow-lg dark:border-gray-800 dark:bg-gray-850" align="end" sideOffset={4}>
				{#each [{ key: 'name', label: 'Name' }, { key: 'modified', label: tab === 'trash' ? 'Date deleted' : 'Modified' }, { key: 'created', label: 'Date added' }, { key: 'size', label: 'Size' }, { key: 'type', label: 'File type' }, { key: 'status', label: 'Availability' }] as option}
					<DropdownMenu.Item class="flex items-center gap-2 rounded-md px-2.5 py-2 text-sm cursor-pointer outline-none data-[highlighted]:bg-gray-100 dark:data-[highlighted]:bg-gray-800" on:click={() => changeSort(option.key as typeof sortBy)}><span class="size-4">{#if sortBy === option.key}<Check className="size-4" />{/if}</span>{$i18n.t(option.label)}</DropdownMenu.Item>
				{/each}
				<DropdownMenu.Separator class="my-1 border-t border-gray-100 dark:border-gray-800" />
				{#each [false, true] as order}
					<DropdownMenu.Item class="flex items-center gap-2 rounded-md px-2.5 py-2 text-sm cursor-pointer outline-none data-[highlighted]:bg-gray-100 dark:data-[highlighted]:bg-gray-800" on:click={() => (descending = order)}><span class="size-4">{#if descending === order}<Check className="size-4" />{/if}</span>{$i18n.t(order ? 'Descending' : 'Ascending')}</DropdownMenu.Item>
				{/each}
			</DropdownMenu.Content>
		</DropdownMenu.Root>{/if}
		{#if tab === 'trash' && !chosen.length}
			<IconButton
				label={$i18n.t('Empty Trash')}
				disabled={busy || loading || !entries.length}
				on:click={() => {
					pendingDelete = null;
					purgeEntries = entries;
					showConfirm = true;
				}}><GarbageBin className="size-4" /></IconButton
			>
		{/if}
	</div>
	{#if tab === 'files' && entries.length > 0}
		<div class="flex flex-wrap items-center gap-2 pb-3 text-xs text-gray-500">
			<DropdownMenu.Root>
				<DropdownMenu.Trigger class="inline-flex max-w-40 items-center gap-2 rounded-md bg-gray-50 px-2 py-1.5 text-xs text-gray-500 hover:bg-gray-100 dark:bg-gray-850 dark:hover:bg-gray-800" aria-label={$i18n.t('File type')}>
					<span class="truncate">{fileType || $i18n.t('All types')}</span><ChevronDown className="size-3.5 shrink-0" />
				</DropdownMenu.Trigger>
				<DropdownMenu.Content class="z-[9999] min-w-32 max-h-[20.75rem] overflow-y-auto rounded-lg border border-gray-100 bg-white p-1 shadow-lg dark:border-gray-800 dark:bg-gray-850" align="start" sideOffset={4}>
					{#each ['', ...fileTypes] as type}
						<DropdownMenu.Item class="flex h-9 cursor-pointer select-none items-center gap-2 rounded-md px-2.5 text-sm text-gray-700 outline-none data-[highlighted]:bg-gray-100 dark:text-gray-200 dark:data-[highlighted]:bg-gray-800" on:click={() => { fileType = type; page = 1; }}>
							<span class="size-4 shrink-0">{#if fileType === type}<Check className="size-4" />{/if}</span>{type || $i18n.t('All types')}
						</DropdownMenu.Item>
					{/each}
				</DropdownMenu.Content>
			</DropdownMenu.Root>
			{#if missingFiles.length}
				<select class="max-w-48 rounded-md bg-gray-50 py-1.5 pl-2 pr-7 dark:bg-gray-850" aria-label={$i18n.t('Availability')} bind:value={availability} on:change={() => (page = 1)}><option value="">{$i18n.t('All files')}</option><option value="available">{$i18n.t('Original available')}</option><option value="text">{$i18n.t('Extracted text only')}</option><option value="missing">{$i18n.t('File unavailable')}</option></select>
			{/if}
			<span class="ml-auto tabular-nums">{$i18n.t('{{count}} files', { count: filtered.length })}</span>
		</div>
	{/if}
	{#if error}<div
			class="flex items-start justify-between gap-3 border-y border-red-100 py-2 text-xs text-red-600 dark:border-red-900 dark:text-red-400"
			role="alert"
		>
			<span class="min-w-0 break-words">{error}</span><button
				type="button"
				class="shrink-0 underline"
				on:click={() => load()}>{$i18n.t('Retry')}</button
			>
		</div>{/if}
	{#if unavailableDirectories}<div
			class="flex items-center justify-between gap-2 py-2 text-xs text-amber-700 dark:text-amber-400"
			role="status"
		>
			<span
				>{$i18n.t('{{count}} folders could not be loaded', { count: unavailableDirectories })}</span
			><button class="underline" on:click={() => load()}>{$i18n.t('Retry')}</button>
		</div>{/if}
	{#if allWorkspaces && tab === 'files'}
		<div class="file-list" role="tabpanel">
			{#each workspaceRows as row (row.key)}
				<button type="button" class="flex min-h-11 w-full items-center gap-2.5 border-b border-gray-100 px-2 text-left hover:bg-gray-50 dark:border-gray-800 dark:hover:bg-gray-850"
					on:click={() => dispatch('openWorkspace', row.scope)}>
					<FileTypeIcon directory />
					<span class="min-w-0 flex-1 truncate" title={row.path ?? row.name}>{row.path ?? row.name}</span>
					{#if row.key === 'personal' && overview}<span class="text-xs tabular-nums text-gray-500">{formatFileSize(overview.personal_bytes)}</span>
					{:else if workspaceUsage.has(row.key)}<span class="text-xs tabular-nums text-gray-500">{formatFileSize(workspaceUsage.get(row.key)!)}</span>{/if}
					<ChevronRight className="size-4 shrink-0 text-gray-400" />
				</button>
			{:else}
				<p class="p-4 text-center text-gray-500">{$i18n.t('No results found')}</p>
			{/each}
		</div>
	{:else}
	<div class="file-list" role="tabpanel">
		<table class="w-full table-fixed border-separate border-spacing-0">
			<thead class="sticky top-0 z-10 bg-white dark:bg-gray-900">
				<tr class="text-xs text-gray-500">
					<th class="select-cell">
						<Checkbox
							ariaLabel={$i18n.t('Select all')}
							state={visibleSelected === selectableVisible.length && selectableVisible.length ? 'checked' : 'unchecked'}
							indeterminate={visibleSelected > 0 && visibleSelected < selectableVisible.length}
							disabled={loading || busy || !selectableVisible.length}
							on:change={(event) => {
								const next = new Set(selected);
								for (const entry of selectableVisible) {
									if (event.detail === 'checked') next.add(entryKey(entry));
									else next.delete(entryKey(entry));
								}
								selected = next;
							}}
						/>
					</th>
					{#each [{ key: 'name', label: 'Name' }, { key: 'modified', label: tab === 'trash' ? 'Date deleted' : 'Modified' }, { key: 'size', label: 'Size' }] as column}
						<th
							class:date-cell={column.key === 'modified'}
							class:size-cell={column.key === 'size'}
							aria-sort={sortBy === column.key ? (descending ? 'descending' : 'ascending') : 'none'}
						>
							<button
								type="button"
								class="inline-flex items-center gap-1"
								on:click={() => changeSort(column.key as typeof sortBy)}
							>
								{$i18n.t(column.label)}{#if sortBy === column.key}<ChevronDown
										className="size-3 {descending ? '' : 'rotate-180'}"
									/>{/if}
							</button>
						</th>
					{/each}
					<th class="actions-cell"><span class="sr-only">{$i18n.t('Actions')}</span></th>
				</tr>
			</thead>
			<tbody>
				{#each visible as entry (entryKey(entry))}
					<tr
						class="group hover:bg-gray-50 dark:hover:bg-gray-850"
						class:chosen={selected.has(entryKey(entry))}
						class:drop-destination={dropEntry === entry}
						data-workspace-file={entry.name}
						data-workspace-key={entryKey(entry)}
						on:drop={(event) => dropFiles(event, entry)}
					>
						<td class="select-cell"
							><Checkbox
								ariaLabel={$i18n.t('Select {{name}}', { name: entry.name })}
								state={selected.has(entryKey(entry)) ? 'checked' : 'unchecked'}
								disabled={loading || busy || !canSelect(entry)}
								on:change={() => toggleSelection(entry)}
							/></td
						>
						<td class="min-w-0">
							<button
								type="button"
								class="file-name flex w-full min-w-0 items-center gap-2.5 py-2.5 pr-3 text-left text-[13px]"
								title={/\.(png|jpe?g|webp|gif)$/i.test(entry.name) ? undefined : entry.name}
								disabled={loading || busy}
								on:click={(event) => {
									if (event.ctrlKey || event.metaKey || event.shiftKey || (tab === 'trash' && entry.type === 'directory'))
										toggleSelection(entry, event.shiftKey);
									else void open(entry);
								}}
							>
								<FileThumbnail fileId={entry.file_id ?? entry.source_file_id} name={entry.name} directory={entry.type === 'directory'} available={entry.content_available !== false && tab !== 'trash'} />
								<span class="min-w-0"><span class="block truncate">{displayName(entry)}</span>
									{#if allWorkspaces && tab === 'trash'}
										<span class="block truncate text-[11px] text-gray-500" title={entry.path}>{entry.workspace_name ?? $i18n.t('Conversation files')}{entry.path.includes('/') ? ` / ${entry.path.slice(0, entry.path.lastIndexOf('/'))}` : ''}</span>
									{/if}
									{#if entry.content_available === false}<span class="block text-[11px] {entry.text_available ? 'text-amber-700 dark:text-amber-400' : 'text-gray-400'}">{$i18n.t(entry.text_available ? 'Extracted text only' : 'File unavailable')}</span>{/if}
								</span>
							</button>
						</td>
						<td class="date-cell text-xs text-gray-500"
							>{timestamp(tab === 'trash' ? entry.deleted_at : entry.modified)
								? dateFormatter.format(
										timestamp(tab === 'trash' ? entry.deleted_at : entry.modified)
									)
								: ''}</td
						>
						<td class="size-cell text-xs text-gray-500" title={entry.content_available === false ? $i18n.t('Original recorded size') : undefined}
							>{entry.size === null ? '' : formatFileSize(entry.size)}</td
						>
						<td class="actions-cell">
							<div class="flex items-center justify-end">
								{#if tab === 'trash'}<IconButton
										label={$i18n.t('Restore') + ': ' + entry.name}
										disabled={loading || busy}
										on:click={() => restore([entry])}
										><ArrowUturnLeft className="size-4" /></IconButton
									>
								{:else}<IconButton label={sourceLabel(entry, linkedChats)} on:click={() => showSourceChats(entry)}><ChatBubble className="size-4" /></IconButton>{#if entry.type === 'directory'}<IconButton
										label={$i18n.t('Download folder as ZIP: {{name}}', { name: entry.name })}
										disabled={downloads.has(entryKey(entry))}
										on:click={() => void download(entry)}
										>{#if downloads.has(entryKey(entry))}<Spinner className="size-4" />{:else}<ArrowDownTray className="size-4" />{/if}</IconButton
									>{:else}<IconButton
										label={$i18n.t(entry.content_available === false ? 'Original file is unavailable.' : 'Download') + ': ' + entry.name}
										disabled={downloads.has(entryKey(entry)) || entry.content_available === false}
										on:click={() => download(entry)}
										>{#if downloads.has(entryKey(entry))}<Spinner
												className="size-4"
											/>{:else}<ArrowDownTray className="size-4" />{/if}</IconButton
									>{/if}{/if}
								<WorkspaceFileMenu
									name={displayName(entry)}
									directory={entry.type === 'directory'}
									native={!!entry.file_id}
									readOnly={!!entry.read_only}
									trash={tab === 'trash'}
									disabled={loading || busy}
									on:action={(event) => fileAction(event.detail, entry)}
								/>
							</div>
						</td>
					</tr>
				{/each}
			</tbody>
		</table>
		{#if !visible.length}
			<div class="flex h-44 flex-col items-center justify-center gap-3 text-sm text-gray-400">
				{#if loading}<Spinner className="size-5" />
				{:else if !error}{#if tab === 'trash'}<GarbageBin
							className="size-7 opacity-60"
						/>{:else if query}<Search className="size-7 opacity-60" />{:else}<FileTypeIcon
							directory
						/>{/if}
					<span
						>{$i18n.t(
							query
								? 'No results found'
								: tab === 'trash'
									? 'Trash is empty'
									: 'This folder is empty'
						)}</span
					>
				{/if}
			</div>
		{/if}
	</div>
	{/if}
	<WorkspaceUploads
		bind:this={uploadQueue}
		on:complete={(event) => {
			directoryCache.clear();
			if (event.detail.some((target) => sameScope(target.scope) && target.directory === directory))
				void load();
			dispatch('change');
		}}
	/>
	<footer
		class="flex min-h-10 shrink-0 flex-wrap items-center justify-between gap-x-3 border-t border-gray-100 text-xs text-gray-500 dark:border-gray-800"
	>
		<span class="shrink-0">{$i18n.t('{{count}} items', { count: allWorkspaces && tab === 'files' ? workspaceRows.length : filtered.length })}</span>
		{#if filtered.length > 50}<Pagination
				bind:page
				count={filtered.length}
				perPage={50}
				compact
			/>{/if}
	</footer>
	{#if dragDepth > 0 && tab === 'files'}
		<UploadDropHint name={dropEntry?.name ?? crumbs.at(-1)?.name ?? name} />
	{/if}
</section>

<style>
	.drop-destination {
		background: var(--color-gray-100, #f3f4f6);
		outline: 1px solid currentColor;
		outline-offset: -1px;
	}
	:global(.dark) .drop-destination { background: var(--color-gray-800, #1f2937); }
	.storage {
		position: relative;
		display: flex;
		flex-direction: column;
		height: 100%;
		min-width: 0;
		min-height: 0;
		padding: 0 20px;
		container-type: inline-size;
		letter-spacing: 0;
	}
	.file-list {
		flex: 1;
		min-height: 0;
		overflow-y: auto;
		overflow-x: hidden;
		scrollbar-gutter: stable;
	}
	th {
		height: 36px;
		text-align: start;
		font-weight: 400;
		border-bottom: 1px solid rgb(128 128 128 / 0.18);
	}
	td {
		height: 44px;
		border-bottom: 1px solid rgb(128 128 128 / 0.08);
		font-variant-numeric: tabular-nums;
	}
	tr.chosen {
		background: rgb(59 130 246 / 0.07);
	}
	.select-cell {
		width: 30px;
		text-align: center;
		padding-right: 8px;
	}
	.date-cell {
		width: 175px;
		padding-right: 12px;
	}
	.size-cell {
		width: 80px;
		text-align: end;
		padding-right: 12px;
	}
	.actions-cell {
		width: 104px;
	}
	.mobile-back {
		display: none;
	}
	@container (max-width: 680px) {
		.date-cell {
			display: none;
		}
	}
	@container (max-width: 420px) {
		.size-cell {
			display: none;
		}
	}
	@media (max-width: 767px) {
		.storage {
			padding: 0 12px;
		}
		.mobile-back {
			display: flex;
		}
	}
</style>
