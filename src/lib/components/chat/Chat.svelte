<script lang="ts">
	import { v4 as uuidv4 } from 'uuid';
	import { getContext, onDestroy, onMount, tick } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { toast } from 'svelte-sonner';
	import { goto } from '$app/navigation';
	import { page } from '$app/stores';
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import {
		chatId, chats, config, models, modelCatalogStatus, settings, showSidebar, WEBUI_NAME, banners, user,
		socket, showControls, currentChatPage, mobile, chatTitle, chatTitleUpdates, tags, showArtifacts,
		selectedFolder, folders, pendingSkillDraft, pinnedChats, refreshFolderChatLists
	} from '$lib/stores';
	import {
		getChatById, getChatList, getAllTags, openNativeChat, OpenNativeChatError, CHAT_FOLDER_MOVED_EVENT, type ChatFolderMoveResponse
	} from '$lib/apis/chats';
	import { getBanners, hasLoadedBanners, markBannersLoaded } from '$lib/apis/configs';
	import { resolveNewChatModelSelection, wanghFolderIdFromFolder, wanghProjectIdFromFolder } from '$lib/utils/wangh';
	import { DshDraftWorkspaceSelection, parseDshWorkspaceBinding, type DshPanel, type DshWorkspaceBinding } from '$lib/utils/dshSurface';
	import type { SkillDraftRequest } from '$lib/utils/skill-market';
	import { applyChatUpdatedAt, watchChatState, withLocatedChat } from '$lib/utils/chatState';
	import { chatListRequest, confirmedChatDeletions, pendingChatActions } from '$lib/utils/chatActions';
	import { getTimeRange } from '$lib/utils/chatTime';
	import Navbar from './Navbar.svelte';
	import DshSurface from './DshSurface.svelte';
	import Spinner from '../common/Spinner.svelte';

	export let chatIdProp = '';
	const i18n: Writable<I18n> = getContext('i18n');
	interface ConversationTarget {
		id: string;
		modelId: string;
		isImageModel: boolean;
		projectId: number | null;
		folderId: string | null;
		workspace: DshWorkspaceBinding | null;
	}
	let target: ConversationTarget | null = null;
	let surface: DshSurface;
	let surfaceRevision = 0;
	let loading = true;
	let loadError = '';
	let mounted = false;
	let destroyed = false;
	let navigationId: string | undefined;
	let pendingChatNavigation: symbol | null = null;
	let chatLoad: AbortController | null = null;
	let pendingMovedWorkspace: DshWorkspaceBinding | null = null;
	const workspaceSelection = new DshDraftWorkspaceSelection({
		current: () => target && !$chatId && !destroyed ? {
			chatId: target.id, modelId: target.modelId, projectId: target.projectId, folderId: target.folderId
		} : null,
		bind: async (draft, selection, signal) => {
			const query = new URLSearchParams({ model: draft.modelId });
			const response = await fetch(`${WEBUI_API_BASE_URL}/wanglab/dsh/chats/${encodeURIComponent(draft.chatId)}/_wangh/workspace?${query}`, {
				method: 'PUT', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify(selection), signal
			});
			if (!response.ok) throw new Error(`HTTP ${response.status}`);
			const binding = parseDshWorkspaceBinding(await response.json());
			if (!binding || binding.chatId !== draft.chatId) throw new Error('Invalid workspace binding');
			return binding;
		},
		bound: binding => {
			if (!target || target.id !== binding.chatId || $chatId) return;
			target = { ...target, folderId: binding.folderId ?? null, projectId: binding.projectId, workspace: binding };
			selectedFolder.set($folders.find(folder => folder.id === binding.folderId) ?? null);
			window.dispatchEvent(new CustomEvent('wangh:workspace-bound', { detail: binding }));
		},
		failed: () => { toast.error($i18n.t('Failed to change workspace')); }
	});
	let restoreHomeDraft = false;
	/** Saved chat whose frame starts before its open request answers (first open only). */
	let coldOpenId = '';
	let startingSkillDraft = false;
	let sidebarRefresh: Promise<void> | null = null;
	let refreshAgain = false;
	let pendingPanel: DshPanel | null = null;
	let requestedDraftModels: string[] = [];
	let draftWork = false;
	$: backgroundImageUrl = $settings.backgroundImageUrl ?? $config?.license_metadata?.background_image_url ?? '';
	$: if (mounted && target?.modelId && !$chatId && $user) {
		sessionStorage.setItem(`wangh:dsh:home-draft:${$user.id}:model`, target.modelId);
	}
	$: if (mounted) void navigate(chatIdProp.trim(), $page.url.search);
	$: if (mounted && target && !$chatId && $models.length) {
		const defaults = $config?.default_models?.split(',') ?? [];
		const available = draftWork ? $models.filter(model => !isImageModel(model.id)) : $models;
		// A saved preference may name a retired model before discovery completes.
		// Reuse the normal selection resolver when the live catalog arrives.
		const preferred = target.modelId ? [target.modelId] : requestedDraftModels;
		const modelId = resolveNewChatModelSelection(preferred, available, defaults)[0] ?? '';
		if (modelId !== target.modelId) target = { ...target, modelId, isImageModel: isImageModel(modelId) };
	}

	function isImageModel(id: string) {
		const model = $models.find(model => model.id === id);
		return model?.info?.meta?.capabilities?.is_image_model === true || ['image', 'image_generation'].includes(model?.type);
	}

	function refreshSidebar(folderId?: string | null) {
		if (folderId) {
			window.dispatchEvent(new CustomEvent('wangh:sidebar-refresh', { detail: { folderId } }));
		}
		if (sidebarRefresh) {
			refreshAgain = true;
			return sidebarRefresh;
		}
		sidebarRefresh = (async () => {
			do {
				refreshAgain = false;
				const request = chatListRequest();
				const list = await getChatList(request.token, 1);
				if (destroyed) return;
				if (!request.isCurrent()) continue;
				currentChatPage.set(1);
				chats.set(request.filter(list));
			} while (refreshAgain);
		})().catch(error => console.error('Could not refresh conversations', error)).finally(() => { sidebarRefresh = null; });
		return sidebarRefresh;
	}

	function promptAccepted() {
		if (!target || $confirmedChatDeletions.has(target.id) || $pendingChatActions.has(target.id)) return false;
		workspaceSelection.reset();
		if (target) {
			const id = target.id;
			applyChatUpdatedAt(id, Math.floor(Date.now() / 1000));
			watchChatState(id, $chatTitleUpdates[id] ?? $chatTitle);
			if ($chatId && !target.folderId &&
				!($chats ?? []).some(chat => chat.id === id) &&
				!$pinnedChats.some(chat => chat.id === id)) {
				void refreshSidebar();
			}
		}
		if ($chatId || !target) return false;
		const id = target.id;
		chatId.set(id);
		if ($chatTitleUpdates[id]) chatTitle.set($chatTitleUpdates[id]);
		navigationId = id;
		const key = `wangh:dsh:home-draft:${$user.id}`;
		if (sessionStorage.getItem(key) === id) sessionStorage.removeItem(key);
		void goto(`/c/${encodeURIComponent(id)}`, { replaceState: true, noScroll: true, keepFocus: true });
		if (target.folderId) {
			void refreshSidebar(target.folderId);
		} else {
			// Show the new row at once instead of reloading the list (which drops
			// scrolled pages); its title arrives through the normal title event.
			const now = Math.floor(Date.now() / 1000);
			chats.update(list => withLocatedChat(list ?? [], { id, title: '', updated_at: now, created_at: now, time_range: getTimeRange(now) }));
		}
		return true;
	}

	function modelSelected(modelId: string) {
		if (!target || target.modelId === modelId) return;
		target = { ...target, modelId, isImageModel: isImageModel(modelId) };
		sessionStorage.selectedModels = JSON.stringify([modelId]);
	}

	function workspaceBound(binding: { folderId?: string | null; sessionId?: string; workspaceRoot?: string }) {
		if (!target) return;
		const folderId = binding.folderId ?? null;
		const previousFolderId = target.folderId;
		selectedFolder.set($folders.find(folder => folder.id === folderId) ?? null);
		const projectId = wanghProjectIdFromFolder($selectedFolder);
		target = { ...target, folderId, projectId, workspace: target.workspace && binding.sessionId && binding.workspaceRoot
			? { ...target.workspace, folderId, projectId, sessionId: binding.sessionId, root: binding.workspaceRoot }
			: target.workspace };
		if ($chatId && previousFolderId !== folderId) {
			if (previousFolderId) void refreshFolderChatLists(previousFolderId).catch(error => console.error('Could not refresh folder', error));
			void refreshSidebar(folderId);
		}
	}

	function chatFolderMoved(event: Event) {
		const chat = (event as CustomEvent<{ chat?: ChatFolderMoveResponse }>).detail?.chat;
		if (!chat || chat.id !== $chatId) return;
		const workspace = parseDshWorkspaceBinding(chat.workspace);
		if (!workspace || workspace.chatId !== chat.id || (workspace.folderId ?? null) !== chat.folder_id) return;
		if (loading) {
			pendingMovedWorkspace = workspace;
			return;
		}
		applyMovedWorkspace(workspace);
	}

	function applyMovedWorkspace(workspace: DshWorkspaceBinding) {
		if (target?.id !== workspace.chatId) return;
		selectedFolder.set($folders.find(folder => folder.id === workspace.folderId) ?? null);
		target = { ...target, folderId: workspace.folderId ?? null, projectId: workspace.projectId, workspace };
		window.dispatchEvent(new CustomEvent('wangh:workspace-bound', { detail: workspace }));
	}

	function takePendingMovedWorkspace(): DshWorkspaceBinding | null {
		const workspace = pendingMovedWorkspace;
		pendingMovedWorkspace = null;
		return workspace;
	}

	async function chatForked(id: string) {
		const sourceId = $chatId;
		try {
			const child = await getChatById(localStorage.token, id);
			if (destroyed || $chatId !== sourceId) return;
			if (child?.meta?.fork_source_chat_id !== sourceId) throw new Error('Invalid conversation branch');
			await goto(`/c/${encodeURIComponent(id)}`);
			void refreshSidebar(child.folder_id ?? null);
		} catch (error) {
			if (destroyed || $chatId !== sourceId) return;
			console.error('Could not open conversation branch', error);
			toast.error($i18n.t('Failed to create branch'));
		}
	}

	function openPanel(panel: DshPanel) {
		if (surface) surface.openPanel(panel);
		else pendingPanel = panel;
	}
	function ready() {
		if (!pendingPanel) return;
		surface.openPanel(pendingPanel);
		pendingPanel = null;
	}

	async function selectFolder(event: Event) {
		const detail = (event as CustomEvent).detail;
		const folder = detail?.folder ?? $selectedFolder;
		if (!wanghFolderIdFromFolder(folder)) return;
		// Keep folder browsing on the resident conversation instead of routing home.
		event.preventDefault();
		if (detail?.newChat === true) {
			selectedFolder.set(folder);
			await initNewChat({ fresh: true });
			return;
		}
		if ($chatId) return;
		if (!target) { await initNewChat(); return; }
		await workspaceSelection.select({ projectId: wanghProjectIdFromFolder(folder), folderId: wanghFolderIdFromFolder(folder) });
	}

	function blankDraft() {
		return target !== null && !$chatId && !loading && !loadError && !surface?.hasError();
	}
	function newChat(event: Event) {
		event.preventDefault();
		const deletedChatId = (event as CustomEvent<{ deletedChatId?: string }>).detail?.deletedChatId;
		if (deletedChatId && deletedChatId === $chatId) {
			void leaveDeletedChat();
			return;
		}
		if (blankDraft() && !target?.folderId && !$selectedFolder) return;
		selectedFolder.set(null);
		pendingPanel = null;
		surface?.resetWorkspace();
		void initNewChat({ fresh: true });
	}

	async function leaveDeletedChat() {
		selectedFolder.set(null);
		pendingPanel = null;
		coldOpenId = '';
		surfaceRevision += 1;
		await initNewChat({ fresh: true, replaceRoute: true });
	}

	function openChat(event: Event) {
		const id = (event as CustomEvent<{ id?: unknown }>).detail?.id;
		if (typeof id !== 'string' || !id.trim()) return;
		event.preventDefault();
		if ($confirmedChatDeletions.has(id) || $pendingChatActions.has(id)) return;
		const navigation = Symbol();
		pendingChatNavigation = navigation;
		// Open the resident conversation while SvelteKit loads its route module.
		void navigate(id, '');
		void goto(`/c/${encodeURIComponent(id)}`).catch(error => {
			if (destroyed || pendingChatNavigation !== navigation) return;
			console.error('Could not navigate to conversation', error);
			toast.error($i18n.t('Could not open conversation'));
			navigationId = undefined;
			void navigate(chatIdProp.trim(), $page.url.search);
		}).finally(() => {
			if (pendingChatNavigation === navigation) pendingChatNavigation = null;
		});
	}

	function folderDeleted(event: Event) {
		const folderId = (event as CustomEvent<{ folderId?: unknown }>).detail?.folderId;
		if (typeof folderId !== 'string' ||
			(target ? target.folderId : $selectedFolder?.id) !== folderId) return;
		selectedFolder.set(null);
		pendingPanel = null;
		surface?.resetWorkspace();
		void initNewChat({ fresh: true });
	}

	/**
	 * A market choice fills the open composer in its current mode, keeping its
	 * extensions. Only when no conversation is open here (another page sent the
	 * request) or the open one uses an image model does it start a new draft,
	 * in the market's folder and the default mode.
	 */
	async function startSkillDraft(request: SkillDraftRequest, inPlace: boolean) {
		startingSkillDraft = true;
		try {
			if (!inPlace || !surface || !target || target.isImageModel || loadError) {
				selectedFolder.set(request.folder);
				// `work` here only excludes image models; the mode stays the draft default.
				await initNewChat({ fresh: true, work: true });
			}
			if (!surface || !target) throw new Error($i18n.t('The composer is unavailable. Try again shortly.'));
			surface.useSkillInDraft({ ...request, chatId: target.id });
		} catch (error) {
			window.dispatchEvent(new CustomEvent('wangh:skill-market-use-result', {
				detail: { requestId: request.requestId, ok: false, error: error instanceof Error ? error.message : String(error) }
			}));
		} finally { startingSkillDraft = false; }
	}
	function skillDraft(event: Event) {
		event.preventDefault();
		void startSkillDraft((event as CustomEvent<SkillDraftRequest>).detail, true);
	}

	async function navigate(id: string, search: string) {
		if (navigationId === `${id}${search}`) return;
		const initialNavigation = navigationId === undefined;
		navigationId = `${id}${search}`;
		if (!id) {
			if (!startingSkillDraft) await initNewChat();
			const token = localStorage.token;
			if (!initialNavigation || !hasLoadedBanners(token)) {
				void getBanners(token).then(value => {
					if (destroyed || localStorage.token !== token) return;
					banners.set(value);
					markBannersLoaded(token);
				}).catch(error => console.error('Could not load banners', error));
			}
		} else if (target?.id !== id || loading || loadError) {
			await loadChat(id);
		}
	}

	async function initNewChat(options: { fresh?: boolean; work?: boolean; modelId?: string; replaceRoute?: boolean } = {}) {
		if (!options.fresh && blankDraft()) return;
		chatLoad?.abort();
		chatLoad = null;
		pendingMovedWorkspace = null;
		workspaceSelection.reset();
		const defaults = $config?.default_models?.split(',') ?? [];
		const requested = $page.url.searchParams.get('models') || $page.url.searchParams.get('model');
		const key = `wangh:dsh:home-draft:${$user.id}`;
		const saved = restoreHomeDraft && !options.fresh ? sessionStorage.getItem(key) : null;
		const restoredModel = saved ? sessionStorage.getItem(`${key}:model`) : null;
		const selected = options.modelId ? [options.modelId] : requested ? requested.split(',')
			: restoredModel ? [restoredModel] : $settings.models?.length ? $settings.models : defaults;
		requestedDraftModels = selected;
		draftWork = options.work ?? false;
		const available = options.work ? $models.filter(model => !isImageModel(model.id)) : $models;
		const modelId = resolveNewChatModelSelection(selected, available, defaults)[0] ?? '';
		restoreHomeDraft = false;
		const id = saved && /^draft-[a-f0-9]{32}$/.test(saved) ? saved : `draft-${uuidv4().replaceAll('-', '')}`;
		sessionStorage.setItem(key, id);
		chatId.set('');
		chatTitle.set('');
		target = { id, modelId, isImageModel: isImageModel(modelId), projectId: wanghProjectIdFromFolder($selectedFolder), folderId: wanghFolderIdFromFolder($selectedFolder), workspace: null };
		loading = false;
		loadError = '';
		if ($mobile) showControls.set(false);
		showArtifacts.set(false);
		navigationId = '';
		const routePending = pendingChatNavigation !== null;
		pendingChatNavigation = null;
		if ($page.url.pathname !== '/' || routePending || options.replaceRoute) await goto('/', { replaceState: true, noScroll: true, keepFocus: true });
		await tick();
	}

	async function loadChat(id: string) {
		if ($confirmedChatDeletions.has(id) || $pendingChatActions.has(id)) {
			await leaveDeletedChat();
			return;
		}
		chatLoad?.abort();
		pendingMovedWorkspace = null;
		workspaceSelection.reset();
		const controller = new AbortController();
		const token = localStorage.token;
		const isCurrent = () => chatLoad === controller && !controller.signal.aborted &&
			!destroyed && localStorage.token === token;
		chatLoad = controller;
		loading = true;
		loadError = '';
		chatId.set(id);
		// First open on this page: start the conversation frame now instead of
		// after the open request. The server serves a bound chat's own model and
		// workspace; a legacy chat imported below restarts the frame once.
		const coldStart = !surface;
		if (coldStart) {
			coldOpenId = id;
			target = { id, modelId: '', isImageModel: false, projectId: null, folderId: null, workspace: null };
		}
		try {
			const chat = await openNativeChat(token, id, controller.signal);
			if (!isCurrent()) return;
			const workspace = parseDshWorkspaceBinding(chat.workspace);
			if (!workspace || workspace.chatId !== id) throw new Error('Invalid conversation workspace');
			const modelId = chat.chat.models[0] ?? '';
			selectedFolder.set($folders.find(folder => folder.id === workspace.folderId) ?? null);
			chatTitle.set($chatTitleUpdates[id] ?? chat.title);
			watchChatState(id, $chatTitleUpdates[id] ?? chat.title);
			target = { id, modelId, isImageModel: isImageModel(modelId), projectId: workspace.projectId, folderId: workspace.folderId ?? null, workspace };
			if (coldStart && chat.imported) surface?.restart();
		} catch (error) {
			if (!isCurrent()) return;
			if (error instanceof OpenNativeChatError && error.chatMissing) {
				await leaveDeletedChat();
				return;
			}
			console.error('Could not open conversation', error);
			loadError = $i18n.t('Could not open conversation');
		} finally {
			if (chatLoad === controller) {
				const applyMove = isCurrent() && !loadError;
				loading = false;
				chatLoad = null;
				const moved = takePendingMovedWorkspace();
				if (moved?.chatId === id && applyMove) {
					applyMovedWorkspace(moved);
				}
			}
		}
	}

	async function chatEvent(event) {
		if (event.chat_id !== $chatId) return;
		if (event.data?.type === 'chat:tags') {
			tags.set(await getAllTags(localStorage.token));
		}
	}

	onMount(() => {
		restoreHomeDraft = !chatIdProp && window.location.pathname === '/';
		window.addEventListener('wangh:new-chat', newChat);
		window.addEventListener('wangh:open-chat', openChat);
		window.addEventListener('wangh:folder-selected', selectFolder);
		window.addEventListener('wangh:folder-deleted', folderDeleted);
		window.addEventListener(CHAT_FOLDER_MOVED_EVENT, chatFolderMoved);
		window.addEventListener('wangh:skill-draft', skillDraft);
		const connection = $socket;
		connection?.on('events', chatEvent);
		if ($pendingSkillDraft) {
			const request = $pendingSkillDraft;
			pendingSkillDraft.set(null);
			void startSkillDraft(request, false);
		}
		mounted = true;
		return () => {
			window.removeEventListener('wangh:new-chat', newChat);
			window.removeEventListener('wangh:open-chat', openChat);
			window.removeEventListener('wangh:folder-selected', selectFolder);
			window.removeEventListener('wangh:folder-deleted', folderDeleted);
			window.removeEventListener(CHAT_FOLDER_MOVED_EVENT, chatFolderMoved);
			window.removeEventListener('wangh:skill-draft', skillDraft);
			connection?.off('events', chatEvent);
		};
	});
	onDestroy(() => {
		destroyed = true;
		chatLoad?.abort();
		workspaceSelection.reset();
	});
</script>

<svelte:head>
	<title>{$settings.showChatTitleInTab !== false && $chatTitle ? `${$chatTitle.slice(0, 30)}${$chatTitle.length > 30 ? '...' : ''} • ${$WEBUI_NAME}` : $WEBUI_NAME}</title>
</svelte:head>

<div id="chat-container" class="relative flex h-screen max-h-[100dvh] w-full min-w-0 flex-col overflow-hidden transition-width duration-200 {$showSidebar ? 'md:max-w-[calc(100%-var(--sidebar-width))]' : ''}">
	<Navbar
		chat={{ id: $chatId, chat: { title: $chatTitle, models: target ? [target.modelId] : [], wangh_surface: 'dsh' } }}
		showDshUtilities={target !== null && !loading && !loadError}
		onOpenDshPanel={openPanel} {initNewChat}
	/>
	<div id="chat-pane" class="relative flex min-h-0 flex-1 flex-col overflow-hidden">
		{#if target?.modelId || (target && target.id === coldOpenId)}
			<div class="flex min-h-0 flex-1 flex-col" class:invisible={Boolean(loadError)} inert={loading || Boolean(loadError)}>
				{#key surfaceRevision}
					<DshSurface bind:this={surface} chatId={target.id} modelId={target.modelId} isImageModel={target.isImageModel}
						navigationPending={loading}
						workspaceBinding={target.workspace} chatTitle={$chatTitle} projectId={target.projectId} folderId={target.folderId}
						locale={$i18n.language} {backgroundImageUrl} onPromptAccepted={promptAccepted} onModelSelected={modelSelected}
						onReady={ready} onWorkspaceBound={workspaceBound} onChatForked={chatForked} />
				{/key}
			</div>
		{/if}
		{#if loadError}
			<div class="absolute inset-0 flex flex-col items-center justify-center gap-3 text-sm text-gray-500" role="alert">
				<p>{loadError}</p>
				<button type="button" class="rounded-lg px-3 py-1.5 hover:bg-gray-100 dark:hover:bg-gray-800" on:click={() => loadChat($chatId)}>{$i18n.t('Retry')}</button>
			</div>
		{:else if !loading && target && !target.modelId && target.id !== coldOpenId && $modelCatalogStatus !== 'loading'}
			<div class="absolute inset-0 flex flex-col items-center justify-center gap-3 px-4 text-center text-sm text-gray-500" role="alert">
				<p>{$i18n.t($modelCatalogStatus === 'unauthorized' ? 'Your session has expired. Sign in again.' : $modelCatalogStatus === 'error' ? 'Failed to load models' : 'No models available')}</p>
				<button type="button" class="rounded-lg px-3 py-1.5 hover:bg-gray-100 dark:hover:bg-gray-800" on:click={() => {
					if ($modelCatalogStatus === 'unauthorized') {
						localStorage.removeItem('token');
						window.location.assign('/auth');
					} else window.location.reload();
				}}>{$i18n.t($modelCatalogStatus === 'unauthorized' ? 'Sign in' : 'Refresh')}</button>
			</div>
		{:else if !target?.modelId && target?.id !== coldOpenId && (loading || target)}
			<div class="absolute inset-0 flex items-center justify-center gap-2 text-sm text-gray-500" role="status"><Spinner className="size-4" />{$i18n.t('Loading conversation')}</div>
		{/if}
	</div>
</div>
