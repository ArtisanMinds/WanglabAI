<script context="module" lang="ts">
	let activeChatOwner: symbol | null = null;
	let latestChatInstance = 0;
</script>

<script lang="ts">
	import { v4 as uuidv4 } from 'uuid';
	import { toast } from 'svelte-sonner';
	import { PaneGroup, Pane, PaneResizer } from 'paneforge';

	import { getContext, onDestroy, onMount, tick } from 'svelte';
	import { fade } from 'svelte/transition';
	const i18n: Writable<i18nType> = getContext('i18n');

	import { goto } from '$app/navigation';
	import { page } from '$app/stores';

	import { get, type Unsubscriber, type Writable } from 'svelte/store';
	import type { i18n as i18nType } from 'i18next';
	import { WEBUI_BASE_URL } from '$lib/constants';

	import {
		chatId,
		chats,
		config,
		type Model,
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
		showArtifacts,
		artifactContents,
		tools,
		toolServers,
		terminalServers,
		functions,
		selectedFolder,
		pinnedChats,
		showEmbeds,
		selectedTerminalId,
		showFileNavPath,
		showFileNavDir,
		refreshFolderChatLists
	} from '$lib/stores';

	import { WEBUI_API_BASE_URL } from '$lib/constants';

	import {
		convertMessagesToHistory,
		copyToClipboard,
		createMessagesList,
		getPromptVariables,
		processDetails,
		removeAllDetails,
		getCodeBlockContents,
		displayFileHandler
	} from '$lib/utils';

	import {
		archiveChatById,
		branchChatById,
		createNewChat,
		getChatById,
		getChatList,
		getPinnedChatList,
		getTagsById,
		updateChatById,
		updateChatFolderIdById
	} from '$lib/apis/chats';
	import { generateOpenAIChatCompletion } from '$lib/apis/openai';
	import { getAndUpdateUserLocation, getUserSettings } from '$lib/apis/users';
	import {
		chatCompleted,
		chatAction,
		generateMoACompletion,
		stopTask,
		stopTasksByChatId,
		getTaskIdsByChatId,
		handleError
	} from '$lib/apis';
	import { getTools } from '$lib/apis/tools';
	import { uploadFile } from '$lib/apis/files';
	import { createOpenAITextStream } from '$lib/apis/streaming';
	import { getFunctions } from '$lib/apis/functions';
	import { updateFolderById } from '$lib/apis/folders';

	import Banner from '../common/Banner.svelte';
	import MessageInput from '$lib/components/chat/MessageInput.svelte';
	import Messages from '$lib/components/chat/Messages.svelte';
	import ChatNavigator from '$lib/components/chat/ChatNavigator.svelte';
	import Navbar from '$lib/components/chat/Navbar.svelte';
	import ChatControls from './ChatControls.svelte';
	import EventConfirmDialog from '../common/ConfirmDialog.svelte';
	import Placeholder from './Placeholder.svelte';
	import FilesOverlay from './MessageInput/FilesOverlay.svelte';
	import NotificationToast from '../NotificationToast.svelte';
	import Spinner from '../common/Spinner.svelte';
	import Tooltip from '../common/Tooltip.svelte';
	import Sidebar from '../icons/Sidebar.svelte';
	import Image from '../common/Image.svelte';
	import { getBanners } from '$lib/apis/configs';

	export let chatIdProp = '';

	let loading = true;

	const eventTarget = new EventTarget();
	let controlPane: Pane | undefined;
	let controlPaneComponent: ChatControls | undefined;

	let messageInput: MessageInput | undefined;
	let messagesComponent: Messages | undefined;

	let autoScroll = true;
	let processing = '';
	let messagesContainerElement: HTMLDivElement;
	let visibleMessages: { id: string; [key: string]: any }[] = [];

	let navbarElement;

	let showEventConfirmation = false;
	let eventConfirmationTitle = '';
	let eventConfirmationMessage = '';
	let eventConfirmationInput = false;
	let eventConfirmationInputPlaceholder = '';
	let eventConfirmationInputValue = '';
	let eventConfirmationInputType = '';
	let eventCallback = null;

	let selectedModels = [''];
	let selectedModelIds = [];
	$: selectedModelIds = selectedModels;

	let selectedToolIds = [];
	let selectedFilterIds = [];

	let webSearchEnabled = false;
	let codeInterpreterEnabled = false;

	let showCommands = false;

	let generating = false;
	let dragged = false;
	let generationController: AbortController | null = null;
	const generationControllers = new Set<AbortController>();

	let chat = null;
	let tags = [];
	let history: { messages: Record<string, any>; currentId: string | null } = {
		messages: {},
		currentId: null
	};
	let params = {};

	let taskIds: string[] | null = null;

	// Chat Input
	let prompt = '';
	let chatFiles = [];
	let files = [];
	type ThinkingMode =
		| 'flash'
		| 'chat'
		| 'instant'
		| 'think'
		| 'search'
		| 'low'
		| 'medium'
		| 'high'
		| 'xhigh'
		| 'max';
	let reasoningEffort: ThinkingMode = 'instant';

	// Message queue for storing messages while generating
	let messageQueue: { id: string; prompt: string; files: any[] }[] = [];
	let branchingMessageId: string | null = null;
	let processingMessageQueueGeneration: number | null = null;
	let chatLoadGeneration = 0;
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
		chatIdProp.trim() === targetChatId &&
		$chatId === targetChatId;

	const isActiveChatGeneration = (targetChatId: string, generation: number) =>
		!chatDestroyed &&
		chatInstance === latestChatInstance &&
		activeChatOwner === chatOwner &&
		generation === chatLoadGeneration &&
		$chatId === targetChatId;

	const isCurrentChatOperation = (generation: number) =>
		!chatDestroyed && chatInstance === latestChatInstance && generation === chatLoadGeneration;

	const invalidatePendingChatOperations = () => {
		submissionStartTail = null;
		firstChatCreation = null;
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

	$: if (chatIdProp) {
		navigateHandler();
	}

	const navigateHandler = async () => {
		const targetChatId = chatIdProp.trim();
		const loadGeneration = ++chatLoadGeneration;
		invalidatePendingChatOperations();
		loading = true;

		// Save current queue to sessionStorage before navigating away
		if (messageQueue.length > 0 && $chatId) {
			sessionStorage.setItem(`chat-queue-${$chatId}`, JSON.stringify(messageQueue));
		}

		prompt = '';
		messageInput?.setText('');

		files = [];
		messageQueue = [];
		selectedToolIds = [];
		selectedFilterIds = [];
		webSearchEnabled = false;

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
			window.setTimeout(() => {
				if (isCurrentChatLoad(targetChatId, loadGeneration)) scrollToBottom();
			}, 0);

			await tick();
			if (!isCurrentChatLoad(targetChatId, loadGeneration)) return;

			// Restore queue from sessionStorage
			const storedQueueData = sessionStorage.getItem(`chat-queue-${targetChatId}`);
			if (storedQueueData) {
				try {
					const restoredQueue = JSON.parse(storedQueueData);

					if (restoredQueue.length > 0) {
						sessionStorage.removeItem(`chat-queue-${targetChatId}`);
						// Check if there are pending tasks (still generating)
						const hasPendingTask = taskIds !== null && taskIds.length > 0;
						if (!hasPendingTask) {
							// No pending tasks - process the queue
							files = restoredQueue.flatMap((m) => m.files);
							await tick();
							if (!isCurrentChatLoad(targetChatId, loadGeneration)) return;
							const combinedPrompt = restoredQueue.map((m) => m.prompt).join('\n\n');
							await submitPrompt(combinedPrompt);
						} else {
							// Has pending tasks - show as queued (chatCompletedHandler will process)
							messageQueue = restoredQueue;
						}
					}
				} catch (e) {}
			}

			if (storageChatInput) {
				try {
					const input = JSON.parse(storageChatInput);

					messageInput?.setText(input.prompt);
					files = input.files;
					selectedToolIds = input.selectedToolIds;
					selectedFilterIds = input.selectedFilterIds;
					webSearchEnabled = input.webSearchEnabled;
					codeInterpreterEnabled = input.codeInterpreterEnabled;
				} catch (e) {}
			} else {
				await setDefaults(() => isCurrentChatLoad(targetChatId, loadGeneration));
				if (!isCurrentChatLoad(targetChatId, loadGeneration)) return;
			}

			const chatInput = document.getElementById('chat-input');
			chatInput?.focus();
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

	let oldSelectedModelIds = [''];
	$: if (JSON.stringify(selectedModelIds) !== JSON.stringify(oldSelectedModelIds)) {
		onSelectedModelIdsChange();
	}

	const onSelectedModelIdsChange = () => {
		resetInput();
		oldSelectedModelIds = structuredClone(selectedModelIds);
	};

	const resetInput = () => {
		selectedToolIds = [];
		selectedFilterIds = [];
		webSearchEnabled = false;
		codeInterpreterEnabled = false;

		if (selectedModelIds.filter((id) => id).length > 0) {
			setDefaults();
		}
	};

	const setDefaults = async (isCurrent = () => true) => {
		if (!$tools) {
			tools.set(await getTools(localStorage.token));
		}
		if (!isCurrent()) return;

		if (!$functions) {
			functions.set(await getFunctions(localStorage.token));
		}
		if (!isCurrent()) return;

		if (selectedModels.length !== 1) {
			return;
		}

		const model = $models.find((m) => m.id === selectedModels[0]);
		if (model) {
			// Set Default Tools
			if (model?.info?.meta?.toolIds) {
				selectedToolIds = [
					...new Set(
						[...(model?.info?.meta?.toolIds ?? [])].filter((id) => $tools.find((t) => t.id === id))
					)
				];
			} else if ($settings?.tools) {
				selectedToolIds = $settings.tools;
			} else {
				selectedToolIds = selectedToolIds.filter((id) => !id.startsWith('direct_server:'));
			}

			// Set Default Filters (Toggleable only)
			if (model?.info?.meta?.defaultFilterIds) {
				selectedFilterIds = model.info.meta.defaultFilterIds.filter((id) =>
					model?.filters?.find((f) => f.id === id)
				);
			}

			// Set Default Features
			if (model?.info?.meta?.defaultFeatureIds) {
				if (
					model.info?.meta?.capabilities?.['web_search'] &&
					$config?.features?.enable_web_search &&
					($user?.role === 'admin' || $user?.permissions?.features?.web_search)
				) {
					webSearchEnabled = model.info.meta.defaultFeatureIds.includes('web_search');
				}

				if (
					model.info?.meta?.capabilities?.['code_interpreter'] &&
					$config?.features?.enable_code_interpreter &&
					($user?.role === 'admin' || $user?.permissions?.features?.code_interpreter)
				) {
					codeInterpreterEnabled = model.info.meta.defaultFeatureIds.includes('code_interpreter');
				}
			}
		}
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

	const terminalEventHandler = (type: string, data: any) => {
		if (type === 'terminal:display_file') {
			if (!data?.path) return;
			displayFileHandler(data.path, { showControls, showFileNavPath });
		} else if (type === 'terminal:write_file' || type === 'terminal:replace_file_content') {
			if (!data?.path) return;
			showFileNavDir.set(data.path);
		} else if (type === 'terminal:run_command') {
			showFileNavDir.set('/');
		}
	};

	const finalizeInterruptedResponseMessage = (messageId: string | null | undefined) => {
		if (!messageId || !history?.messages?.[messageId]) return;

		const interruptedMessage = history.messages[messageId];
		interruptedMessage.done = true;
		delete interruptedMessage.usage;
		delete interruptedMessage._estimatedTokens;
		delete interruptedMessage._responseStartedAtMs;
		delete interruptedMessage._firstTokenAtMs;
		history.messages[messageId] = interruptedMessage;
	};

	const markResponseFirstToken = (message: any, sample: unknown, nowMs = Date.now()) => {
		if (!message || message._firstTokenAtMs || !message._responseStartedAtMs) {
			return;
		}

		if (typeof sample !== 'string' || sample.length === 0) {
			return;
		}

		if (message.content === '' && sample === '\n') {
			return;
		}

		message._firstTokenAtMs = nowMs;
		message.usage = {
			...(message.usage ?? {}),
			first_token_ms: Math.max(0, nowMs - message._responseStartedAtMs)
		};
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

	const getOutputMessageText = (output: unknown) => {
		if (!Array.isArray(output)) {
			return '';
		}

		for (const item of output) {
			if (item?.type !== 'message' || !Array.isArray(item.content)) {
				continue;
			}

			for (const part of item.content) {
				if (
					(part?.type === 'output_text' || part?.type === 'text') &&
					typeof part.text === 'string' &&
					part.text.length > 0
				) {
					return part.text;
				}
			}
		}

		return '';
	};

	const finalizeResponseTiming = (message: any, nowMs = Date.now()) => {
		if (!message?._responseStartedAtMs) {
			return;
		}

		const usage = {
			...(message.usage ?? {}),
			total_time_ms: Math.max(0, nowMs - message._responseStartedAtMs)
		};

		if (message._firstTokenAtMs) {
			usage.first_token_ms = Math.max(0, message._firstTokenAtMs - message._responseStartedAtMs);
		}

		message.usage = usage;
		delete message._responseStartedAtMs;
		delete message._firstTokenAtMs;
	};

	const chatEventHandler = async (event, cb) => {
		if (event.chat_id === $chatId) {
			await tick();
			let message = history.messages[event.message_id];
			const type = event?.data?.type ?? null;
			const data = event?.data?.data ?? null;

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
				} else if (type === 'chat:title') {
					chatTitle.set(data);
					void refreshChatListForGeneration(event.chat_id, chatLoadGeneration);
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
				} else if (type === 'execute') {
					eventCallback = cb;

					try {
						// Use Function constructor to evaluate code in a safer way
						const asyncFunction = new Function(`return (async () => { ${data.code} })()`);
						const result = await asyncFunction(); // Await the result of the async function

						if (cb) {
							cb(result);
						}
					} catch (error) {
						console.error('Error executing code:', error);
					}
				} else if (type === 'input') {
					eventCallback = cb;

					eventConfirmationInput = true;
					showEventConfirmation = true;

					eventConfirmationTitle = data.title;
					eventConfirmationMessage = data.message;
					eventConfirmationInputPlaceholder = data.placeholder;
					eventConfirmationInputValue = data?.value ?? '';
					eventConfirmationInputType = data?.type ?? '';
				} else if (type.startsWith('terminal:')) {
					terminalEventHandler(type, data);
				}

				history.messages[event.message_id] = message;
			}
		}
	};

	const onMessageHandler = async (event: {
		origin: string;
		data: { type: string; text: string };
	}) => {
		if (event.origin !== window.origin) {
			return;
		}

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

	const savedModelIds = async () => {
		if (
			$selectedFolder &&
			selectedModels.filter((modelId) => modelId !== '').length > 0 &&
			JSON.stringify($selectedFolder?.data?.model_ids) !== JSON.stringify(selectedModels)
		) {
			await updateFolderById(localStorage.token, $selectedFolder.id, {
				data: {
					model_ids: selectedModels
				}
			});
		}
	};

	$: if (selectedModels !== null) {
		savedModelIds();
	}

	onMount(() => {
		loading = true;
		window.addEventListener('message', onMessageHandler);
		$socket?.on('events', chatEventHandler);

		// Reset direct terminal enabled states — selectedTerminalId starts null on every page load
		if ($settings?.terminalServers?.some((s) => s.enabled)) {
			settings.set({
				...$settings,
				terminalServers: ($settings.terminalServers ?? []).map((s) => ({ ...s, enabled: false }))
			});
		}

		const pageSubscribe = page.subscribe(async (p) => {
			if (p.url.pathname === '/') {
				await tick();
				initNewChat();

				// Re-fetch banners on navigation to homepage so newly configured banners appear
				try {
					banners.set(await getBanners(localStorage.token).catch(() => []));
				} catch (e) {
					console.error('Failed to refresh banners:', e);
				}
			}
		});

		const showControlsSubscribe = showControls.subscribe(async (value) => {
			await tick();
			if (controlPane && !$mobile) {
				try {
					if (value) {
						controlPaneComponent?.openPane();
					} else {
						controlPane.collapse();
					}
				} catch (e) {
					// ignore
				}
			}

			if (!value) {
				showArtifacts.set(false);
				showEmbeds.set(false);
			}
		});

		const selectedFolderSubscribe = selectedFolder.subscribe(async (folder) => {
			await tick();
			if (
				folder?.data?.model_ids &&
				JSON.stringify(selectedModels) !== JSON.stringify(folder.data.model_ids)
			) {
				selectedModels = folder.data.model_ids;
			}
		});

		const storageChatInput = sessionStorage.getItem(
			`chat-input${chatIdProp ? `-${chatIdProp}` : ''}`
		);

		const init = async () => {
			if (!chatIdProp) {
				loading = false;
				await tick();
			}

			if (storageChatInput) {
				prompt = '';
				messageInput?.setText('');

				files = [];
				selectedToolIds = [];
				selectedFilterIds = [];
				webSearchEnabled = false;
				codeInterpreterEnabled = false;

				try {
					const input = JSON.parse(storageChatInput);

					messageInput?.setText(input.prompt);
					files = input.files;
					selectedToolIds = input.selectedToolIds;
					selectedFilterIds = input.selectedFilterIds;
					webSearchEnabled = input.webSearchEnabled;
					codeInterpreterEnabled = input.codeInterpreterEnabled;
				} catch (e) {}
			}

			const chatInput = document.getElementById('chat-input');
			chatInput?.focus();
		};
		init();

		return () => {
			try {
				pageSubscribe();
				showControlsSubscribe();
				selectedFolderSubscribe();
				window.removeEventListener('message', onMessageHandler);
				$socket?.off('events', chatEventHandler);
			} catch (e) {
				console.error(e);
			}
		};
	});

	const onHistoryChange = (history) => {
		if (history) {
			cancelAnimationFrame(contentsRAF);
			contentsRAF = requestAnimationFrame(() => {
				getContents();
				contentsRAF = null;
			});
		} else {
			artifactContents.set([]);
		}
	};

	$: onHistoryChange(history);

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
				} = getCodeBlockContents(message.content);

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
		const operationGeneration = ++chatLoadGeneration;
		invalidatePendingChatOperations();
		if (!setOwnedChatId('')) return;
		chatTitle.set('');

		const availableModels = $models
			.filter((m) => !(m?.info?.meta?.hidden ?? false))
			.map((m) => m.id);

		const defaultModels = $config?.default_models ? $config?.default_models.split(',') : [];

		if ($page.url.searchParams.get('models') || $page.url.searchParams.get('model')) {
			const urlModels = (
				$page.url.searchParams.get('models') ||
				$page.url.searchParams.get('model') ||
				''
			)?.split(',');

			if (urlModels.length === 1) {
				if (!$models.find((m) => m.id === urlModels[0])) {
					// Model not found; open model selector and prefill
					const modelSelectorButton = document.getElementById('model-selector-0-button');
					if (modelSelectorButton) {
						modelSelectorButton.click();
						await tick();

						const modelSelectorInput = document.getElementById('model-search-input');
						if (modelSelectorInput) {
							modelSelectorInput.focus();
							modelSelectorInput.value = urlModels[0];
							modelSelectorInput.dispatchEvent(new Event('input'));
						}
					}
				} else {
					// Model found; set it as selected
					selectedModels = urlModels;
				}
			} else {
				// Multiple models; set as selected
				selectedModels = urlModels;
			}

			// Unavailable models filtering
			selectedModels = selectedModels.filter((modelId) =>
				$models.map((m) => m.id).includes(modelId)
			);
		} else {
			if ($selectedFolder?.data?.model_ids) {
				// Set from folder model IDs
				selectedModels = $selectedFolder?.data?.model_ids;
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

			// Unavailable & hidden models filtering
			selectedModels = selectedModels.filter((modelId) => availableModels.includes(modelId));
		}

		// Ensure at least one model is selected
		if (selectedModels.length === 0 || (selectedModels.length === 1 && selectedModels[0] === '')) {
			if (availableModels.length > 0) {
				if (defaultModels && defaultModels.length > 0) {
					selectedModels = defaultModels.filter((modelId) => availableModels.includes(modelId));
				}

				if (
					selectedModels.length === 0 ||
					(selectedModels.length === 1 && selectedModels[0] === '')
				) {
					// Only fall back to first available model if default models didn't resolve
					selectedModels = [availableModels?.at(0) ?? ''];
				}
			} else {
				selectedModels = [''];
			}
		}

		if ($mobile) {
			await showControls.set(false);
		}
		await showArtifacts.set(false);
		if (!isCurrentChatOperation(operationGeneration)) return;

		if ($page.url.pathname.includes('/c/')) {
			window.history.replaceState(history.state, '', `/`);
		}

		autoScroll = true;

		resetInput();

		history = {
			messages: {},
			currentId: null
		};

		chatFiles = [];
		params = {};
		reasoningEffort = 'instant';
		taskIds = null;
		messageQueue = [];

		if ($page.url.searchParams.get('web-search') === 'true') {
			webSearchEnabled = true;
		}

		if ($page.url.searchParams.get('code-interpreter') === 'true') {
			codeInterpreterEnabled = true;
		}

		if ($page.url.searchParams.get('tools')) {
			selectedToolIds = $page.url.searchParams
				.get('tools')
				?.split(',')
				.map((id) => id.trim())
				.filter((id) => id);
		} else if ($page.url.searchParams.get('tool-ids')) {
			selectedToolIds = $page.url.searchParams
				.get('tool-ids')
				?.split(',')
				.map((id) => id.trim())
				.filter((id) => id);
		}

		if ($page.url.searchParams.get('q')) {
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

		selectedModels = selectedModels.map((modelId) =>
			$models.map((m) => m.id).includes(modelId) ? modelId : ''
		);

		const chatInput = document.getElementById('chat-input');
		setTimeout(() => {
			if (isCurrentChatOperation(operationGeneration)) chatInput?.focus();
		}, 0);
	};

	const loadChat = async (targetChatId: string, generation: number) => {
		if (!setOwnedChatId(targetChatId)) return false;

		const loadedChat = await getChatById(localStorage.token, targetChatId).catch(() => null);
		if (!loadedChat || !isCurrentChatLoad(targetChatId, generation)) return false;

		const chatContent = loadedChat.chat;
		if (!chatContent) return false;

		const [loadedTags, taskRes] = await Promise.all([
			getTagsById(localStorage.token, targetChatId).catch(() => []),
			getTaskIdsByChatId(localStorage.token, targetChatId).catch(() => null)
		]);
		if (!isCurrentChatLoad(targetChatId, generation)) return false;

		chat = loadedChat;
		tags = loadedTags;
		selectedModels =
			(chatContent?.models ?? undefined) !== undefined
				? chatContent.models
				: [chatContent.models ?? ''];

		if (!($user?.role === 'admin' || ($user?.permissions?.chat?.multiple_models ?? true))) {
			selectedModels = selectedModels.length > 0 ? [selectedModels[0]] : [''];
		}

		oldSelectedModelIds = structuredClone(selectedModels);
		history =
			(chatContent?.history ?? undefined) !== undefined
				? chatContent.history
				: convertMessagesToHistory(chatContent.messages);
		chatTitle.set(chatContent.title);
		params = chatContent?.params ?? {};
		chatFiles = chatContent?.files ?? [];
		autoScroll = true;

		if (history.currentId) {
			for (const message of Object.values(history.messages)) {
				if (message && message.role === 'assistant') {
					message.done = true;
				}
			}
		}

		taskIds = taskRes?.task_ids ?? null;
		await tick();

		return isCurrentChatLoad(targetChatId, generation);
	};

	const scrollToBottom = async (behavior = 'auto') => {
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
	const chatCompletedHandler = async (_chatId, modelId, responseMessageId, messages) => {
		const operationGeneration = chatLoadGeneration;
		try {
			const res = await chatCompleted(localStorage.token, {
				model: modelId,
				messages: messages.map((m) => ({
					id: m.id,
					role: m.role,
					content: m.content || getOutputText(m.output),
					info: m.info ? m.info : undefined,
					timestamp: m.timestamp,
					...(m.usage ? { usage: m.usage } : {}),
					...(m.sources ? { sources: m.sources } : {})
				})),
				filter_ids: selectedFilterIds.length > 0 ? selectedFilterIds : undefined,
				model_item: $models.find((m) => m.id === modelId),
				chat_id: _chatId,
				session_id: $socket?.id,
				id: responseMessageId
			}).catch((error) => {
				toast.error(`${error}`);
				messages.at(-1).error = { content: error };
				return null;
			});

			if (!isActiveChatGeneration(_chatId, operationGeneration)) return;

			if (res !== null && res.messages) {
				for (const message of res.messages) {
					if (message?.id) {
						history.messages[message.id] = {
							...history.messages[message.id],
							...(history.messages[message.id].content !== message.content
								? { originalContent: history.messages[message.id].content }
								: {}),
							...message
						};
					}
				}
			}

			await tick();
			if (!isActiveChatGeneration(_chatId, operationGeneration)) return;

			if (_chatId) {
				const savedChat = await updateChatById(localStorage.token, _chatId, {
					models: selectedModels,
					messages: messages,
					history: history,
					params: params,
					files: chatFiles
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

	const chatActionHandler = async (_chatId, actionId, modelId, responseMessageId, event = null) => {
		const operationGeneration = chatLoadGeneration;
		const messages = createMessagesList(history, responseMessageId);

		const res = await chatAction(localStorage.token, actionId, {
			model: modelId,
			messages: messages.map((m) => ({
				id: m.id,
				role: m.role,
				content: m.content,
				info: m.info ? m.info : undefined,
				timestamp: m.timestamp,
				...(m.sources ? { sources: m.sources } : {})
			})),
			...(event ? { event: event } : {}),
			model_item: $models.find((m) => m.id === modelId),
			chat_id: _chatId,
			session_id: $socket?.id,
			id: responseMessageId
		}).catch((error) => {
			toast.error(`${error}`);
			messages.at(-1).error = { content: error };
			return null;
		});

		if (!isActiveChatGeneration(_chatId, operationGeneration)) return;

		if (res !== null && res.messages) {
			// Update chat history with the new messages
			for (const message of res.messages) {
				history.messages[message.id] = {
					...history.messages[message.id],
					...(history.messages[message.id].content !== message.content
						? { originalContent: history.messages[message.id].content }
						: {}),
					...message
				};
			}
		}

		if (_chatId) {
			const savedChat = await updateChatById(localStorage.token, _chatId, {
				models: selectedModels,
				messages: messages,
				history: history,
				params: params,
				files: chatFiles
			});
			if (!isActiveChatGeneration(_chatId, operationGeneration)) return;
			chat = savedChat;
			void refreshChatListForGeneration(_chatId, operationGeneration);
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

	const addMessages = async ({ modelId, parentId, messages }) => {
		const model = $models.filter((m) => m.id === modelId).at(0);

		let parentMessage = history.messages[parentId];
		let currentParentId = parentMessage ? parentMessage.id : null;
		for (const message of messages) {
			let messageId = uuidv4();

			if (message.role === 'user') {
				const userMessage = {
					id: messageId,
					parentId: currentParentId,
					childrenIds: [],
					timestamp: Math.floor(Date.now() / 1000),
					...message
				};

				if (parentMessage) {
					parentMessage.childrenIds.push(messageId);
					history.messages[parentMessage.id] = parentMessage;
				}

				history.messages[messageId] = userMessage;
				parentMessage = userMessage;
				currentParentId = messageId;
			} else {
				const responseMessage = {
					id: messageId,
					parentId: currentParentId,
					childrenIds: [],
					done: true,
					model: model.id,
					modelName: model.name ?? model.id,
					modelIdx: 0,
					timestamp: Math.floor(Date.now() / 1000),
					...message
				};

				if (parentMessage) {
					parentMessage.childrenIds.push(messageId);
					history.messages[parentMessage.id] = parentMessage;
				}

				history.messages[messageId] = responseMessage;
				parentMessage = responseMessage;
				currentParentId = messageId;
			}
		}

		history.currentId = currentParentId;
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
	};

	const chatCompletionEventHandler = async (data, message, chatId) => {
		const { id, done, choices, content, output, sources, selected_model_id, error, usage } = data;
		const hasStructuredOutput = Array.isArray(output);
		let outputMessageText = '';

		// Store raw OR-aligned output items from backend
		if (output) {
			message.output = output;
			message.content = getOutputText(output) || message.content;
			outputMessageText = hasStructuredOutput ? getOutputMessageText(output) : '';
			markResponseFirstToken(message, outputMessageText);
		}

		if (error) {
			await handleOpenAIError(error, message);
		}

		if (sources && !message?.sources) {
			message.sources = sources;
		}

		if (choices) {
			if (choices[0]?.message?.content) {
				markResponseFirstToken(message, choices[0]?.message?.content);
				// Non-stream response
				message.content += choices[0]?.message?.content;
			} else {
				// Stream response
				let value = choices[0]?.delta?.content ?? '';
				markResponseFirstToken(message, value);
				if (!(message.content == '' && value == '\n')) {
					message.content += value;

					if (navigator.vibrate && ($settings?.hapticFeedback ?? false)) {
						navigator.vibrate(5);
					}
				}
			}
		}

		if (content) {
			if (!hasStructuredOutput || outputMessageText) {
				markResponseFirstToken(message, content);
			}
			message.content = content;

			if (navigator.vibrate && ($settings?.hapticFeedback ?? false)) {
				navigator.vibrate(5);
			}
		}

		if (selected_model_id) {
			message.selectedModelId = selected_model_id;
		}

		if (usage) {
			const localFirstTokenMs =
				message._firstTokenAtMs && message._responseStartedAtMs
					? Math.max(0, message._firstTokenAtMs - message._responseStartedAtMs)
					: null;
			message.usage = {
				...(message.usage ?? {}),
				...usage,
				...(localFirstTokenMs !== null ? { first_token_ms: localFirstTokenMs } : {})
			};
		}

		history.messages[message.id] = message;

		if (done) {
			finalizeResponseTiming(message);
			message.done = true;

			if ($settings.responseAutoCopy) {
				copyToClipboard(message.content);
			}

			eventTarget.dispatchEvent(
				new CustomEvent('chat:finish', {
					detail: {
						id: message.id,
						content: message.content
					}
				})
			);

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

	const validatePromptSubmission = (userPrompt, submittedFiles: any[]) => {
		const promptText = typeof userPrompt === 'string' ? userPrompt.trim() : '';

		if (promptText === '' && submittedFiles.length === 0) {
			toast.error($i18n.t('Please enter a prompt'));
			return false;
		}
		if (promptText === '' && submittedFiles.length > 0) {
			toast.error($i18n.t('Please enter a prompt to accompany your files'));
			return false;
		}
		if (
			selectedModels.includes('') ||
			selectedModels.some((modelId) => !$models.some((model) => model.id === modelId))
		) {
			toast.error($i18n.t('Model not selected'));
			return false;
		}
		if (submittedFiles.some((file) => file.status === 'uploading')) {
			toast.error(
				$i18n.t(`Oops! There are files still uploading. Please wait for the upload to complete.`)
			);
			return false;
		}
		if (
			($config?.file?.max_count ?? null) !== null &&
			submittedFiles.length + chatFiles.length > $config.file.max_count
		) {
			toast.error(
				$i18n.t(`You can only chat with a maximum of {{maxCount}} file(s) at a time.`, {
					maxCount: $config.file.max_count
				})
			);
			return false;
		}

		return true;
	};

	const removeQueuedMessages = (queuedMessages) => {
		const queuedMessageIds = new Set(queuedMessages.map((message) => message.id));
		messageQueue = messageQueue.filter((message) => !queuedMessageIds.has(message.id));
	};

	const takeQueuedMessages = () => {
		const queuedMessages = messageQueue;
		removeQueuedMessages(queuedMessages);
		return queuedMessages;
	};

	const restoreQueuedMessages = (queuedMessages) => {
		messageQueue = [...queuedMessages, ...messageQueue];
	};

	const queuePromptSubmission = (userPrompt, submittedFiles: any[]) => {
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

	const submitPrompt = async (userPrompt, options: { _raw?: boolean; files?: any[] } = {}) => {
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
		userPrompt,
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

		chatFiles.push(
			..._files.filter(
				(item) =>
					['doc', 'text', 'note', 'chat', 'folder', 'collection'].includes(item.type) ||
					(item.type === 'file' && !(item?.content_type ?? '').startsWith('image/'))
			)
		);
		chatFiles = chatFiles.filter(
			// Remove duplicates
			(item, index, array) =>
				array.findIndex((i) => JSON.stringify(i) === JSON.stringify(item)) === index
		);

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
					timestamp: Math.floor(Date.now() / 1000), // Unix epoch
					_responseStartedAtMs: Date.now()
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

	const getFeatures = () => {
		let features = {};

		if ($config?.features)
			features = {
				code_interpreter:
					$config?.features?.enable_code_interpreter &&
					($user?.role === 'admin' || $user?.permissions?.features?.code_interpreter)
						? codeInterpreterEnabled
						: false,
				web_search:
					$config?.features?.enable_web_search &&
					($user?.role === 'admin' || $user?.permissions?.features?.web_search)
						? webSearchEnabled
						: false
			};

		const currentModels = selectedModels;
		if (
			currentModels.filter((model) => {
				const modelItem = $models.find((m) => m.id === model) as any;
				const apiType =
					modelItem?.api_type ??
					modelItem?.openai?.api_type ??
					modelItem?.info?.meta?.api_type ??
					'';
				return (
					['responses', 'anthropic', 'gemini'].includes(apiType) &&
					(modelItem?.info?.meta?.capabilities?.web_search ?? true)
				);
			}).length === currentModels.length
		) {
			if ($config?.features?.enable_web_search && ($settings?.webSearch ?? false) === 'always') {
				features = { ...features, web_search: true };
			}
		}

		return features;
	};

	const getStopTokens = () => {
		const stop = params?.stop ?? $settings?.params?.stop;
		if (!stop) return undefined;

		const tokens = Array.isArray(stop) ? stop : stop.split(',').map((s) => s.trim());

		return tokens
			.filter(Boolean)
			.map((token) => decodeURIComponent(JSON.parse(`"${token.replace(/"/g, '\\"')}"`)));
	};

	const sendMessageSocket = async (model, _messages, _history, responseMessageId, _chatId) => {
		const responseMessage = _history.messages[responseMessageId];
		const userMessage = _history.messages[responseMessage.parentId];
		const modelSupportsVision = model.info?.meta?.capabilities?.vision ?? true;

		const chatMessageFiles = _messages
			.filter((message) => message.files)
			.flatMap((message) => message.files);

		// Filter chatFiles to only include files that are in the chatMessageFiles
		chatFiles = chatFiles.filter((item) => {
			const fileExists = chatMessageFiles.some((messageFile) => messageFile.id === item.id);
			return fileExists;
		});

		let files = structuredClone(chatFiles);
		files.push(
			...(userMessage?.files ?? []).filter(
				(item) =>
					['doc', 'text', 'note', 'chat', 'collection'].includes(item.type) ||
					(item.type === 'file' && !(item?.content_type ?? '').startsWith('image/'))
			)
		);
		if (!modelSupportsVision) {
			files.push(
				..._messages.flatMap((message) =>
					(message?.files ?? []).filter(
						(file) => file.type === 'image' || (file?.content_type ?? '').startsWith('image/')
					)
				)
			);
		}
		// Remove duplicates
		files = files.filter(
			(item, index, array) =>
				array.findIndex((i) => JSON.stringify(i) === JSON.stringify(item)) === index
		);

		scrollToBottom();
		eventTarget.dispatchEvent(
			new CustomEvent('chat:start', {
				detail: {
					id: responseMessageId
				}
			})
		);
		await tick();

		let userLocation;
		if ($settings?.userLocation) {
			userLocation = await getAndUpdateUserLocation(localStorage.token).catch((err) => {
				console.error(err);
				return undefined;
			});
		}

		const stream =
			model?.info?.params?.stream_response ??
			$settings?.params?.stream_response ??
			params?.stream_response ??
			true;

		let messages = [
			params?.system || $settings.system
				? {
						role: 'system',
						content: `${params?.system ?? $settings?.system ?? ''}`
					}
				: undefined,
			..._messages.map((message) => ({
				...message,
				content: processDetails(message.content),
				...(message.output ? { output: message.output } : {})
			}))
		].filter((message) => message);

		messages = messages
			.map((message, idx, arr) => {
				const imageFiles = modelSupportsVision
					? (message?.files ?? []).filter(
							(file) => file.type === 'image' || (file?.content_type ?? '').startsWith('image/')
						)
					: [];

				return {
					role: message.role,
					...(message.role === 'user' && imageFiles.length > 0
						? {
								content: [
									{
										type: 'text',
										text: message?.merged?.content ?? message.content
									},
									...imageFiles.map((file) => ({
										type: 'image_url',
										image_url: {
											url: file.url
										}
									}))
								]
							}
						: {
								content: message?.merged?.content ?? message.content
							})
				};
			})
			.filter((message) => message?.role === 'user' || message?.content?.trim());

		const toolIds = [];
		const toolServerIds = [];

		for (const toolId of selectedToolIds) {
			if (toolId.startsWith('direct_server:')) {
				let serverId = toolId.replace('direct_server:', '');
				// Check if serverId is a number
				if (!isNaN(parseInt(serverId))) {
					toolServerIds.push(parseInt(serverId));
				} else {
					toolServerIds.push(serverId);
				}
			} else {
				toolIds.push(toolId);
			}
		}

		// Parse skill mentions (<$skillId|label>) from user messages
		const skillMentionRegex = /<\$([^|>]+)\|?[^>]*>/g;
		const skillIds = [];
		for (const message of messages) {
			const content =
				typeof message.content === 'string' ? message.content : (message.content?.[0]?.text ?? '');
			for (const match of content.matchAll(skillMentionRegex)) {
				if (!skillIds.includes(match[1])) {
					skillIds.push(match[1]);
				}
			}
		}

		// Strip skill mentions from message content
		if (skillIds.length > 0) {
			messages = messages.map((message) => {
				if (typeof message.content === 'string') {
					return {
						...message,
						content: message.content.replace(/<\$[^>]+>/g, '').trim()
					};
				} else if (Array.isArray(message.content)) {
					return {
						...message,
						content: message.content.map((part) =>
							part.type === 'text'
								? { ...part, text: part.text.replace(/<\$[^>]+>/g, '').trim() }
								: part
						)
					};
				}
				return message;
			});
		}

		// Use the user-selected terminal from the dropdown
		const activeTerminalId = $selectedTerminalId ?? null;

		const thinkingModes =
			(model as any)?.thinking_modes ?? (model as any)?.info?.meta?.thinking_modes ?? null;
		const includeReasoningEffort = Array.isArray(thinkingModes) && thinkingModes.length > 0;

		const controller = new AbortController();
		generationControllers.add(controller);
		generating = true;

		const res = await generateOpenAIChatCompletion(
			localStorage.token,
			{
				stream: stream,
				model: model.id,
				messages: messages,
				params: {
					...($settings?.params ?? {}),
					...(params ?? {}),
					reasoning_effort: includeReasoningEffort ? reasoningEffort : undefined,
					stop: getStopTokens()
				},

				files: (files?.length ?? 0) > 0 ? files : undefined,

				filter_ids: selectedFilterIds.length > 0 ? selectedFilterIds : undefined,
				tool_ids: toolIds.length > 0 ? toolIds : undefined,
				skill_ids: skillIds.length > 0 ? skillIds : undefined,
				terminal_id: activeTerminalId ?? undefined,
				tool_servers: [
					...($toolServers ?? []).filter(
						(server, idx) => toolServerIds.includes(idx) || toolServerIds.includes(server?.id)
					),
					// Direct terminal servers — always included when enabled (not routed through selectedToolIds)
					...($terminalServers ?? []).filter((t) => !t.id)
				],
				features: getFeatures(),
				variables: {
					...getPromptVariables(
						$user?.name,
						$settings?.userLocation ? userLocation : undefined,
						$user?.email
					)
				},
				model_item: $models.find((m) => m.id === model.id),

				session_id: $socket?.id,
				chat_id: _chatId,

				id: responseMessageId,
				parent_id: userMessage?.id ?? null,
				parent_message: userMessage,

				background_tasks: {
					...((messages.length == 1 ||
						(messages.length == 2 &&
							messages.at(0)?.role === 'system' &&
							messages.at(1)?.role === 'user')) &&
					selectedModels[0] === model.id
						? {
								title_generation: $settings?.title?.auto ?? true
							}
						: {})
				},

				...(stream && (model.info?.meta?.capabilities?.usage ?? false)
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

			let errorMessage = error;
			if (error?.error?.message) {
				errorMessage = error.error.message;
			} else if (error?.message) {
				errorMessage = error.message;
			}

			if (typeof errorMessage === 'object') {
				errorMessage = $i18n.t(`Uh-oh! There was an issue with the response.`);
			}

			toast.error(`${errorMessage}`);
			responseMessage.error = {
				content: error
			};

			responseMessage.done = true;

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
					responseBatch.messageIds.has(responseMessageId)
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

	const handleOpenAIError = async (error, responseMessage) => {
		let errorMessage = '';
		let innerError;

		if (error) {
			innerError = error;
		}

		console.error(innerError);
		if ('detail' in innerError) {
			// FastAPI error
			toast.error(innerError.detail);
			errorMessage = innerError.detail;
		} else if ('error' in innerError) {
			// OpenAI error
			if ('message' in innerError.error) {
				toast.error(innerError.error.message);
				errorMessage = innerError.error.message;
			} else {
				toast.error(innerError.error);
				errorMessage = innerError.error;
			}
		} else if ('message' in innerError) {
			// OpenAI error
			toast.error(innerError.message);
			errorMessage = innerError.message;
		}

		responseMessage.error = {
			content: $i18n.t(`Uh-oh! There was an issue with the response.`) + '\n' + errorMessage
		};
		responseMessage.done = true;

		if (responseMessage.statusHistory) {
			responseMessage.statusHistory = responseMessage.statusHistory.filter(
				(status) => status.action !== 'knowledge_search'
			);
		}

		history.messages[responseMessage.id] = responseMessage;
	};

	const stopResponse = async () => {
		generationController?.abort();
		generationController = null;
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

	const mergeResponses = async (messageId, responses, _chatId) => {
		const message = history.messages[messageId];
		const mergedResponse = {
			status: true,
			content: ''
		};
		message.merged = mergedResponse;
		history.messages[messageId] = message;

		try {
			generating = true;
			const [res, controller] = await generateMoACompletion(
				localStorage.token,
				message.model ?? '',
				message.parentId ? history.messages[message.parentId].content : '',
				responses
			);

			if (res && res.ok && res.body && generating) {
				generationController = controller as AbortController;
				const textStream = await createOpenAITextStream(
					res.body,
					Boolean($settings?.splitLargeChunks ?? false)
				);
				for await (const update of textStream) {
					const { value, done, sources, error, usage } = update;
					if (error || done) {
						generating = false;
						generationController = null;
						break;
					}

					if (mergedResponse.content == '' && value == '\n') {
						continue;
					} else {
						mergedResponse.content += value;
						history.messages[messageId] = message;
					}

					if (autoScroll) {
						scheduleScrollToBottom();
					}
				}

				await saveChatHandler(_chatId, history);
			} else {
				console.error(res);
			}
		} catch (e) {
			console.error(e);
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
		let creationPromise: Promise<string | undefined>;
		creationPromise = (async () => {
			try {
				const createdChat = await createNewChat(
					localStorage.token,
					{
						id: '',
						title: $i18n.t('New Chat'),
						models: selectedModels,
						system: $settings.system ?? undefined,
						params: params,
						history: history,
						messages: createMessagesList(history, history.currentId),
						tags: [],
						timestamp: Date.now()
					},
					selectedFolderId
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
				const cleanChatFiles = chatFiles.map(({ _estimatedTokens, ...rest }) => rest);

				const savedChat = await updateChatById(localStorage.token, _chatId, {
					models: selectedModels,
					history: cleanHistory,
					messages: createMessagesList(cleanHistory, cleanHistory.currentId),
					params: params,
					files: cleanChatFiles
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
			initNewChat();
			await goto('/');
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
					<FilesOverlay show={dragged} />
					<Navbar
						bind:this={navbarElement}
						chat={{
							id: $chatId,
							chat: {
								title: $chatTitle,
								models: selectedModels,
								system: $settings.system ?? undefined,
								params: params,
								history: history,
								timestamp: Date.now()
							}
						}}
						{history}
						title={$chatTitle}
						bind:selectedModels
						shareEnabled={!!history.currentId}
						{initNewChat}
						{archiveChatHandler}
						{moveChatHandler}
					/>

					<div id="chat-pane" class="flex flex-col flex-auto z-10 w-full @container overflow-auto">
						{#if ($settings?.landingPageMode === 'chat' && !$selectedFolder) || createMessagesList(history, history.currentId).length > 0}
							<div class="relative flex flex-col w-full flex-auto h-0">
								<ChatNavigator
									messages={visibleMessages}
									container={messagesContainerElement}
									onNavigate={navigateToChatMessage}
								/>
								<div
									class=" pb-2.5 flex flex-col justify-between w-full flex-auto overflow-auto h-0 max-w-full z-10 scrollbar-hidden"
									id="messages-container"
									bind:this={messagesContainerElement}
									on:scroll={(e) => {
										autoScroll =
											messagesContainerElement.scrollHeight - messagesContainerElement.scrollTop <=
											messagesContainerElement.clientHeight + 5;
									}}
								>
									<div class=" h-full w-full flex flex-col">
										<Messages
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
											{mergeResponses}
											{chatActionHandler}
											{addMessages}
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
								<MessageInput
									bind:this={messageInput}
									{history}
									{taskIds}
									{selectedModels}
									{chatFiles}
									bind:files
									bind:prompt
									bind:autoScroll
									bind:reasoningEffort
									bind:selectedToolIds
									bind:selectedFilterIds
									bind:codeInterpreterEnabled
									bind:webSearchEnabled
									bind:showCommands
									bind:dragged
									toolServers={$toolServers}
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
						{:else}
							<div class="flex items-center h-full">
								<Placeholder
									{history}
									{selectedModels}
									bind:messageInput
									bind:files
									bind:prompt
									bind:autoScroll
									bind:reasoningEffort
									bind:selectedToolIds
									bind:selectedFilterIds
									bind:codeInterpreterEnabled
									bind:webSearchEnabled
									bind:showCommands
									bind:dragged
									toolServers={$toolServers}
									{stopResponse}
									{createMessagePair}
									{onSelect}
									onChange={(data) => {
										saveDraft(data);
									}}
									on:submit={async (e) => {
										await handleComposerSubmit(e.detail);
									}}
								/>
							</div>
						{/if}
					</div>
				</Pane>

				<ChatControls
					bind:this={controlPaneComponent}
					bind:history
					bind:chatFiles
					bind:params
					bind:files
					bind:pane={controlPane}
					chatId={$chatId}
					modelId={selectedModelIds?.at(0) ?? null}
					models={selectedModelIds.reduce((a, e, i, arr) => {
						const model = $models.find((m) => m.id === e);
						if (model) {
							return [...a, model];
						}
						return a;
					}, [])}
					{submitPrompt}
					{stopResponse}
					{eventTarget}
					{codeInterpreterEnabled}
				/>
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
</style>
