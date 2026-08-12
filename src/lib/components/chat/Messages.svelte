<script lang="ts">
	import { v4 as uuidv4 } from 'uuid';
	import { chats, config, settings, user as _user, mobile, currentChatPage } from '$lib/stores';
	import { tick, getContext, onMount, onDestroy, createEventDispatcher } from 'svelte';
	const dispatch = createEventDispatcher();

	import { toast } from 'svelte-sonner';
	import { getChatList, updateChatById } from '$lib/apis/chats';
	import { copyToClipboard, extractCurlyBraceWords } from '$lib/utils';

	import Message from './Messages/Message.svelte';
	import Loader from '../common/Loader.svelte';
	import Spinner from '../common/Spinner.svelte';
	import Branch from '$lib/components/icons/Branch.svelte';

	import ChatPlaceholder from './ChatPlaceholder.svelte';

	const i18n = getContext('i18n');

	type ChatMessage = {
		id: string;
		parentId?: string | null;
		childrenIds?: string[];
		[key: string]: any;
	};
	type ChatHistory = {
		currentId?: string | null;
		messages?: Record<string, ChatMessage>;
		[key: string]: any;
	};

	export let className = 'h-full flex pt-8';

	export let chatId = '';
	export let user = $_user;

	export let prompt = '';
	export let history: ChatHistory = {};
	export let selectedModels: string[] = [];

	$: void prompt;

	export let messages: ChatMessage[] = [];
	export let processing = '';
	$: void processing;

	export let sendMessage: Function = () => {};
	export let regenerateResponse: Function = () => {};
	export let mergeResponses: Function = () => {};

	export let chatActionHandler: Function = () => {};
	export let showMessage: Function = () => {};
	export let submitMessage: Function = () => {};
	export let addMessages: Function = () => {};
	export let onBranchMessage: Function = () => {};
	export let branchingMessageId: string | null = null;
	export let branchSupported = false;
	export let originalChatId: string | null = null;
	export let branchPointMessageId: string | null = null;

	export let readOnly = false;
	export let editCodeBlock = true;

	export let topPadding = false;
	export let bottomPadding = false;
	export let autoScroll;

	export let onSelect = (e) => {};

	export let messagesCount: number | null = 20;
	export let visibleMessages: ChatMessage[] = [];
	let messagesLoading = false;

	const loadMoreMessages = async () => {
		// scroll slightly down to disable continuous loading
		const element = document.getElementById('messages-container');
		element.scrollTop = element.scrollTop + 100;

		messagesLoading = true;
		messagesCount += 20;
		buildMessages(false);

		await tick();

		messagesLoading = false;
	};

	let pendingRebuild = null;
	let lastCurrentId = null;

	const buildMessagePath = (limit: number | null): ChatMessage[] => {
		let _messages: ChatMessage[] = [];

		const chatHistory = history as ChatHistory;
		let message =
			chatHistory.currentId && chatHistory.messages
				? chatHistory.messages[chatHistory.currentId]
				: null;
		const visitedMessageIds = new Set();

		while (message && (limit !== null ? _messages.length <= limit : true)) {
			if (visitedMessageIds.has(message.id)) {
				console.warn('Circular dependency detected in message history', message.id);
				break;
			}
			visitedMessageIds.add(message.id);

			_messages.push(message);
			message =
				message.parentId && chatHistory.messages ? chatHistory.messages[message.parentId] : null;
		}

		return _messages.reverse();
	};

	const buildMessages = (updateVisibleMessages = true) => {
		messages = buildMessagePath(messagesCount);
		if (updateVisibleMessages) {
			visibleMessages = buildMessagePath(null);
		}
	};

	export async function ensureMessageVisible(messageId: string) {
		const chatHistory = history as ChatHistory;
		if (!messageId || !chatHistory.messages?.[messageId]) {
			return;
		}

		if (messages.some((message) => message.id === messageId)) {
			return;
		}

		const path = [];
		let message =
			chatHistory.currentId && chatHistory.messages
				? chatHistory.messages[chatHistory.currentId]
				: null;
		const visitedMessageIds = new Set();

		while (message) {
			if (visitedMessageIds.has(message.id)) {
				break;
			}
			visitedMessageIds.add(message.id);
			path.push(message);
			if (message.id === messageId) {
				break;
			}
			message =
				message.parentId && chatHistory.messages ? chatHistory.messages[message.parentId] : null;
		}

		const distanceFromCurrent = path.findIndex((message) => message.id === messageId);
		if (distanceFromCurrent === -1) {
			return;
		}

		if (messagesCount !== null && distanceFromCurrent + 2 > messagesCount) {
			messagesCount = distanceFromCurrent + 20;
			buildMessages(false);
			await tick();
		}
	}

	// Throttle message list rebuilds to once per animation frame during streaming.
	// Structural changes (currentId change) always rebuild immediately.
	const handleHistoryChange = (currentId, _messages) => {
		if (!currentId) {
			messages = [];
			visibleMessages = [];
			return;
		}

		const currentIdChanged = currentId !== lastCurrentId;
		lastCurrentId = currentId;

		if (currentIdChanged) {
			// Structural change: new chat, navigation, new message — rebuild immediately
			cancelAnimationFrame(pendingRebuild);
			pendingRebuild = null;
			buildMessages();
		} else if (_messages) {
			// Content update (streaming) — throttle to once per frame
			if (!pendingRebuild) {
				pendingRebuild = requestAnimationFrame(() => {
					pendingRebuild = null;
					buildMessages(false);
				});
			}
		}
	};

	$: handleHistoryChange(history.currentId, history.messages);

	$: if (autoScroll && bottomPadding) {
		(async () => {
			await tick();
			scrollToBottom();
		})();
	}

	const scrollToBottom = () => {
		const element = document.getElementById('messages-container');
		if (!element) {
			return;
		}
		element.scrollTop = element.scrollHeight;
		requestAnimationFrame(() => {
			const element = document.getElementById('messages-container');
			if (element) {
				element.scrollTop = element.scrollHeight;
				requestAnimationFrame(() => {
					const element = document.getElementById('messages-container');
					if (element) {
						element.scrollTop = element.scrollHeight;
					}
				});
			}
		});
	};

	const updateChat = async () => {
		const targetChatId = chatId;
		if (!targetChatId) return;

		history = history;
		await tick();
		if (chatId !== targetChatId) return;

		await updateChatById(localStorage.token, targetChatId, {
			history: history,
			messages: messages
		});
		if (chatId !== targetChatId) return;

		currentChatPage.set(1);
		const refreshedChats = await getChatList(localStorage.token, $currentChatPage);
		if (chatId !== targetChatId) return;
		await chats.set(refreshedChats);
	};

	const gotoMessage = async (message, idx) => {
		// Determine the correct sibling list (either parent's children or root messages)
		let siblings;
		if (message.parentId !== null) {
			siblings = history.messages[message.parentId].childrenIds;
		} else {
			siblings = Object.values(history.messages)
				.filter((msg) => msg.parentId === null)
				.map((msg) => msg.id);
		}

		// Clamp index to a valid range
		idx = Math.max(0, Math.min(idx, siblings.length - 1));

		let messageId = siblings[idx];

		// If we're navigating to a different message
		if (message.id !== messageId) {
			// Drill down to the deepest child of that branch
			let messageChildrenIds = history.messages[messageId].childrenIds;
			while (messageChildrenIds.length !== 0) {
				messageId = messageChildrenIds.at(-1);
				messageChildrenIds = history.messages[messageId].childrenIds;
			}

			history.currentId = messageId;
		}

		await tick();

		// Optional auto-scroll
		if ($settings?.scrollOnBranchChange ?? true) {
			const element = document.getElementById('messages-container');
			autoScroll = element.scrollHeight - element.scrollTop <= element.clientHeight + 50;

			setTimeout(() => {
				scrollToBottom();
			}, 100);
		}
	};

	const showPreviousMessage = async (message) => {
		if (message.parentId !== null) {
			let messageId =
				history.messages[message.parentId].childrenIds[
					Math.max(history.messages[message.parentId].childrenIds.indexOf(message.id) - 1, 0)
				];

			if (message.id !== messageId) {
				let messageChildrenIds = history.messages[messageId].childrenIds;

				while (messageChildrenIds.length !== 0) {
					messageId = messageChildrenIds.at(-1);
					messageChildrenIds = history.messages[messageId].childrenIds;
				}

				history.currentId = messageId;
			}
		} else {
			let childrenIds = Object.values(history.messages)
				.filter((message) => message.parentId === null)
				.map((message) => message.id);
			let messageId = childrenIds[Math.max(childrenIds.indexOf(message.id) - 1, 0)];

			if (message.id !== messageId) {
				let messageChildrenIds = history.messages[messageId].childrenIds;

				while (messageChildrenIds.length !== 0) {
					messageId = messageChildrenIds.at(-1);
					messageChildrenIds = history.messages[messageId].childrenIds;
				}

				history.currentId = messageId;
			}
		}

		await tick();

		if ($settings?.scrollOnBranchChange ?? true) {
			const element = document.getElementById('messages-container');
			autoScroll = element.scrollHeight - element.scrollTop <= element.clientHeight + 50;

			setTimeout(() => {
				scrollToBottom();
			}, 100);
		}
	};

	const showNextMessage = async (message) => {
		if (message.parentId !== null) {
			let messageId =
				history.messages[message.parentId].childrenIds[
					Math.min(
						history.messages[message.parentId].childrenIds.indexOf(message.id) + 1,
						history.messages[message.parentId].childrenIds.length - 1
					)
				];

			if (message.id !== messageId) {
				let messageChildrenIds = history.messages[messageId].childrenIds;

				while (messageChildrenIds.length !== 0) {
					messageId = messageChildrenIds.at(-1);
					messageChildrenIds = history.messages[messageId].childrenIds;
				}

				history.currentId = messageId;
			}
		} else {
			let childrenIds = Object.values(history.messages)
				.filter((message) => message.parentId === null)
				.map((message) => message.id);
			let messageId =
				childrenIds[Math.min(childrenIds.indexOf(message.id) + 1, childrenIds.length - 1)];

			if (message.id !== messageId) {
				let messageChildrenIds = history.messages[messageId].childrenIds;

				while (messageChildrenIds.length !== 0) {
					messageId = messageChildrenIds.at(-1);
					messageChildrenIds = history.messages[messageId].childrenIds;
				}

				history.currentId = messageId;
			}
		}

		await tick();

		if ($settings?.scrollOnBranchChange ?? true) {
			const element = document.getElementById('messages-container');
			autoScroll = element.scrollHeight - element.scrollTop <= element.clientHeight + 50;

			setTimeout(() => {
				scrollToBottom();
			}, 100);
		}
	};

	const rateMessage = async (messageId, rating) => {
		history.messages[messageId].annotation = {
			...history.messages[messageId].annotation,
			rating: rating
		};

		await updateChat();
	};

	const editMessage = async (
		messageId: string,
		{ content, files }: { content: string; files?: any[] },
		submit = true
	) => {
		if ((selectedModels ?? []).filter((id) => id).length === 0) {
			toast.error($i18n.t('Model not selected'));
			return;
		}
		const messages = history.messages;
		const editedMessage = messages?.[messageId];
		if (!messages || !editedMessage) return;

		const currentMessage = history.currentId ? messages[history.currentId] : undefined;
		const isCurrentTurn = messageId === history.currentId || currentMessage?.parentId === messageId;
		if (!isCurrentTurn) {
			toast.error($i18n.t('Create a branch to edit historical messages'));
			return;
		}
		if (editedMessage.role === 'user') {
			if (submit) {
				// New user message
				let userPrompt = content;
				let userMessageId = uuidv4();

				let userMessage = {
					id: userMessageId,
					parentId: editedMessage.parentId,
					childrenIds: [],
					role: 'user',
					content: userPrompt,
					...(files && { files: files }),
					models: selectedModels,
					timestamp: Math.floor(Date.now() / 1000) // Unix epoch
				};

				let messageParentId = editedMessage.parentId;

				if (messageParentId && messages[messageParentId]) {
					messages[messageParentId].childrenIds = [
						...(messages[messageParentId].childrenIds ?? []),
						userMessageId
					];
				}

				messages[userMessageId] = userMessage;
				history.currentId = userMessageId;

				await tick();
				await sendMessage(history, userMessageId);
			} else {
				// Edit user message
				editedMessage.content = content;
				editedMessage.files = files;
				await updateChat();
			}
		} else {
			if (submit) {
				// New response message
				const responseMessageId = uuidv4();
				const message = editedMessage;
				const parentId = message.parentId;

				const responseMessage = {
					...message,
					id: responseMessageId,
					parentId: parentId,
					childrenIds: [],
					files: undefined,
					content: content,
					timestamp: Math.floor(Date.now() / 1000) // Unix epoch
				};

				messages[responseMessageId] = responseMessage;
				history.currentId = responseMessageId;

				// Append messageId to childrenIds of parent message
				if (parentId && messages[parentId]) {
					messages[parentId].childrenIds = [
						...(messages[parentId].childrenIds ?? []),
						responseMessageId
					];
				}

				await updateChat();
			} else {
				// Edit response message
				editedMessage.originalContent = editedMessage.content;
				editedMessage.content = content;
				await updateChat();
			}
		}
	};

	const actionMessage = async (actionId, message, event = null) => {
		await chatActionHandler(chatId, actionId, message.model, message.id, event);
	};

	const saveMessage = async (messageId, message) => {
		if (!history.messages?.[messageId]) {
			return;
		}

		history.messages[messageId] = message;
		await updateChat();
	};

	const deleteMessage = async (messageId) => {
		const messageToDelete = history.messages[messageId];
		const parentMessageId = messageToDelete.parentId;
		const childMessageIds = messageToDelete.childrenIds ?? [];

		// Collect all grandchildren
		const grandchildrenIds = childMessageIds.flatMap(
			(childId) => history.messages[childId]?.childrenIds ?? []
		);

		// Update parent's children
		if (parentMessageId && history.messages[parentMessageId]) {
			history.messages[parentMessageId].childrenIds = [
				...history.messages[parentMessageId].childrenIds.filter((id) => id !== messageId),
				...grandchildrenIds
			];
		}

		// Update grandchildren's parent
		grandchildrenIds.forEach((grandchildId) => {
			if (history.messages[grandchildId]) {
				history.messages[grandchildId].parentId = parentMessageId;
			}
		});

		// Delete the message and its children
		[messageId, ...childMessageIds].forEach((id) => {
			delete history.messages[id];
		});

		showMessage({ id: parentMessageId }, false);
	};

	onDestroy(() => {
		cancelAnimationFrame(pendingRebuild);
	});

	const triggerScroll = () => {
		if (autoScroll) {
			const element = document.getElementById('messages-container');
			autoScroll = element.scrollHeight - element.scrollTop <= element.clientHeight + 50;
			setTimeout(() => {
				scrollToBottom();
			}, 100);
		}
	};
</script>

<div class={className}>
	{#if Object.keys(history?.messages ?? {}).length == 0}
		<ChatPlaceholder modelIds={selectedModels} {onSelect} />
	{:else}
		<div class="w-full pt-2">
			{#key chatId}
				<section class="w-full" aria-labelledby="chat-conversation">
					<h2 class="sr-only" id="chat-conversation">{$i18n.t('Chat Conversation')}</h2>
					{#if messages.at(0)?.parentId !== null}
						<Loader
							on:visible={(e) => {
								console.log('visible');
								if (!messagesLoading) {
									loadMoreMessages();
								}
							}}
						>
							<div class="w-full flex justify-center py-1 text-xs animate-pulse items-center gap-2">
								<Spinner className=" size-4" />
								<div class=" ">{$i18n.t('Loading...')}</div>
							</div>
						</Loader>
					{/if}
					<ul role="log" aria-live="polite" aria-relevant="additions" aria-atomic="false">
						{#each messages as message, messageIdx (message.id)}
							<Message
								{chatId}
								bind:history
								{selectedModels}
								messageId={message.id}
								idx={messageIdx}
								{user}
								{gotoMessage}
								{showPreviousMessage}
								{showNextMessage}
								{updateChat}
								{editMessage}
								{deleteMessage}
								{rateMessage}
								{actionMessage}
								{saveMessage}
								{submitMessage}
								{regenerateResponse}
								{mergeResponses}
								{addMessages}
								{onBranchMessage}
								{branchingMessageId}
								{branchSupported}
								{triggerScroll}
								{readOnly}
								{editCodeBlock}
								{topPadding}
							/>
							{#if originalChatId && branchPointMessageId === message.id}
								<li
									class="list-none w-full max-w-5xl mx-auto px-5 my-5"
									aria-label={$i18n.t('Continued from chat')}
								>
									<div class="flex items-center gap-3 text-sm">
										<div class="h-px flex-1 bg-gray-200 dark:bg-gray-800"></div>
										<a
											href={`/c/${originalChatId}`}
											class="flex shrink-0 items-center gap-1.5 text-blue-600 hover:underline dark:text-blue-400"
											draggable="false"
										>
											<Branch className="size-4" />
											<span>{$i18n.t('Continued from chat')}</span>
										</a>
										<div class="h-px flex-1 bg-gray-200 dark:bg-gray-800"></div>
									</div>
								</li>
							{/if}
						{/each}
					</ul>
				</section>
				<div class="pb-18"></div>
				{#if bottomPadding}
					<div class="  pb-6"></div>
				{/if}
			{/key}
		</div>
	{/if}
</div>
