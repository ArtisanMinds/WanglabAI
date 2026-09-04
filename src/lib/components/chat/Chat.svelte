<script context="module" lang="ts">
	let activeChatOwner: symbol | null = null;
	let latestChatInstance = 0;
</script>

<script lang="ts">
	import { v4 as uuidv4 } from 'uuid';
	import { toast } from 'svelte-sonner';
	import { PaneGroup, Pane, type PaneAPI } from 'paneforge';

	import { getContext, onDestroy, onMount, tick } from 'svelte';
	import { fade } from 'svelte/transition';
	const i18n: Writable<i18nType> = getContext('i18n');

	import { goto } from '$app/navigation';
	import { page } from '$app/stores';

	import type { Writable } from 'svelte/store';
	import type { i18n as i18nType } from 'i18next';
	import { WEBUI_API_BASE_URL, WEBUI_BASE_URL } from '$lib/constants';

	import {
		chatId,
		chats,
		config,
		models,
		settings,
		showSidebar,
		WEBUI_NAME,
		banners,
		user,
		socket,
		showControls,
		currentChatPage,
		mobile,
		chatTitle,
		tags as allTags,
		showArtifacts,
		artifactContents,
		selectedFolder,
		pinnedChats,
		showEmbeds,
		refreshFolderChatLists
	} from '$lib/stores';

	import {
		convertMessagesToHistory,
		copyToClipboard,
		createMessagesList,
		getCodeBlockContents
	} from '$lib/utils';

	import {
		archiveChatById,
		branchChatById,
		createNewChat,
		deleteChatById,
		getChatById,
		getChatList,
		getAllTags,
		getPinnedChatList,
		updateChatById,
		updateChatFolderIdById
	} from '$lib/apis/chats';
	import { generateOpenAIChatCompletion } from '$lib/apis/openai';
	import { stopTask, stopTasksByChatId, getTaskIdsByChatId, handleError } from '$lib/apis';
	import Navbar from '$lib/components/chat/Navbar.svelte';
	import DshSurface from './DshSurface.svelte';
	import { parseDshWorkspaceBinding, type DshWorkspaceBinding } from '$lib/utils/dshSurface';
	import { readChatErrorMessage } from '$lib/utils/chatError';
	import EventConfirmDialog from '../common/ConfirmDialog.svelte';
	import Spinner from '../common/Spinner.svelte';
	import { getBanners } from '$lib/apis/configs';
	import {
		isDshBoundChat,
		normalizeDshAgentPreset,
		resolveBlankChatSurface,
		resolveNewChatAgentPreset,
		resolveNewChatModelSelection,
		shouldReuseBlankDshDraft,
		wanghFolderIdFromFolder,
		wanghProjectIdFromFolder,
		type DshAgentPreset
	} from '$lib/utils/wangh';

	export let chatIdProp = '';

	let loading = true;

	let controlPane: PaneAPI | undefined;
	let controlPaneComponent: any;

	let messageInput: any;
	let messagesComponent: any;

	// The OpenWebUI message tree exists only for the retained image-generation
	// surface. Keep it out of the conversational entry chunk: DSH users should
	// never download or parse the legacy composer, navigator, and controls.
	let drawingComponents: null | {
		MessageInput: any;
		Messages: any;
		ChatNavigator: any;
		ChatControls: any;
		Placeholder: any;
		FilesOverlay: any;
	} = null;
	let drawingComponentsPromise: Promise<void> | null = null;
	let drawingComponentsError = '';
	let folderComponents: null | { FolderTitle: any; FolderPlaceholder: any } = null;
	let folderComponentsPromise: Promise<void> | null = null;

	const loadFolderComponents = () => {
		if (folderComponents !== null) return Promise.resolve();
		if (folderComponentsPromise !== null) return folderComponentsPromise;
		folderComponentsPromise = Promise.all([
			import('./Placeholder/FolderTitle.svelte'),
			import('./Placeholder/FolderPlaceholder.svelte')
		])
			.then(([titleModule, placeholderModule]) => {
				folderComponents = {
					FolderTitle: titleModule.default,
					FolderPlaceholder: placeholderModule.default
				};
			})
			.catch(() => {
				folderComponentsPromise = null;
			});
		return folderComponentsPromise;
	};

	const loadDrawingComponents = () => {
		if (drawingComponents !== null) return Promise.resolve();
		if (drawingComponentsPromise !== null) return drawingComponentsPromise;
		drawingComponentsError = '';
		drawingComponentsPromise = Promise.all([
			import('$lib/components/chat/MessageInput.svelte'),
			import('$lib/components/chat/Messages.svelte'),
			import('$lib/components/chat/ChatNavigator.svelte'),
			import('./ChatControls.svelte'),
			import('./Placeholder.svelte'),
			import('./MessageInput/FilesOverlay.svelte')
		])
			.then(
				([
					messageInputModule,
					messagesModule,
					navigatorModule,
					controlsModule,
					placeholderModule,
					overlayModule
				]) => {
					drawingComponents = {
						MessageInput: messageInputModule.default,
						Messages: messagesModule.default,
						ChatNavigator: navigatorModule.default,
						ChatControls: controlsModule.default,
						Placeholder: placeholderModule.default,
						FilesOverlay: overlayModule.default
					};
				}
			)
			.catch((reason: unknown) => {
				drawingComponentsPromise = null;
				drawingComponentsError = reason instanceof Error ? reason.message : String(reason);
			});
		return drawingComponentsPromise;
	};

	let autoScroll = true;
	let messagesContainerElement: HTMLDivElement;
	let visibleMessages: { id: string; [key: string]: any }[] = [];

	let navbarElement;
	let dshSurfaceElement: { openPanel: (panel: 'workspace' | 'terminal') => void } | null = null;
	let pendingDshPanel: 'workspace' | 'terminal' | null = null;

	let showEventConfirmation = false;
	let eventConfirmationTitle = '';
	let eventConfirmationMessage = '';
	let eventConfirmationInput = false;
	let eventConfirmationInputPlaceholder = '';
	let eventConfirmationInputValue = '';
	let eventConfirmationInputType = '';
	let eventCallback = null;

	let selectedModels = [''];

	let generating = false;
	let dragged = false;
	const generationControllers = new Set<AbortController>();

	let chat = null;
	let history: { messages: Record<string, any>; currentId: string | null } = {
		messages: {},
		currentId: null
	};
	let params: Record<string, any> = {};

	let taskIds: string[] | null = null;

	// Chat Input
	let prompt = '';
	let files: any[] = [];
	let agentPreset: DshAgentPreset = 'standard';
	type ConversationSurface = 'unresolved' | 'dsh' | 'drawing';
	let conversationSurface: ConversationSurface = 'unresolved';
	let dshBound = false;
	let dshActive = false;
	let folderLanding = false;
	// A browser-only DSH draft keeps the native surface usable without creating
	// an OpenWebUI chat row until the first prompt is accepted.
	let dshDraftId = '';
	type DshDraftTarget = {
		modelId: string;
		projectId: number | null;
		folderId: string | null;
	};
	type PreparedDshDraft = DshDraftTarget & { binding: DshWorkspaceBinding };
	let preparedDshDraft: PreparedDshDraft | null = null;
	let dshDraftPreparation:
		| (DshDraftTarget & {
				controller: AbortController;
				promise: Promise<void>;
		  })
		| null = null;
	let suppliedDshWorkspace: DshWorkspaceBinding | null = null;
	let residentDshChatId = '';
	let workspaceBindController: AbortController | null = null;
	let workspaceBindKey = '';
	$: conversationSurface =
		dshBound || Boolean(dshDraftId)
			? 'dsh'
			: !chatIdProp && !$chatId
				? resolveBlankChatSurface(selectedModels, $models)
				: conversationSurfaceFor(selectedModels, $models);
	// Once a chat owns a durable DSH session, the native session remains the
	// conversation authority even if stale OpenWebUI model state changes. The
	// DSH composer owns model and reasoning selection for that session.
	$: dshActive = dshBound || conversationSurface === 'dsh';
	$: if (!dshActive) residentDshChatId = '';
	$: if (dshActive && ($chatId || dshDraftId)) residentDshChatId = $chatId || dshDraftId;
	$: centralConversation = dshActive && Boolean(residentDshChatId);
	$: if (!$selectedFolder) folderLanding = false;
	$: if (folderLanding) void loadFolderComponents();
	$: if (!dshActive && conversationSurface === 'drawing') void loadDrawingComponents();

	// Message queue for storing messages while generating
	type QueuedMessage = { id: string; prompt: string; files: any[] };
	type CodeBlockContents = {
		codeBlocks: Array<{ lang: string; code: string }>;
		html: string;
		css: string;
		js: string;
	};
	let messageQueue: QueuedMessage[] = [];
	let branchingMessageId: string | null = null;
	let processingMessageQueueGeneration: number | null = null;
	let chatLoadGeneration = 0;
	let handledHomeKey = '';
	let chatDestroyed = false;
	let ownedChatId = '';
	let submissionStartTail: { generation: number; promise: Promise<void> } | null = null;
	let firstChatCreation: { generation: number; promise: Promise<string | undefined> } | null = null;
	let activeResponseBatch: {
		generation: number;
		chatId: string;
		messageIds: Set<string>;
	} | null = null;
	let latestChatListRefresh = 0;
	let chatListRefreshState: {
		generation: number;
		chatId: string;
		queued: boolean;
	} | null = null;
	const chatOwner = Symbol();
	const chatInstance = ++latestChatInstance;

	const setOwnedChatId = (id: string) => {
		if (chatDestroyed || chatInstance !== latestChatInstance) return false;

		ownedChatId = id;
		activeChatOwner = chatOwner;
		chatId.set(id);
		return true;
	};

	const isCurrentChatLoad = (targetChatId: string, generation: number) =>
		!chatDestroyed &&
		chatInstance === latestChatInstance &&
		activeChatOwner === chatOwner &&
		generation === chatLoadGeneration &&
		(chatIdProp.trim() === targetChatId ||
			(dshDraftId === targetChatId && chatIdProp.trim() === '')) &&
		$chatId === targetChatId;

	const isActiveChatGeneration = (targetChatId: string, generation: number) =>
		!chatDestroyed &&
		chatInstance === latestChatInstance &&
		activeChatOwner === chatOwner &&
		generation === chatLoadGeneration &&
		$chatId === targetChatId;

	const isCurrentChatOperation = (generation: number) =>
		!chatDestroyed && chatInstance === latestChatInstance && generation === chatLoadGeneration;

	const invalidatePendingChatOperations = (preserveDshSurface = false) => {
		submissionStartTail = null;
		firstChatCreation = null;
		if (!preserveDshSurface) {
			dshBound = false;
			dshDraftId = '';
		}
		activeResponseBatch = null;
		processingMessageQueueGeneration = null;
		latestChatListRefresh += 1;
	};

	const refreshChatListForGeneration = (targetChatId: string, generation: number) => {
		if (!targetChatId || !isActiveChatGeneration(targetChatId, generation)) {
			return Promise.resolve();
		}

		if (
			chatListRefreshState?.generation === generation &&
			chatListRefreshState.chatId === targetChatId
		) {
			latestChatListRefresh += 1;
			chatListRefreshState.queued = true;
			return Promise.resolve();
		}

		const refreshGeneration = ++latestChatListRefresh;
		const refreshState = {
			generation,
			chatId: targetChatId,
			queued: false
		};
		chatListRefreshState = refreshState;

		const refresh = async (requestGeneration: number): Promise<void> => {
			const refreshedChats = await getChatList(localStorage.token, 1).catch((error) => {
				console.error('Failed to refresh chat list:', error);
				return null;
			});

			if (!isActiveChatGeneration(targetChatId, generation)) {
				return;
			}

			if (refreshState.queued) {
				refreshState.queued = false;
				return refresh(++latestChatListRefresh);
			}

			if (refreshedChats === null) return;

			if (requestGeneration !== latestChatListRefresh || chatListRefreshState !== refreshState) {
				return;
			}

			currentChatPage.set(1);
			chats.set(refreshedChats);
		};

		return refresh(refreshGeneration).finally(() => {
			if (chatListRefreshState === refreshState) {
				chatListRefreshState = null;
			}
		});
	};

	const adoptMaterializedDshChat = () => {
		folderLanding = false;
		let newlyMaterialized = false;
		if (!$chatId && dshDraftId) {
			const materializedId = dshDraftId;
			if (setOwnedChatId(materializedId)) {
				dshBound = true;
				newlyMaterialized = true;
				window.history.replaceState(window.history.state, '', `/c/${materializedId}`);
			}
		}
		const targetChatId = $chatId;
		const operationGeneration = chatLoadGeneration;
		if (!targetChatId || !isActiveChatGeneration(targetChatId, operationGeneration)) return null;
		return { targetChatId, operationGeneration, newlyMaterialized };
	};

	const refreshDshSidebar = (
		targetChatId: string | undefined = $chatId,
		folderId?: string | null
	) => {
		// DSH owns the transcript, while OpenWebUI owns the sidebar row and its
		// native folder index. Sidebar owns folder reload ordering so one workspace
		// change does not fan out through both the registry and the folder index.
		if (targetChatId) {
			void refreshChatListForGeneration(targetChatId, chatLoadGeneration);
		}
		window.dispatchEvent(
			new CustomEvent('wangh:sidebar-refresh', {
				detail: folderId === undefined ? {} : { folderId }
			})
		);
	};

	const handleDshPromptAccepted = (): boolean => {
		const adopted = adoptMaterializedDshChat();
		if (adopted?.newlyMaterialized) refreshDshSidebar(adopted.targetChatId);
		return adopted?.newlyMaterialized === true;
	};

	const handleDshWorkspaceBound = (binding: { folderId?: string | null }) => {
		// A browser draft has no sidebar row. The first accepted prompt performs
		// the only refresh needed after OpenWebUI materializes it.
		refreshDshSidebar($chatId || undefined, binding.folderId ?? null);
	};

	const createDshDraftId = () => `draft-${crypto.randomUUID().replaceAll('-', '')}`;

	const prepareNextDshDraft = (requestedModelId = selectedModels[0] ?? '') => {
		const modelId = requestedModelId.trim();
		const projectId = wanghProjectIdFromFolder($selectedFolder);
		const folderId = wanghFolderIdFromFolder($selectedFolder);
		const matchesTarget = (target: DshDraftTarget | null) =>
			target?.modelId === modelId && target.projectId === projectId && target.folderId === folderId;
		if (!dshActive || !modelId || chatDestroyed || matchesTarget(preparedDshDraft)) {
			return Promise.resolve();
		}
		if (matchesTarget(dshDraftPreparation)) return dshDraftPreparation!.promise;

		dshDraftPreparation?.controller.abort();
		const controller = new AbortController();
		const draftId = createDshDraftId();
		const query = new URLSearchParams({ model: modelId });
		if (projectId !== null) query.set('projectId', String(projectId));
		if (folderId !== null) query.set('folderId', folderId);
		const promise = fetch(
			`${WEBUI_API_BASE_URL}/wanglab/dsh/chats/${encodeURIComponent(draftId)}/_wangh/prepare?${query}`,
			{
				method: 'POST',
				credentials: 'same-origin',
				headers: { Accept: 'application/json' },
				signal: controller.signal
			}
		)
			.then(async (response) => {
				if (!response.ok) throw new Error(`HTTP ${response.status}`);
				const binding = parseDshWorkspaceBinding(await response.json());
				if (
					binding === null ||
					binding.chatId !== draftId ||
					binding.projectId !== projectId ||
					(binding.folderId ?? null) !== folderId
				) {
					throw new Error('Invalid prepared DSH workspace');
				}
				if (!controller.signal.aborted) {
					preparedDshDraft = { modelId, projectId, folderId, binding };
				}
			})
			.catch((error) => {
				if (!controller.signal.aborted) console.error('Failed to prepare next DSH draft:', error);
			})
			.finally(() => {
				if (dshDraftPreparation?.controller === controller) dshDraftPreparation = null;
			});
		dshDraftPreparation = { modelId, projectId, folderId, controller, promise };
		return promise;
	};

	const takePreparedDshDraft = (modelId: string) => {
		dshDraftPreparation?.controller.abort();
		dshDraftPreparation = null;
		const projectId = wanghProjectIdFromFolder($selectedFolder);
		const folderId = wanghFolderIdFromFolder($selectedFolder);
		const prepared =
			preparedDshDraft?.modelId === modelId &&
			preparedDshDraft.binding.projectId === projectId &&
			(preparedDshDraft.binding.folderId ?? null) === folderId
				? preparedDshDraft
				: null;
		preparedDshDraft = null;
		suppliedDshWorkspace = prepared?.binding ?? null;
		return prepared?.binding.chatId ?? createDshDraftId();
	};

	const handleDshModelSelected = (modelId: string) => {
		if (selectedModels.length === 1 && selectedModels[0] === modelId) return;
		selectedModels = [modelId];
		if (preparedDshDraft?.modelId !== modelId) preparedDshDraft = null;
		void prepareNextDshDraft(modelId);
	};
	const openDshPanel = (panel: 'workspace' | 'terminal') => {
		if (dshSurfaceElement === null) {
			pendingDshPanel = panel;
			return;
		}
		dshSurfaceElement.openPanel(panel);
	};
	const handleDshReady = () => {
		if (pendingDshPanel !== null) {
			const panel = pendingDshPanel;
			pendingDshPanel = null;
			dshSurfaceElement?.openPanel(panel);
		}
		void prepareNextDshDraft();
	};
	const bindFolderToDshWorkspace = async (folder: any = $selectedFolder) => {
		const projectId = wanghProjectIdFromFolder(folder);
		let targetChatId = residentDshChatId || $chatId || dshDraftId;
		if (!targetChatId) return;
		const folderId = wanghFolderIdFromFolder(folder);
		const key = `${targetChatId}:${projectId ?? ''}:${folderId ?? ''}`;
		if (key === workspaceBindKey) return;
		workspaceBindKey = key;
		workspaceBindController?.abort();
		const controller = new AbortController();
		workspaceBindController = controller;
		try {
			const query = new URLSearchParams();
			if (selectedModels[0]) query.set('model', selectedModels[0]);
			const response = await fetch(
				`${WEBUI_API_BASE_URL}/wanglab/dsh/chats/${encodeURIComponent(targetChatId)}/_wangh/workspace${query.size ? `?${query}` : ''}`,
				{
					method: 'PUT',
					credentials: 'same-origin',
					headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
					body: JSON.stringify({ projectId, folderId }),
					signal: controller.signal
				}
			);
			if (!response.ok) throw new Error(`HTTP ${response.status}`);
			if (controller.signal.aborted) return;
			const binding = parseDshWorkspaceBinding(await response.json());
			if (binding === null || binding.chatId !== targetChatId) {
				throw new Error('Invalid workspace binding');
			}
			window.dispatchEvent(new CustomEvent('wangh:workspace-bound', { detail: binding }));
		} catch (error) {
			if (!controller.signal.aborted) {
				if (workspaceBindKey === key) workspaceBindKey = '';
				console.error('Failed to bind DSH workspace:', error);
			}
		} finally {
			if (workspaceBindController === controller) workspaceBindController = null;
		}
	};
	const resetForFolderLanding = () => {
		chatLoadGeneration += 1;
		invalidatePendingChatOperations(false);
		setOwnedChatId('');
		chat = null;
		history = { messages: {}, currentId: null };
		params = {};
		prompt = '';
		files = [];
		messageQueue = [];
		taskIds = null;
		chatTitle.set('');
		loading = false;
		folderLanding = true;
	};
	const handleFolderSelected = async (event: Event) => {
		const detail = (event as CustomEvent<{ folderId?: unknown; folder?: unknown }>).detail;
		if (typeof detail?.folderId !== 'string' || detail.folderId === '') return;
		const folder = detail.folder ?? $selectedFolder;
		const dshSurface =
			dshActive ||
			conversationSurface === 'dsh' ||
			resolveBlankChatSurface(selectedModels, $models) === 'dsh';
		if (dshSurface) {
			folderLanding = false;
			const previousDraftId = dshDraftId;
			await initNewChat();
			// A newly allocated draft carries the selected folder in the first
			// workspace request. An existing blank draft needs an explicit rebind.
			if (previousDraftId === dshDraftId) await bindFolderToDshWorkspace(folder);
			return;
		}
		resetForFolderLanding();
	};
	const retainBlankDshDraft = () => {
		if (!shouldReuseBlankDshDraft(dshActive, $chatId, dshDraftId, history)) return false;
		if (`${window.location.pathname}${window.location.search}${window.location.hash}` !== '/') {
			window.history.replaceState(window.history.state, '', '/');
		}
		return true;
	};
	const handleHostNewChat = (event: Event) => {
		// Let navigation controls keep this Chat instance and its native DSH
		// document alive. initNewChat replaces /c/... with / after the frame has
		// been rebound, so a SvelteKit route transition is unnecessary.
		event.preventDefault();
		if (retainBlankDshDraft()) return;
		folderLanding = false;
		if ($selectedFolder) selectedFolder.set(null);
		void initNewChat();
	};

	$: if (chatIdProp) {
		navigateHandler();
	}

	const navigateHandler = async () => {
		const targetChatId = chatIdProp.trim();
		folderLanding = false;
		const loadGeneration = ++chatLoadGeneration;
		const retainDshRuntime = dshActive && Boolean($chatId || dshDraftId);
		invalidatePendingChatOperations(retainDshRuntime);
		loading = !retainDshRuntime;

		// Save current queue to sessionStorage before navigating away
		if (messageQueue.length > 0 && $chatId) {
			sessionStorage.setItem(`chat-queue-${$chatId}`, JSON.stringify(messageQueue));
		}

		prompt = '';
		messageInput?.setText('');

		files = [];
		messageQueue = [];

		const storageChatInput = sessionStorage.getItem(
			`chat-input${targetChatId ? `-${targetChatId}` : ''}`
		);

		const loaded = targetChatId ? await loadChat(targetChatId, loadGeneration) : false;
		if (!isCurrentChatLoad(targetChatId, loadGeneration)) {
			return;
		}

		if (loaded) {
			await tick();
			if (!isCurrentChatLoad(targetChatId, loadGeneration)) return;
			loading = false;
			const loadedSurface = conversationSurfaceFor(selectedModels, $models);
			if (loadedSurface === 'drawing') {
				window.setTimeout(() => {
					if (isCurrentChatLoad(targetChatId, loadGeneration)) scrollToBottom();
				}, 0);
			}

			await tick();
			if (!isCurrentChatLoad(targetChatId, loadGeneration)) return;

			if (loadedSurface === 'drawing') {
				// Only the image-generation surface consumes OpenWebUI drafts and queues.
				const storedQueueData = sessionStorage.getItem(`chat-queue-${targetChatId}`);
				if (storedQueueData) {
					try {
						const restoredQueue = JSON.parse(storedQueueData);

						if (restoredQueue.length > 0) {
							sessionStorage.removeItem(`chat-queue-${targetChatId}`);
							const hasPendingTask = taskIds !== null && taskIds.length > 0;
							if (!hasPendingTask) {
								files = restoredQueue.flatMap((m) => m.files);
								await tick();
								if (!isCurrentChatLoad(targetChatId, loadGeneration)) return;
								const combinedPrompt = restoredQueue.map((m) => m.prompt).join('\n\n');
								await submitPrompt(combinedPrompt);
							} else {
								messageQueue = restoredQueue;
							}
						}
					} catch {
						sessionStorage.removeItem(`chat-queue-${targetChatId}`);
					}
				}

				if (storageChatInput) {
					try {
						const input = JSON.parse(storageChatInput);

						messageInput?.setText(input.prompt);
						files = input.files ?? [];
					} catch {
						sessionStorage.removeItem(`chat-input-${targetChatId}`);
					}
				}

				document.getElementById('chat-input')?.focus();
			}
		} else {
			await goto('/');
		}
	};

	const onSelect = async (e) => {
		const { type, data } = e;

		if (type === 'prompt') {
			messageInput?.setText(data);
		}
	};

	$: if (selectedModels && chatIdProp !== '') {
		saveSessionSelectedModels();
	}

	const saveSessionSelectedModels = () => {
		const selectedModelsString = JSON.stringify(selectedModels);
		if (
			selectedModels.length === 0 ||
			(selectedModels.length === 1 && selectedModels[0] === '') ||
			sessionStorage.selectedModels === selectedModelsString
		) {
			return;
		}
		sessionStorage.selectedModels = selectedModelsString;
	};

	const showMessage = async (message, scroll = true) => {
		const _chatId = JSON.parse(JSON.stringify($chatId));
		let _messageId = JSON.parse(JSON.stringify(message.id));

		let messageChildrenIds = [];
		if (_messageId === null) {
			messageChildrenIds = Object.keys(history.messages).filter(
				(id) => history.messages[id].parentId === null
			);
		} else {
			messageChildrenIds = history.messages[_messageId].childrenIds;
		}

		while (messageChildrenIds.length !== 0) {
			_messageId = messageChildrenIds.at(-1);
			messageChildrenIds = history.messages[_messageId].childrenIds;
		}

		history.currentId = _messageId;

		await tick();

		if (($settings?.scrollOnBranchChange ?? true) && scroll) {
			const messageElement = document.getElementById(`message-${message.id}`);
			if (messageElement) {
				messageElement.scrollIntoView({ behavior: 'smooth', block: 'start' });
			}
		}

		await tick();
		await tick();
		await tick();

		saveChatHandler(_chatId, history);
	};

	const finalizeInterruptedResponseMessage = (messageId: string | null | undefined) => {
		if (!messageId || !history?.messages?.[messageId]) return;

		const interruptedMessage = history.messages[messageId];
		interruptedMessage.done = true;
		delete interruptedMessage._estimatedTokens;
		history.messages[messageId] = interruptedMessage;
	};

	const getOutputText = (output: unknown) => {
		if (!Array.isArray(output)) {
			return '';
		}

		return output
			.filter((item) => item?.type === 'message' && Array.isArray(item.content))
			.map((item) =>
				item.content
					.map((part) => (part?.text === undefined || part?.text === null ? '' : String(part.text)))
					.join('')
			)
			.filter((text) => text.trim())
			.join('\n');
	};

	const chatEventHandler = async (event, cb) => {
		if (event.chat_id !== $chatId) return;
		const type = event?.data?.type ?? null;
		const data = event?.data?.data ?? null;
		if (type === 'chat:title') {
			chatTitle.set(data);
			refreshDshSidebar(event.chat_id);
			return;
		}
		if (type === 'chat:tags') {
			const generation = chatLoadGeneration;
			const [updatedChat, updatedTags] = await Promise.all([
				getChatById(localStorage.token, event.chat_id).catch(() => null),
				getAllTags(localStorage.token).catch(() => null)
			]);
			if (!isActiveChatGeneration(event.chat_id, generation)) return;
			if (updatedChat) chat = updatedChat;
			if (updatedTags) allTags.set(updatedTags);
			return;
		}
		if (conversationSurface !== 'drawing') return;
		await tick();
		let message = history.messages[event.message_id];

		if (message) {
			if (type === 'status') {
				if (message?.statusHistory) {
					message.statusHistory.push(data);
				} else {
					message.statusHistory = [data];
				}
			} else if (type === 'chat:completion') {
				chatCompletionEventHandler(data, message, event.chat_id);
			} else if (type === 'chat:tasks:cancel') {
				finalizeInterruptedResponseMessage(message?.id);
				const responseBatch = activeResponseBatch;
				if (
					responseBatch?.generation === chatLoadGeneration &&
					responseBatch.chatId === event.chat_id
				) {
					responseBatch.messageIds.delete(event.message_id);
					if (responseBatch.messageIds.size === 0) {
						activeResponseBatch = null;
						taskIds = null;
						await processMessageQueue();
					}
				}
			} else if (type === 'chat:message:delta' || type === 'message') {
				message.content += data.content;
			} else if (type === 'chat:message' || type === 'replace') {
				message.content = data.content;
			} else if (type === 'chat:message:files' || type === 'files') {
				message.files = data.files;
			} else if (type === 'chat:message:embeds' || type === 'embeds') {
				message.embeds = data.embeds;

				// Auto-scroll to the embed once it's rendered in the DOM
				await tick();
				setTimeout(() => {
					const embedEl = document.getElementById(`${event.message_id}-embeds-container`);
					if (embedEl) {
						embedEl.scrollIntoView({ behavior: 'smooth', block: 'center' });
					}
				}, 100);
			} else if (type === 'chat:message:error') {
				message.error = data.error;
			} else if (type === 'chat:message:favorite') {
				// Update message favorite status
				message.favorite = data.favorite;
			} else if (type === 'source' || type === 'citation') {
				if (data?.type === 'code_execution') {
					// Code execution; update existing code execution by ID, or add new one.
					if (!message?.code_executions) {
						message.code_executions = [];
					}

					const existingCodeExecutionIndex = message.code_executions.findIndex(
						(execution) => execution.id === data.id
					);

					if (existingCodeExecutionIndex !== -1) {
						message.code_executions[existingCodeExecutionIndex] = data;
					} else {
						message.code_executions.push(data);
					}

					message.code_executions = message.code_executions;
				} else {
					// Regular source.
					if (message?.sources) {
						message.sources.push(data);
					} else {
						message.sources = [data];
					}
				}
			} else if (type === 'notification') {
				const toastType = data?.type ?? 'info';
				const toastContent = data?.content ?? '';

				if (toastType === 'success') {
					toast.success(toastContent);
				} else if (toastType === 'error') {
					toast.error(toastContent);
				} else if (toastType === 'warning') {
					toast.warning(toastContent);
				} else {
					toast.info(toastContent);
				}
			} else if (type === 'confirmation') {
				eventCallback = cb;

				eventConfirmationInput = false;
				showEventConfirmation = true;

				eventConfirmationTitle = data.title;
				eventConfirmationMessage = data.message;
			} else if (type === 'input') {
				eventCallback = cb;

				eventConfirmationInput = true;
				showEventConfirmation = true;

				eventConfirmationTitle = data.title;
				eventConfirmationMessage = data.message;
				eventConfirmationInputPlaceholder = data.placeholder;
				eventConfirmationInputValue = data?.value ?? '';
				eventConfirmationInputType = data?.type ?? '';
			}

			history.messages[event.message_id] = message;
		}
	};

	const onMessageHandler = async (event: {
		origin: string;
		data: { type: string; text: string };
	}) => {
		if (event.origin !== window.origin) {
			return;
		}
		if (conversationSurface !== 'drawing') return;

		if (event.data.type === 'action:submit') {
			console.debug(event.data.text);

			if (prompt !== '') {
				await tick();
				submitPrompt(prompt);
			}
		}

		// Replace with your iframe's origin
		if (event.data.type === 'input:prompt') {
			console.debug(event.data.text);

			const inputElement = document.getElementById('chat-input');

			if (inputElement) {
				messageInput?.setText(event.data.text);
				inputElement.focus();
			}
		}

		if (event.data.type === 'input:prompt:submit') {
			console.debug(event.data.text);

			if (event.data.text !== '') {
				await tick();
				submitPrompt(event.data.text);
			}
		}
	};

	onMount(() => {
		loading = true;
		window.addEventListener('message', onMessageHandler);
		window.addEventListener('wangh:new-chat', handleHostNewChat);
		window.addEventListener('wangh:folder-selected', handleFolderSelected);
		$socket?.on('events', chatEventHandler);

		const pageSubscribe = page.subscribe(async (p) => {
			if (p.url.pathname !== '/') {
				handledHomeKey = '';
				return;
			}

			const homeKey = `${p.url.pathname}${p.url.search}`;
			if (handledHomeKey === homeKey) return;
			handledHomeKey = homeKey;

			await tick();
			if (!folderLanding && !$selectedFolder) await initNewChat();

			// Re-fetch banners on navigation to homepage so newly configured banners appear
			try {
				banners.set(await getBanners(localStorage.token).catch(() => []));
			} catch (e) {
				console.error('Failed to refresh banners:', e);
			}
		});

		const showControlsSubscribe = showControls.subscribe(async (value) => {
			await tick();
			if (conversationSurface === 'drawing' && controlPane && !$mobile) {
				try {
					if (value) {
						controlPaneComponent?.openPane();
					} else {
						controlPane.collapse();
					}
				} catch {
					// Paneforge may be unmounted while the store notification is in flight.
				}
			}

			if (!value) {
				showArtifacts.set(false);
				showEmbeds.set(false);
			}
		});

		return () => {
			try {
				pageSubscribe();
				showControlsSubscribe();
				window.removeEventListener('message', onMessageHandler);
				window.removeEventListener('wangh:new-chat', handleHostNewChat);
				window.removeEventListener('wangh:folder-selected', handleFolderSelected);
				$socket?.off('events', chatEventHandler);
			} catch (e) {
				console.error(e);
			}
		};
	});

	const onHistoryChange = (history, surface: ConversationSurface) => {
		if (history && surface === 'drawing') {
			cancelAnimationFrame(contentsRAF);
			contentsRAF = requestAnimationFrame(() => {
				getContents();
				contentsRAF = null;
			});
		} else {
			artifactContents.set([]);
		}
	};

	$: onHistoryChange(history, conversationSurface);

	const getContents = () => {
		const messages = history ? createMessagesList(history, history.currentId) : [];
		let contents = [];
		messages.forEach((message) => {
			if (message?.role !== 'user' && message?.content) {
				const {
					codeBlocks: codeBlocks,
					html: htmlContent,
					css: cssContent,
					js: jsContent
				} = getCodeBlockContents(message.content) as CodeBlockContents;

				if (htmlContent || cssContent || jsContent) {
					const renderedContent = `
                        <!DOCTYPE html>
                        <html lang="en">
                        <head>
                            <meta charset="UTF-8">
                            <meta name="viewport" content="width=device-width, initial-scale=1.0">
							<${''}style>
								body {
									background-color: white; /* Ensure the iframe has a white background */
								}

								${cssContent}
							</${''}style>
                        </head>
                        <body>
                            ${htmlContent}

							<${''}script>
                            	${jsContent}
							</${''}script>
                        </body>
                        </html>
                    `;
					contents = [...contents, { type: 'iframe', content: renderedContent }];
				} else {
					// Check for SVG content
					for (const block of codeBlocks) {
						if (block.lang === 'svg' || (block.lang === 'xml' && block.code.includes('<svg'))) {
							contents = [...contents, { type: 'svg', content: block.code }];
						}
					}
				}
			}
		});

		artifactContents.set(contents);
	};
	//////////////////////////
	// Web functions
	//////////////////////////

	const initNewChat = async () => {
		if (retainBlankDshDraft()) return;
		if (folderLanding && $selectedFolder && !chatIdProp && !$chatId) {
			loading = false;
			return;
		}
		folderLanding = false;
		const operationGeneration = ++chatLoadGeneration;
		const retainDshRuntime = dshActive && Boolean($chatId || dshDraftId);
		const retainedModels = retainDshRuntime ? selectedModels.filter(Boolean) : [];
		invalidatePendingChatOperations(retainDshRuntime);
		loading = !retainDshRuntime;
		if (!setOwnedChatId('')) return;
		chatTitle.set('');
		const defaultModels = $config?.default_models ? $config?.default_models.split(',') : [];

		if ($page.url.searchParams.get('models') || $page.url.searchParams.get('model')) {
			const urlModels = (
				$page.url.searchParams.get('models') ||
				$page.url.searchParams.get('model') ||
				''
			)?.split(',');

			selectedModels = urlModels;
			if (urlModels.length === 1) {
				if ($models.length > 0 && !$models.find((m) => m.id === urlModels[0])) {
					// Model not found; open model selector and prefill
					const modelSelectorButton = document.getElementById('model-selector-0-button');
					if (modelSelectorButton) {
						modelSelectorButton.click();
						await tick();

						const modelSelectorInput = document.getElementById(
							'model-search-input'
						) as HTMLInputElement | null;
						if (modelSelectorInput) {
							modelSelectorInput.focus();
							modelSelectorInput.value = urlModels[0];
							modelSelectorInput.dispatchEvent(new Event('input'));
						}
					}
				}
			}
		} else {
			if (retainedModels.length > 0) {
				selectedModels = retainedModels;
			} else {
				if (sessionStorage.selectedModels) {
					// Set from session storage (temporary selection)
					selectedModels = JSON.parse(sessionStorage.selectedModels);
					sessionStorage.removeItem('selectedModels');
				} else {
					if ($settings?.models) {
						// Set from user settings
						selectedModels = $settings?.models;
					} else if (defaultModels && defaultModels.length > 0) {
						// Set from default models
						selectedModels = defaultModels;
					}
				}
			}
		}

		selectedModels = resolveNewChatModelSelection(selectedModels, $models, defaultModels);

		if ($mobile) {
			showControls.set(false);
		}
		showArtifacts.set(false);
		if (!isCurrentChatOperation(operationGeneration)) return;

		if (window.location.pathname.includes('/c/')) {
			window.history.replaceState(window.history.state, '', `/`);
		}

		autoScroll = true;

		history = {
			messages: {},
			currentId: null
		};

		params = {};
		agentPreset = resolveNewChatAgentPreset(undefined);
		taskIds = null;
		messageQueue = [];

		const initialSurface = resolveBlankChatSurface(selectedModels, $models);
		if (initialSurface === 'dsh') {
			dshDraftId = takePreparedDshDraft(selectedModels[0] ?? '');
			dshBound = false;
		} else {
			dshDraftId = '';
			suppliedDshWorkspace = null;
			dshBound = false;
		}
		if (!isCurrentChatOperation(operationGeneration)) return;

		loading = false;
		await tick();
		if (!isCurrentChatOperation(operationGeneration)) return;

		if (initialSurface === 'drawing') {
			const storageChatInput = sessionStorage.getItem('chat-input');
			if (storageChatInput) {
				try {
					const input = JSON.parse(storageChatInput);
					messageInput?.setText(input.prompt ?? '');
					files = input.files ?? [];
				} catch {
					sessionStorage.removeItem('chat-input');
				}
			}
		}

		// Query-string prompt submission belongs to the retained image-generation
		// flow. DSH owns all conversational prompt submission from its iframe.
		if (initialSurface === 'drawing' && $page.url.searchParams.get('q')) {
			const q = $page.url.searchParams.get('q') ?? '';
			messageInput?.setText(q);

			if (q) {
				if (($page.url.searchParams.get('submit') ?? 'true') === 'true') {
					await tick();
					if (!isCurrentChatOperation(operationGeneration)) return;
					submitPrompt(q);
				}
			}
		}

		if (initialSurface === 'drawing') {
			const chatInput = document.getElementById('chat-input');
			setTimeout(() => {
				if (isCurrentChatOperation(operationGeneration)) chatInput?.focus();
			}, 0);
		}
	};

	const loadChat = async (targetChatId: string, generation: number) => {
		if (!setOwnedChatId(targetChatId)) return false;
		dshDraftId = '';

		const loadedChat = await getChatById(localStorage.token, targetChatId).catch(() => null);
		if (!loadedChat || !isCurrentChatLoad(targetChatId, generation)) return false;

		const chatContent = loadedChat.chat;
		if (!chatContent) return false;

		chat = loadedChat;
		selectedModels =
			(chatContent?.models ?? undefined) !== undefined
				? chatContent.models
				: [chatContent.models ?? ''];

		if (!($user?.role === 'admin' || ($user?.permissions?.chat?.multiple_models ?? true))) {
			selectedModels = selectedModels.length > 0 ? [selectedModels[0]] : [''];
		}

		// The API projects durable AgentSessions to an explicit marker. Model type
		// cannot identify ownership because legacy OpenWebUI chats use the same models.
		const isBoundToDsh = isDshBoundChat(chatContent);
		if (!isCurrentChatLoad(targetChatId, generation)) return false;
		dshBound = isBoundToDsh;
		let taskRes: { task_ids?: string[] } | null = null;
		if (!isBoundToDsh) {
			taskRes = await getTaskIdsByChatId(localStorage.token, targetChatId).catch(() => null);
		}
		if (!isCurrentChatLoad(targetChatId, generation)) return false;

		history = isBoundToDsh
			? { messages: {}, currentId: null }
			: (chatContent?.history ?? undefined) !== undefined
				? chatContent.history
				: convertMessagesToHistory(chatContent.messages);
		chatTitle.set(chatContent.title);
		params = isBoundToDsh ? {} : (chatContent?.params ?? {});
		const persistedAgentPreset = chatContent?.agentPreset ?? chatContent?.agent_preset;
		agentPreset =
			persistedAgentPreset === undefined ||
			persistedAgentPreset === null ||
			persistedAgentPreset === ''
				? 'standard'
				: normalizeDshAgentPreset(persistedAgentPreset);
		autoScroll = true;

		if (history.currentId) {
			for (const message of Object.values(history.messages)) {
				if (message && message.role === 'assistant') {
					message.done = true;
				}
			}
		}

		taskIds = isBoundToDsh ? null : (taskRes?.task_ids ?? null);
		await tick();

		return isCurrentChatLoad(targetChatId, generation);
	};

	const scrollToBottom = async (behavior: ScrollBehavior = 'auto') => {
		await tick();
		if (messagesContainerElement) {
			messagesContainerElement.scrollTo({
				top: messagesContainerElement.scrollHeight,
				behavior
			});
			requestAnimationFrame(() => {
				requestAnimationFrame(() => {
					if (messagesContainerElement) {
						messagesContainerElement.scrollTo({
							top: messagesContainerElement.scrollHeight,
							behavior
						});
					}
				});
			});
		}
	};

	const navigateToChatMessage = async (messageId: string) => {
		autoScroll = false;
		await messagesComponent?.ensureMessageVisible?.(messageId);
	};

	let inputResizeRAF = null;

	const followInputResizeToBottom = (until: number) => {
		if (messagesContainerElement) {
			messagesContainerElement.scrollTop = messagesContainerElement.scrollHeight;
		}

		if (performance.now() < until) {
			inputResizeRAF = requestAnimationFrame(() => followInputResizeToBottom(until));
		} else {
			inputResizeRAF = null;
		}
	};

	const handleMessageInputResize = async (
		event: CustomEvent<{ follow: boolean; phase: 'start' | 'end' }>
	) => {
		if (!event.detail?.follow) return;
		if (inputResizeRAF) {
			cancelAnimationFrame(inputResizeRAF);
			inputResizeRAF = null;
		}

		await tick();
		followInputResizeToBottom(performance.now() + (event.detail.phase === 'start' ? 360 : 80));
	};

	onDestroy(() => {
		chatDestroyed = true;
		dshDraftPreparation?.controller.abort();
		dshDraftPreparation = null;
		workspaceBindController?.abort();
		workspaceBindController = null;
		chatLoadGeneration += 1;
		invalidatePendingChatOperations();
		if (inputResizeRAF) {
			cancelAnimationFrame(inputResizeRAF);
		}
		if (activeChatOwner === chatOwner && $chatId === ownedChatId) {
			activeChatOwner = null;
			chatId.set('');
			chatTitle.set('');
		}
	});

	let scrollRAF = null;
	let contentsRAF = null;
	const scheduleScrollToBottom = () => {
		if (!scrollRAF) {
			scrollRAF = requestAnimationFrame(async () => {
				scrollRAF = null;
				await scrollToBottom();
			});
		}
	};
	const chatCompletedHandler = async (_chatId, _modelId, responseMessageId, messages) => {
		const operationGeneration = chatLoadGeneration;
		try {
			if (_chatId) {
				const savedChat = await updateChatById(localStorage.token, _chatId, {
					models: selectedModels,
					messages: messages,
					history: history,
					params: params,
					agentPreset
				});
				if (!isActiveChatGeneration(_chatId, operationGeneration)) return;
				chat = savedChat;
				void refreshChatListForGeneration(_chatId, operationGeneration);
			}
		} finally {
			if (isActiveChatGeneration(_chatId, operationGeneration)) {
				const responseBatch = activeResponseBatch;
				const trackedResponse =
					responseBatch?.generation === operationGeneration &&
					responseBatch.chatId === _chatId &&
					responseBatch.messageIds.has(responseMessageId);

				if (trackedResponse) {
					responseBatch.messageIds.delete(responseMessageId);
					if (responseBatch.messageIds.size === 0 && activeResponseBatch === responseBatch) {
						activeResponseBatch = null;
						taskIds = null;
						await processMessageQueue();
					}
				} else if (!responseBatch) {
					taskIds = null;
					await processMessageQueue();
				}
			}
		}
	};

	const getChatEventEmitter = async (modelId: string, chatId: string = '') => {
		return setInterval(() => {
			$socket?.emit('usage', {
				action: 'chat',
				model: modelId,
				chat_id: chatId
			});
		}, 1000);
	};

	const branchMessage = async (messageId: string) => {
		if (!messageId || branchingMessageId || !$chatId) return;

		const message = history.messages?.[messageId];
		if (message?.role !== 'assistant' || !message.done) return;

		branchingMessageId = messageId;
		try {
			const branchedChat = await branchChatById(localStorage.token, $chatId, messageId);
			if (!branchedChat?.id) throw new Error($i18n.t('Failed to create branch'));

			currentChatPage.set(1);
			chats.set(await getChatList(localStorage.token, $currentChatPage));
			await goto(`/c/${branchedChat.id}`);
			toast.success($i18n.t('Switched to new branch'));
		} catch (error) {
			toast.error(
				typeof error === 'string'
					? error
					: error instanceof Error
						? error.message
						: $i18n.t('Failed to create branch')
			);
		} finally {
			branchingMessageId = null;
		}
	};

	const createMessagePair = async (userPrompt) => {
		messageInput?.setText('');
		if (selectedModels.length === 0) {
			toast.error($i18n.t('Model not selected'));
		} else {
			const modelId = selectedModels[0];
			const model = $models.filter((m) => m.id === modelId).at(0);

			if (!model) {
				toast.error($i18n.t('Model not found'));
				return;
			}

			const messages = createMessagesList(history, history.currentId);
			const parentMessage = messages.length !== 0 ? messages.at(-1) : null;

			const userMessageId = uuidv4();
			const responseMessageId = uuidv4();

			const userMessage = {
				id: userMessageId,
				parentId: parentMessage ? parentMessage.id : null,
				childrenIds: [responseMessageId],
				role: 'user',
				content: userPrompt ? userPrompt : `[PROMPT] ${userMessageId}`,
				timestamp: Math.floor(Date.now() / 1000)
			};

			const responseMessage = {
				id: responseMessageId,
				parentId: userMessageId,
				childrenIds: [],
				role: 'assistant',
				content: `[RESPONSE] ${responseMessageId}`,
				done: true,

				model: modelId,
				modelName: model.name ?? model.id,
				modelIdx: 0,
				timestamp: Math.floor(Date.now() / 1000)
			};

			if (parentMessage) {
				parentMessage.childrenIds.push(userMessageId);
				history.messages[parentMessage.id] = parentMessage;
			}
			history.messages[userMessageId] = userMessage;
			history.messages[responseMessageId] = responseMessage;

			history.currentId = responseMessageId;

			await tick();

			if (autoScroll) {
				scrollToBottom();
			}

			if (!$chatId) {
				const joinedPendingCreation = firstChatCreation?.generation === chatLoadGeneration;
				const createdChatId = await initChatHandler(history);
				if (joinedPendingCreation && createdChatId) {
					await saveChatHandler(createdChatId, history);
				}
			} else {
				await saveChatHandler($chatId, history);
			}
		}
	};

	const chatCompletionEventHandler = async (data, message, chatId) => {
		const { done, choices, content, output, sources, selected_model_id, error, usage } = data;

		// Store raw OR-aligned output items from backend
		if (output) {
			message.output = output;
			message.content = getOutputText(output) || message.content;
		}

		if (error) {
			await handleOpenAIError(error, message);
		}

		if (sources && !message?.sources) {
			message.sources = sources;
		}

		if (choices) {
			if (choices[0]?.message?.content) {
				// Non-stream response
				message.content += choices[0]?.message?.content;
			} else {
				// Stream response
				let value = choices[0]?.delta?.content ?? '';
				if (!(message.content == '' && value == '\n')) {
					message.content += value;

					if (navigator.vibrate && ($settings?.hapticFeedback ?? false)) {
						navigator.vibrate(5);
					}
				}
			}
		}

		if (content) {
			message.content = content;

			if (navigator.vibrate && ($settings?.hapticFeedback ?? false)) {
				navigator.vibrate(5);
			}
		}

		if (selected_model_id) {
			message.selectedModelId = selected_model_id;
		}

		if (usage) {
			message.usage = {
				...(message.usage ?? {}),
				...usage
			};
		}

		history.messages[message.id] = message;

		if (done) {
			message.done = true;

			if ($settings.responseAutoCopy) {
				copyToClipboard(message.content);
			}

			history.messages[message.id] = message;

			await tick();
			if (autoScroll) {
				scrollToBottom();
			}

			await chatCompletedHandler(
				chatId,
				message.model,
				message.id,
				createMessagesList(history, message.id)
			);
		}
		await tick();

		if (autoScroll) {
			scheduleScrollToBottom();
		}
	};

	//////////////////////////
	// Chat functions
	//////////////////////////

	function isDrawingModel(model: any) {
		const capabilities = model?.info?.meta?.capabilities ?? {};
		return Boolean(
			capabilities.is_image_model === true ||
				['image', 'image_generation'].includes(String(model?.type ?? ''))
		);
	}

	function conversationSurfaceFor(modelIds: string[], modelCatalog: any[]): ConversationSurface {
		const requestedIds = modelIds.filter(Boolean);
		const resolvedModels = requestedIds
			.map((modelId) => modelCatalog.find((model) => model.id === modelId))
			.filter(Boolean);

		if (resolvedModels.some((model) => !isDrawingModel(model))) return 'dsh';
		if (
			requestedIds.length > 0 &&
			resolvedModels.length === requestedIds.length &&
			resolvedModels.every(isDrawingModel)
		) {
			return 'drawing';
		}
		return 'unresolved';
	}

	$: if (
		!chatIdProp &&
		!loading &&
		!$chatId &&
		!folderLanding &&
		resolveBlankChatSurface(selectedModels, $models) === 'dsh' &&
		!dshDraftId
	) {
		dshDraftId = createDshDraftId();
		suppliedDshWorkspace = null;
	}

	const validatePromptSubmission = (userPrompt: string, submittedFiles: any[]) => {
		const promptText = typeof userPrompt === 'string' ? userPrompt.trim() : '';

		if (promptText === '' && submittedFiles.length === 0) {
			toast.error($i18n.t('Please enter a prompt'));
			return false;
		}
		const harnessModelCount = selectedModels.filter((modelId) => {
			const model = $models.find((item) => item.id === modelId);
			return model && !isDrawingModel(model);
		}).length;
		if (harnessModelCount > 0 && selectedModels.length > 1) {
			toast.error($i18n.t('Select one model for conversations'));
			return false;
		}
		if (
			selectedModels.includes('') ||
			selectedModels.some((modelId) => !$models.some((model) => model.id === modelId))
		) {
			toast.error($i18n.t('Model not selected'));
			return false;
		}
		if (
			submittedFiles.some((file) => ['uploading', 'waiting', 'processing'].includes(file.status))
		) {
			toast.error(
				$i18n.t(`Oops! There are files still uploading. Please wait for the upload to complete.`)
			);
			return false;
		}
		return true;
	};

	const removeQueuedMessages = (queuedMessages: QueuedMessage[]) => {
		const queuedMessageIds = new Set(queuedMessages.map((message) => message.id));
		messageQueue = messageQueue.filter((message) => !queuedMessageIds.has(message.id));
	};

	const takeQueuedMessages = () => {
		const queuedMessages = messageQueue;
		removeQueuedMessages(queuedMessages);
		return queuedMessages;
	};

	const restoreQueuedMessages = (queuedMessages: QueuedMessage[]) => {
		messageQueue = [...queuedMessages, ...messageQueue];
	};

	const queuePromptSubmission = (userPrompt: string, submittedFiles: any[]) => {
		messageQueue = [
			...messageQueue,
			{
				id: uuidv4(),
				prompt: userPrompt,
				files: submittedFiles
			}
		];
		messageInput?.setText('');
		prompt = '';
		files = [];
	};

	const processMessageQueue = async () => {
		if (conversationSurface !== 'drawing') return;
		const queueGeneration = chatLoadGeneration;
		const responseBatchActive = activeResponseBatch?.generation === queueGeneration;
		if (
			processingMessageQueueGeneration === queueGeneration ||
			messageQueue.length === 0 ||
			taskIds?.length > 0 ||
			responseBatchActive ||
			!$chatId
		)
			return;

		processingMessageQueueGeneration = queueGeneration;
		const queuedMessages = takeQueuedMessages();
		try {
			await submitPrompt(queuedMessages.map((message) => message.prompt).join('\n\n'), {
				files: queuedMessages.flatMap((message) => message.files)
			});
		} catch (error) {
			restoreQueuedMessages(queuedMessages);
			throw error;
		} finally {
			if (processingMessageQueueGeneration === queueGeneration) {
				processingMessageQueueGeneration = null;
			}
		}
	};

	const submitPrompt = async (
		userPrompt: string,
		options: { _raw?: boolean; files?: any[] } = {}
	) => {
		if (conversationSurface !== 'drawing') return;
		const submissionGeneration = chatLoadGeneration;
		const { files: optionFiles, ...submitOptions } = options;
		const submittedFiles = structuredClone(optionFiles ?? files);
		if (!validatePromptSubmission(userPrompt, submittedFiles)) return;

		const runSubmission = async () => {
			if (!isCurrentChatOperation(submissionGeneration)) return;

			await submitPromptInternal(userPrompt, submitOptions, submittedFiles);
		};

		const activeSubmissionStart =
			submissionStartTail?.generation === submissionGeneration ? submissionStartTail.promise : null;

		if (activeSubmissionStart && ($settings?.enableMessageQueue ?? true)) {
			queuePromptSubmission(userPrompt, submittedFiles);
			return;
		}

		const submission = activeSubmissionStart
			? activeSubmissionStart.then(runSubmission)
			: runSubmission();
		const tail = submission.catch(() => undefined);
		submissionStartTail = { generation: submissionGeneration, promise: tail };

		try {
			await submission;
		} finally {
			const ownsSubmissionTail = submissionStartTail?.promise === tail;
			if (ownsSubmissionTail) {
				submissionStartTail = null;
			}

			if (
				ownsSubmissionTail &&
				isCurrentChatOperation(submissionGeneration) &&
				$chatId &&
				messageQueue.length > 0 &&
				!(taskIds?.length > 0) &&
				!activeResponseBatch
			) {
				await processMessageQueue();
			}
		}
	};

	const submitPromptInternal = async (
		userPrompt: string,
		{ _raw = false } = {},
		submittedFiles: any[] = []
	) => {
		const operationGeneration = chatLoadGeneration;
		const validSelectedModels = selectedModels.map((modelId) =>
			$models.some((model) => model.id === modelId) ? modelId : ''
		);
		if (JSON.stringify(selectedModels) !== JSON.stringify(validSelectedModels)) {
			selectedModels = validSelectedModels;
		}

		// Include the request-start window before the backend has returned task IDs.
		const responseBatchActive = activeResponseBatch?.generation === operationGeneration;
		if ((taskIds !== null && taskIds.length > 0) || responseBatchActive) {
			if ($settings?.enableMessageQueue ?? true) {
				queuePromptSubmission(userPrompt, submittedFiles);
				return;
			} else {
				// Interrupt: stop current generation and proceed
				await stopResponse();
				await tick();
				if (!isCurrentChatOperation(operationGeneration)) return;
			}
		}

		if (history?.currentId) {
			const lastMessage = history.messages[history.currentId];

			if (lastMessage.error && !lastMessage.content) {
				// Error in response
				toast.error($i18n.t(`Oops! There was an error in the previous response.`));
				return;
			}
		}

		messageInput?.setText('');
		prompt = '';

		const messages = createMessagesList(history, history.currentId);
		const _files = submittedFiles;

		files = [];
		messageInput?.setText('');

		// Create user message
		let userMessageId = uuidv4();
		let userMessage = {
			id: userMessageId,
			parentId: messages.length !== 0 ? messages.at(-1).id : null,
			childrenIds: [],
			role: 'user',
			content: userPrompt,
			files: _files.length > 0 ? _files : undefined,
			timestamp: Math.floor(Date.now() / 1000), // Unix epoch
			models: selectedModels
		};

		// Add message to history and Set currentId to messageId
		history.messages[userMessageId] = userMessage;
		history.currentId = userMessageId;

		// Append messageId to childrenIds of parent message
		if (messages.length !== 0) {
			history.messages[messages.at(-1).id].childrenIds.push(userMessageId);
		}

		// focus on chat input
		const chatInput = document.getElementById('chat-input');
		chatInput?.focus();

		saveSessionSelectedModels();

		await sendMessage(history, userMessageId, { newChat: true });
	};

	const sendMessage = async (
		_history,
		parentId: string,
		{
			messages = null,
			modelId = null,
			modelIdx = null,
			newChat = false
		}: {
			messages?: any[] | null;
			modelId?: string | null;
			modelIdx?: number | null;
			newChat?: boolean;
		} = {}
	) => {
		const operationGeneration = chatLoadGeneration;

		if (autoScroll) {
			scrollToBottom();
		}

		let _chatId = JSON.parse(JSON.stringify($chatId));
		_history = structuredClone(_history);

		const responseMessageIds: Record<PropertyKey, string> = {};
		// If modelId is provided, use it, else use selected model
		let selectedModelIds = modelId ? [modelId] : selectedModels;

		// Create response messages for each selected model
		for (const [_modelIdx, modelId] of selectedModelIds.entries()) {
			const model = $models.filter((m) => m.id === modelId).at(0);

			if (model) {
				let responseMessageId = uuidv4();
				let responseMessage = {
					parentId: parentId,
					id: responseMessageId,
					childrenIds: [],
					role: 'assistant',
					content: '',
					model: model.id,
					modelName: model.name ?? model.id,
					modelIdx: modelIdx ? modelIdx : _modelIdx,
					timestamp: Math.floor(Date.now() / 1000) // Unix epoch
				};

				// Add message to history and Set currentId to messageId
				history.messages[responseMessageId] = responseMessage;
				history.currentId = responseMessageId;

				// Append messageId to childrenIds of parent message
				if (parentId !== null && history.messages[parentId]) {
					// Add null check before accessing childrenIds
					history.messages[parentId].childrenIds = [
						...history.messages[parentId].childrenIds,
						responseMessageId
					];
				}

				responseMessageIds[`${modelId}-${modelIdx ? modelIdx : _modelIdx}`] = responseMessageId;
			}
		}
		history = history;

		// Create new chat if newChat is true and first user message
		if (newChat && _history.messages[_history.currentId].parentId === null) {
			const createdChatId = await initChatHandler(_history);
			if (!createdChatId) return;
			_chatId = createdChatId;
		}

		const responseMessageIdValues = Object.values(responseMessageIds);
		activeResponseBatch = responseMessageIdValues.length
			? {
					generation: operationGeneration,
					chatId: _chatId,
					messageIds: new Set(responseMessageIdValues)
				}
			: null;

		await tick();

		_history = structuredClone(history);
		// Save chat after all messages have been created
		await saveChatHandler(_chatId, _history);

		const startResults = await Promise.allSettled(
			selectedModelIds.map(async (modelId, _modelIdx) => {
				const model = $models.filter((m) => m.id === modelId).at(0);

				if (model) {
					let responseMessageId =
						responseMessageIds[`${modelId}-${modelIdx ? modelIdx : _modelIdx}`];
					const chatEventEmitter = await getChatEventEmitter(model.id, _chatId);
					let taskStarted = false;

					try {
						scrollToBottom();
						taskStarted = await sendMessageSocket(
							model,
							messages && messages.length > 0
								? messages
								: createMessagesList(_history, responseMessageId),
							_history,
							responseMessageId,
							_chatId
						);
					} finally {
						if (!taskStarted) {
							const responseBatch = activeResponseBatch;
							if (
								responseBatch?.generation === operationGeneration &&
								responseBatch.chatId === _chatId
							) {
								responseBatch.messageIds.delete(responseMessageId);
								if (responseBatch.messageIds.size === 0) {
									activeResponseBatch = null;
									taskIds = null;
								}
							}
						}
						if (chatEventEmitter) clearInterval(chatEventEmitter);
					}
				} else {
					toast.error($i18n.t(`Model {{modelId}} not found`, { modelId }));
				}
			})
		);
		const failedStart = startResults.find(
			(result): result is PromiseRejectedResult => result.status === 'rejected'
		);
		if (failedStart) throw failedStart.reason;

		if (!activeResponseBatch && messageQueue.length > 0) {
			taskIds = null;
			await processMessageQueue();
		}
	};

	const sendMessageSocket = async (
		model: any,
		_messages: any[],
		_history: any,
		responseMessageId: string,
		_chatId: string
	) => {
		const responseMessage = _history.messages[responseMessageId];
		const userMessage = _history.messages[responseMessage.parentId];
		const drawingModel = isDrawingModel(model);

		scrollToBottom();
		await tick();

		const stream =
			model?.info?.params?.stream_response ??
			$settings?.params?.stream_response ??
			params?.stream_response ??
			true;

		const drawingParams = { ...($settings?.params ?? {}), ...(params ?? {}) };
		delete drawingParams.system;
		let messages: any[];
		if (drawingModel) {
			const modelSupportsVision = model.info?.meta?.capabilities?.vision ?? true;
			messages = _messages
				.map((message) => {
					const imageFiles = modelSupportsVision
						? (message?.files ?? []).filter(
								(file: any) =>
									file.type === 'image' || (file?.content_type ?? '').startsWith('image/')
							)
						: [];
					const content = message?.merged?.content ?? message.content;
					return {
						role: message.role,
						...(message.role === 'user' && imageFiles.length > 0
							? {
									content: [
										{ type: 'text', text: content },
										...imageFiles.map((file: any) => ({
											type: 'image_url',
											image_url: { url: file.url }
										}))
									]
								}
							: { content })
					};
				})
				.filter(
					(message) =>
						message.role === 'user' ||
						(typeof message.content === 'string'
							? Boolean(message.content.trim())
							: Array.isArray(message.content) && message.content.length > 0)
				);
		} else {
			messages = [
				{
					id: userMessage.id,
					role: 'user',
					content: userMessage.content
				}
			];
		}

		const controller = new AbortController();
		generationControllers.add(controller);
		generating = true;

		const res = await generateOpenAIChatCompletion(
			localStorage.token,
			{
				stream: stream,
				model: model.id,
				messages: messages,
				...(!drawingModel ? { agentPreset } : {}),
				...(drawingModel ? { params: drawingParams } : {}),
				model_item: $models.find((m) => m.id === model.id),

				session_id: $socket?.id,
				chat_id: _chatId,

				id: responseMessageId,
				parent_id: userMessage?.id ?? null,
				parent_message: userMessage,

				...(drawingModel && stream && (model.info?.meta?.capabilities?.usage ?? false)
					? {
							stream_options: {
								include_usage: true
							}
						}
					: {})
			},
			`${WEBUI_BASE_URL}/api`,
			controller.signal
		).catch(async (error) => {
			if (error?.name === 'AbortError') {
				return null;
			}
			await handleOpenAIError(error, responseMessage);
			history.messages[responseMessageId] = responseMessage;
			history.currentId = responseMessageId;

			return null;
		});

		if (res) {
			if (res.error) {
				await handleOpenAIError(res.error, responseMessage);
			} else {
				const responseBatch = activeResponseBatch;
				if (
					res.task_id &&
					responseBatch?.chatId === _chatId &&
					responseBatch?.messageIds.has(responseMessageId)
				) {
					if (taskIds) {
						taskIds.push(res.task_id);
					} else {
						taskIds = [res.task_id];
					}
				}
			}
		}

		generationControllers.delete(controller);
		generating = generationControllers.size > 0;

		await tick();
		scrollToBottom();
		return Boolean(res && !res.error && res.task_id);
	};

	const handleOpenAIError = async (error: unknown, responseMessage) => {
		const summary = $i18n.t(`Uh-oh! There was an issue with the response.`);
		const errorMessage = readChatErrorMessage(error, summary);
		console.error(error);
		toast.error(errorMessage);
		responseMessage.error = {
			content: `${summary}\n${errorMessage}`
		};
		responseMessage.done = true;

		history.messages[responseMessage.id] = responseMessage;
	};

	const stopResponse = async () => {
		for (const controller of generationControllers) {
			controller.abort();
		}
		generationControllers.clear();
		generating = false;

		if ($chatId) {
			const res = await stopTasksByChatId(localStorage.token, $chatId).catch((error) => {
				toast.error(`${error}`);
				return null;
			});

			if (res && !res.status) {
				toast.error($i18n.t('Failed to stop the response'));
			}
		} else if (taskIds) {
			const failedTaskIds = [];
			for (const taskId of taskIds) {
				const res = await stopTask(localStorage.token, taskId).catch((error) => {
					toast.error(`${error}`);
					return null;
				});
				if (!res?.status) {
					failedTaskIds.push(taskId);
				}
			}

			if (failedTaskIds.length > 0) {
				toast.error($i18n.t('Failed to stop the response'));
			}
		}
		taskIds = null;
		activeResponseBatch = null;

		const responseMessage = history.currentId ? history.messages?.[history.currentId] : null;
		if (responseMessage?.role === 'assistant') {
			if (responseMessage.parentId && history.messages[responseMessage.parentId]) {
				for (const messageId of history.messages[responseMessage.parentId].childrenIds) {
					finalizeInterruptedResponseMessage(messageId);
				}
			} else {
				finalizeInterruptedResponseMessage(responseMessage.id);
			}
		}

		if (generating) {
			generating = false;
		}
	};

	const submitMessage = async (parentId, prompt) => {
		let userPrompt = prompt;
		let userMessageId = uuidv4();

		let userMessage = {
			id: userMessageId,
			parentId: parentId,
			childrenIds: [],
			role: 'user',
			content: userPrompt,
			models: selectedModels,
			timestamp: Math.floor(Date.now() / 1000) // Unix epoch
		};

		if (parentId !== null) {
			history.messages[parentId].childrenIds = [
				...history.messages[parentId].childrenIds,
				userMessageId
			];
		}

		history.messages[userMessageId] = userMessage;
		history.currentId = userMessageId;

		await tick();

		if (autoScroll) {
			scrollToBottom();
		}

		await sendMessage(history, userMessageId);
	};

	const regenerateResponse = async (message, suggestionPrompt = null) => {
		if (history.currentId) {
			let userMessage = history.messages[message.parentId];

			if (!userMessage) {
				toast.error($i18n.t('Parent message not found'));
				return;
			}

			if (autoScroll) {
				scrollToBottom();
			}

			await sendMessage(history, userMessage.id, {
				...(suggestionPrompt
					? {
							messages: [
								...createMessagesList(history, message.id),
								{
									role: 'user',
									content: suggestionPrompt
								}
							]
						}
					: {}),
				...((userMessage?.models ?? [...selectedModels]).length > 1
					? {
							// If multiple models are selected, use the model from the message
							modelId: message.model,
							modelIdx: message.modelIdx
						}
					: {})
			});
		}
	};

	const initChatHandler = async (history) => {
		const operationGeneration = chatLoadGeneration;
		const existingChatId = $chatId;
		if (existingChatId) {
			return isActiveChatGeneration(existingChatId, operationGeneration)
				? existingChatId
				: undefined;
		}

		if (firstChatCreation?.generation === operationGeneration) {
			return firstChatCreation.promise;
		}

		const selectedFolderId = $selectedFolder?.id ?? null;
		const selectedProjectId = wanghProjectIdFromFolder($selectedFolder);
		let creationPromise: Promise<string | undefined>;
		creationPromise = (async () => {
			try {
				const createdChat = await createNewChat(
					localStorage.token,
					{
						id: '',
						title: $i18n.t('New Chat'),
						models: selectedModels,
						params: params,
						agentPreset,
						...(conversationSurfaceFor(selectedModels, $models) === 'dsh' || dshBound
							? { wangh_surface: 'dsh' }
							: {}),
						history: history,
						messages: createMessagesList(history, history.currentId),
						tags: [],
						timestamp: Date.now()
					},
					selectedFolderId,
					selectedProjectId
				);
				if (!createdChat?.id || !isActiveChatGeneration('', operationGeneration)) return;

				const createdChatId = createdChat.id;
				if (!setOwnedChatId(createdChatId)) return;
				chat = createdChat;
				window.history.replaceState(window.history.state, '', `/c/${createdChatId}`);
				selectedFolder.set(null);

				if (selectedFolderId) {
					void refreshFolderChatLists(selectedFolderId, createdChat).catch((error) => {
						console.error('Failed to refresh folder chat list:', error);
					});
				}

				return createdChatId;
			} catch (e) {
				handleError(e);
				return undefined;
			} finally {
				if (firstChatCreation?.promise === creationPromise) {
					firstChatCreation = null;
				}
			}
		})();

		firstChatCreation = { generation: operationGeneration, promise: creationPromise };
		return creationPromise;
	};

	const saveChatHandler = async (_chatId, history) => {
		const operationGeneration = chatLoadGeneration;
		try {
			if (_chatId && isActiveChatGeneration(_chatId, operationGeneration)) {
				// Strip _estimatedTokens from history messages before persisting
				// to prevent UI-only cache values from polluting stored data.
				const cleanHistory = { ...history };
				if (cleanHistory.messages) {
					const cleaned = {};
					for (const [id, msg] of Object.entries(cleanHistory.messages)) {
						const { _estimatedTokens, _responseStartedAtMs, _firstTokenAtMs, ...rest } = msg as any;
						cleaned[id] = rest;
					}
					cleanHistory.messages = cleaned;
				}
				const savedChat = await updateChatById(localStorage.token, _chatId, {
					models: selectedModels,
					history: cleanHistory,
					messages: createMessagesList(cleanHistory, cleanHistory.currentId),
					params: params,
					agentPreset,
					...(conversationSurfaceFor(selectedModels, $models) === 'dsh' || dshBound
						? { wangh_surface: 'dsh' }
						: {})
				});
				if (!isActiveChatGeneration(_chatId, operationGeneration)) return;
				chat = savedChat;
				void refreshChatListForGeneration(_chatId, operationGeneration);
			}
		} catch (e) {
			handleError(e);
		}
	};

	const MAX_DRAFT_LENGTH = 5000;
	let saveDraftTimeout: ReturnType<typeof setTimeout> | null = null;

	const saveDraft = async (draft, chatId = null) => {
		if (saveDraftTimeout) {
			clearTimeout(saveDraftTimeout);
		}

		if (draft.prompt !== null && draft.prompt.length < MAX_DRAFT_LENGTH) {
			saveDraftTimeout = setTimeout(async () => {
				await sessionStorage.setItem(
					`chat-input${chatId ? `-${chatId}` : ''}`,
					JSON.stringify(draft)
				);
			}, 500);
		} else {
			sessionStorage.removeItem(`chat-input${chatId ? `-${chatId}` : ''}`);
		}
	};

	const clearDraft = async (chatId = null) => {
		if (saveDraftTimeout) {
			clearTimeout(saveDraftTimeout);
		}
		await sessionStorage.removeItem(`chat-input${chatId ? `-${chatId}` : ''}`);
	};

	const normalizeSubmittedPrompt = (detail: unknown) =>
		typeof detail === 'string' ? detail.replaceAll('\n\n', '\n') : '';

	const handleComposerSubmit = async (detail: unknown, draftChatId = null) => {
		await clearDraft(draftChatId);
		await tick();
		await submitPrompt(normalizeSubmittedPrompt(detail));
	};

	const moveChatHandler = async (chatId, folderId) => {
		if (chatId && folderId) {
			const res = await updateChatFolderIdById(localStorage.token, chatId, folderId).catch(
				(error) => {
					toast.error(`${error}`);
					return null;
				}
			);

			if (res) {
				currentChatPage.set(1);
				chats.set(await getChatList(localStorage.token, $currentChatPage));
				pinnedChats.set(await getPinnedChatList(localStorage.token));
				await refreshFolderChatLists();

				toast.success($i18n.t('Chat moved successfully'));
			}
		} else {
			toast.error($i18n.t('Failed to move chat'));
		}
	};

	const archiveChatHandler = async (id: string) => {
		try {
			await archiveChatById(localStorage.token, id);
			currentChatPage.set(1);
			if (chatIdProp) {
				await goto('/');
			} else {
				// Blank chats keep the homepage component mounted and only replace the
				// browser URL, so this instance must initialize its own successor.
				await initNewChat();
			}
			chats.set(await getChatList(localStorage.token, $currentChatPage));
			pinnedChats.set(await getPinnedChatList(localStorage.token));
			await refreshFolderChatLists();
			toast.success($i18n.t('Chat archived.'));
		} catch (error) {
			console.error('Error archiving chat:', error);
			toast.error($i18n.t('Failed to archive chat.'));
		}
	};
</script>

<svelte:head>
	<title>
		{$settings.showChatTitleInTab !== false && $chatTitle
			? `${$chatTitle.length > 30 ? `${$chatTitle.slice(0, 30)}...` : $chatTitle} • ${$WEBUI_NAME}`
			: `${$WEBUI_NAME}`}
	</title>
</svelte:head>

<EventConfirmDialog
	bind:show={showEventConfirmation}
	title={eventConfirmationTitle}
	message={eventConfirmationMessage}
	input={eventConfirmationInput}
	inputPlaceholder={eventConfirmationInputPlaceholder}
	inputValue={eventConfirmationInputValue}
	inputType={eventConfirmationInputType}
	on:confirm={(e) => {
		if (e.detail) {
			eventCallback(e.detail);
		} else {
			eventCallback(true);
		}
	}}
	on:cancel={() => {
		eventCallback(false);
	}}
/>

<div
	class="h-screen max-h-[100dvh] transition-width duration-200 ease-in-out {$showSidebar
		? '  md:max-w-[calc(100%-var(--sidebar-width))]'
		: ' '} w-full max-w-full flex flex-col"
	id="chat-container"
>
	{#if !loading}
		<div in:fade={{ duration: 50 }} class="w-full h-full flex flex-col">
			{#if $selectedFolder && $selectedFolder?.meta?.background_image_url}
				<div
					class="absolute top-0 left-0 w-full h-full bg-cover bg-center bg-no-repeat"
					style="background-image: url({$selectedFolder?.meta?.background_image_url})  "
				></div>

				<div
					class="absolute top-0 left-0 w-full h-full bg-linear-to-t from-white to-white/85 dark:from-gray-900 dark:to-gray-900/90 z-0"
				></div>
			{:else if $settings?.backgroundImageUrl ?? $config?.license_metadata?.background_image_url ?? null}
				<div
					class="absolute top-0 left-0 w-full h-full bg-cover bg-center bg-no-repeat"
					style="background-image: url({$settings?.backgroundImageUrl ??
						$config?.license_metadata?.background_image_url})  "
				></div>

				<div
					class="absolute top-0 left-0 w-full h-full bg-linear-to-t from-white to-white/85 dark:from-gray-900 dark:to-gray-900/90 z-0"
				></div>
			{/if}

			<PaneGroup direction="horizontal" class="w-full h-full">
				<Pane defaultSize={50} minSize={30} class="h-full flex relative max-w-full flex-col">
					{#if drawingComponents !== null && !dshActive && conversationSurface === 'drawing'}
						<svelte:component this={drawingComponents.FilesOverlay} show={dragged} />
					{/if}
					<Navbar
						bind:this={navbarElement}
						chat={{
							id: $chatId,
							chat: {
								title: $chatTitle,
								models: selectedModels,
								params: params,
								agentPreset,
								history: history,
								timestamp: Date.now()
							}
						}}
						{history}
						bind:selectedModels
						showModelSelector={!dshActive && conversationSurface === 'drawing'}
						showDshUtilities={dshActive && centralConversation}
						onOpenDshPanel={openDshPanel}
						shareEnabled={!dshActive && conversationSurface === 'drawing' && !!history.currentId}
						{initNewChat}
						{archiveChatHandler}
						{moveChatHandler}
					/>

					<div
						id="chat-pane"
						class="flex flex-col flex-auto z-10 w-full @container overflow-hidden"
					>
						{#if dshActive && !folderLanding}
							<div class="relative flex min-h-0 w-full flex-auto flex-col">
								{#if centralConversation}
									<DshSurface
										bind:this={dshSurfaceElement}
										chatId={residentDshChatId}
										modelId={selectedModels[0] ?? ''}
										chatTitle={$chatTitle}
										projectId={wanghProjectIdFromFolder($selectedFolder)}
										folderId={wanghFolderIdFromFolder($selectedFolder)}
										locale={$i18n.language}
										preparedWorkspace={suppliedDshWorkspace}
										onPromptAccepted={handleDshPromptAccepted}
										onModelSelected={handleDshModelSelected}
										onReady={handleDshReady}
										onWorkspaceBound={handleDshWorkspaceBound}
									/>
								{:else}
									<div
										class="flex h-full items-center justify-center px-6 text-center text-sm text-gray-400"
										role="status"
									>
										<span class="dsh-bootstrap-status">
											<span class="dsh-bootstrap-dot" aria-hidden="true"></span>
											{$i18n.t('Loading conversation')}
										</span>
									</div>
								{/if}
							</div>
						{:else if folderLanding && $selectedFolder}
							<div class="h-full overflow-y-auto px-4 py-10 md:px-8">
								<div class="mx-auto w-full max-w-3xl">
									{#if folderComponents}
										<svelte:component
											this={folderComponents.FolderTitle}
											folder={$selectedFolder}
											onUpdate={() => refreshFolderChatLists($selectedFolder.id)}
											onDelete={() => {
												selectedFolder.set(null);
												folderLanding = false;
												void initNewChat();
											}}
										/>
										<svelte:component
											this={folderComponents.FolderPlaceholder}
											folder={$selectedFolder}
										/>
									{:else}
										<div class="flex h-48 items-center justify-center">
											<Spinner className="size-5" />
										</div>
									{/if}
								</div>
							</div>
						{:else if conversationSurface === 'drawing' && drawingComponents === null}
							{#if drawingComponentsError}
								<div
									class="flex h-full flex-col items-center justify-center gap-3 px-6 text-center text-sm text-gray-500"
									role="alert"
								>
									<p>{drawingComponentsError}</p>
									<button
										type="button"
										class="font-medium hover:underline"
										on:click={() => void loadDrawingComponents()}
									>
										{$i18n.t('Retry')}
									</button>
								</div>
							{:else}
								<div class="flex h-full items-center justify-center" role="status">
									<Spinner className="size-5" />
								</div>
							{/if}
						{:else if conversationSurface === 'drawing' && drawingComponents !== null && (($settings?.landingPageMode === 'chat' && !$selectedFolder) || createMessagesList(history, history.currentId).length > 0)}
							<div class="relative flex flex-col w-full flex-auto h-0">
								<svelte:component
									this={drawingComponents.ChatNavigator}
									messages={visibleMessages}
									container={messagesContainerElement}
									onNavigate={navigateToChatMessage}
								/>
								<div
									class="pb-2.5 overflow-auto scrollbar-hidden flex flex-col justify-between w-full flex-auto h-0 max-w-full z-10"
									id="messages-container"
									bind:this={messagesContainerElement}
									on:scroll={() => {
										autoScroll =
											messagesContainerElement.scrollHeight - messagesContainerElement.scrollTop <=
											messagesContainerElement.clientHeight + 5;
									}}
								>
									<div class=" h-full w-full flex flex-col">
										<svelte:component
											this={drawingComponents.Messages}
											bind:this={messagesComponent}
											chatId={$chatId}
											bind:history
											bind:autoScroll
											bind:prompt
											bind:visibleMessages
											{selectedModels}
											{sendMessage}
											{showMessage}
											{submitMessage}
											{regenerateResponse}
											onBranchMessage={branchMessage}
											{branchingMessageId}
											branchSupported={Boolean($chatId)}
											originalChatId={chat?.chat?.originalChatId ?? null}
											branchPointMessageId={chat?.chat?.branchPointMessageId ?? null}
											topPadding={true}
											bottomPadding={files.length > 0}
											{onSelect}
										/>
									</div>
								</div>
							</div>
							<div class=" pb-2 z-10">
								<svelte:component
									this={drawingComponents.MessageInput}
									bind:this={messageInput}
									{history}
									{taskIds}
									{selectedModels}
									bind:files
									bind:prompt
									bind:autoScroll
									bind:dragged
									{generating}
									{stopResponse}
									{createMessagePair}
									{messageQueue}
									onQueueSendNow={async (id) => {
										const item = messageQueue.find((m) => m.id === id);
										if (item) {
											// Remove from queue
											messageQueue = messageQueue.filter((m) => m.id !== id);
											// Stop current generation first
											await stopResponse();
											await tick();
											await submitPrompt(item.prompt, { files: item.files });
										}
									}}
									onQueueEdit={(id) => {
										const item = messageQueue.find((m) => m.id === id);
										if (item) {
											// Remove from queue
											messageQueue = messageQueue.filter((m) => m.id !== id);
											// Set files and restore prompt to input
											files = item.files;
											messageInput?.setText(item.prompt);
										}
									}}
									onQueueDelete={(id) => {
										messageQueue = messageQueue.filter((m) => m.id !== id);
									}}
									on:inputResize={handleMessageInputResize}
									onChange={(data) => {
										saveDraft(data, $chatId);
									}}
									on:submit={async (e) => {
										await handleComposerSubmit(e.detail, $chatId);
									}}
								/>
							</div>
						{:else if conversationSurface === 'drawing' && drawingComponents !== null}
							<div class="flex items-center h-full">
								<svelte:component
									this={drawingComponents.Placeholder}
									{history}
									{selectedModels}
									bind:messageInput
									bind:files
									bind:prompt
									bind:autoScroll
									bind:dragged
									{stopResponse}
									{createMessagePair}
									onChange={(data) => {
										saveDraft(data);
									}}
									on:submit={async (e) => {
										await handleComposerSubmit(e.detail);
									}}
								/>
							</div>
						{:else}
							<div
								class="flex h-full items-center justify-center px-6 text-center text-sm text-gray-400"
								role="status"
							>
								{#if ($models?.length ?? 0) === 0}
									<Spinner className="mr-2 size-5" />
									{$i18n.t('Loading models')}
								{:else}
									{$i18n.t('Select a model')}
								{/if}
							</div>
						{/if}
					</div>
				</Pane>

				{#if drawingComponents !== null && !dshActive && conversationSurface === 'drawing'}
					<svelte:component
						this={drawingComponents.ChatControls}
						bind:this={controlPaneComponent}
						bind:pane={controlPane}
						chatId={$chatId}
					/>
				{/if}
			</PaneGroup>
		</div>
	{:else if loading}
		<div class=" flex items-center justify-center h-full w-full">
			<div class="m-auto">
				<Spinner className="size-5" />
			</div>
		</div>
	{/if}
</div>

<style>
	::-webkit-scrollbar {
		height: 0.5rem;
		width: 0.5rem;
	}

	.dsh-bootstrap-status {
		display: inline-flex;
		align-items: center;
		gap: 0.5rem;
		border: 1px solid rgb(229 231 235 / 0.9);
		border-radius: 0.5rem;
		padding: 0.5rem 0.75rem;
		background: rgb(255 255 255 / 0.82);
		box-shadow: 0 5px 16px rgb(15 23 42 / 0.05);
	}

	.dsh-bootstrap-dot {
		display: inline-block;
		width: 0.45rem;
		height: 0.45rem;
		border-radius: 999px;
		background: rgb(34 197 94);
		animation: dsh-bootstrap-pulse 1.2s ease-in-out infinite;
	}

	@keyframes dsh-bootstrap-pulse {
		0%,
		100% {
			opacity: 0.35;
		}
		50% {
			opacity: 1;
		}
	}

	:global(.dark) .dsh-bootstrap-status {
		border-color: rgb(63 63 70 / 0.9);
		background: rgb(24 24 27 / 0.82);
	}
</style>
