<script context="module" lang="ts">
	const invisibleDragImage = new Image();
	invisibleDragImage.src =
		'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=';
</script>

<script lang="ts">
	import { toast } from 'svelte-sonner';
	import { goto } from '$app/navigation';
	import { onMount, getContext, createEventDispatcher, tick } from 'svelte';
	const i18n = getContext('i18n');

	const dispatch = createEventDispatcher();

	import {
		cloneChatById,
		getChatList,
		getPinnedChatList,
		updateChatById,
		updateChatFolderIdById
	} from '$lib/apis/chats';
	import {
		chatId,
		chatTitleUpdates,
		chats,
		mobile,
		pinnedChats,
		showSidebar,
		currentChatPage,
		selectedFolder,
		activeChatIds,
		chatAttention,
		settings
	} from '$lib/stores';

	import ChatMenu from './ChatMenu.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import ShareChatModal from '$lib/components/chat/ShareChatModal.svelte';
	import GarbageBin from '$lib/components/icons/GarbageBin.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import ArchiveBox from '$lib/components/icons/ArchiveBox.svelte';
	import DragGhost from '$lib/components/common/DragGhost.svelte';
	import Check from '$lib/components/icons/Check.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';
	import Document from '$lib/components/icons/Document.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import { pendingChatActions, queueChatAction } from '$lib/utils/chatActions';
	import { applyChatTitle, chatIndicator, displayChatTitle } from '$lib/utils/chatState';

	export let className = '';

	export let id;
	export let title;
	export let createdAt: number | null = null;
	export let updatedAt: number | null = null;
	export let now = Date.now();
	$: displayTitle = displayChatTitle($chatTitleUpdates[id] ?? title, $i18n.t('New Chat'));
	$: indicator = chatIndicator($activeChatIds.has(id), $chatAttention[id]);

	export let selected = false;
	export let shiftKey = false;

	export let onDragEnd = () => {};

	function formatTimeAgo(timestamp: number, now: number): string {
		const diff = Math.max(0, now - timestamp * 1000);

		const seconds = Math.floor(diff / 1000);
		const minutes = Math.floor(seconds / 60);
		const hours = Math.floor(minutes / 60);
		const days = Math.floor(hours / 24);
		const weeks = Math.floor(days / 7);
		const years = Math.floor(days / 365);

		if (years > 0) return $i18n.t('{{COUNT}}y', { COUNT: years, context: 'time_ago' });
		if (weeks > 0) return $i18n.t('{{COUNT}}w', { COUNT: weeks, context: 'time_ago' });
		if (days > 0) return $i18n.t('{{COUNT}}d', { COUNT: days, context: 'time_ago' });
		if (hours > 0) return $i18n.t('{{COUNT}}h', { COUNT: hours, context: 'time_ago' });
		if (minutes > 0) return $i18n.t('{{COUNT}}m', { COUNT: minutes, context: 'time_ago' });
		return $i18n.t('Just now');
	}

	let showShareChatModal = false;
	let confirmEdit = false;

	let chatTitle = title;
	let originalTitle = '';
	let savingTitle = false;
	let showTitleSaveConfirm = false;

	const closeTitleEdit = () => {
		if (savingTitle) return;
		confirmEdit = false;
		showTitleSaveConfirm = false;
		chatTitle = '';
	};

	const saveTitle = async () => {
		if (savingTitle) return;
		const nextTitle = chatTitle.trim();
		if (nextTitle === '') {
			toast.error($i18n.t('Title cannot be an empty string.'));
			return;
		}
		if (nextTitle === originalTitle.trim()) {
			closeTitleEdit();
			return;
		}
		savingTitle = true;
		try {
			const updatedChat = await updateChatById(localStorage.token, id, {
				title: nextTitle
			});
			const savedTitle = updatedChat?.title ?? nextTitle;
			applyChatTitle(id, savedTitle);
			confirmEdit = false;
			chatTitle = '';
		} catch (error) {
			toast.error(`${error}`);
			await tick();
			document.getElementById(`chat-title-input-${id}`)?.focus();
		} finally {
			savingTitle = false;
		}
	};

	const cloneChatHandler = async (id) => {
		const res = await cloneChatById(
			localStorage.token,
			id,
			$i18n.t('Clone of {{TITLE}}', {
				TITLE: title
			})
		).catch((error) => {
			toast.error(`${error}`);
			return null;
		});

		if (res) {
			goto(`/c/${res.id}`);

			currentChatPage.set(1);
			await chats.set(await getChatList(localStorage.token, $currentChatPage));
			await pinnedChats.set(await getPinnedChatList(localStorage.token));
		}
	};

	const deleteChatHandler = (id: string) => {
		queueChatAction(id, 'delete', $i18n.t.bind($i18n), { title });
	};

	const archiveChatHandler = (id: string) => {
		queueChatAction(id, 'archive', $i18n.t.bind($i18n), { title });
	};

	// folderId null moves the chat out of its folder back to the default list.
	const moveChatHandler = async (chatId: string, folderId: string | null) => {
		if (chatId) {
			const res = await updateChatFolderIdById(localStorage.token, chatId, folderId).catch(
				(error) => {
					toast.error(`${error}`);
					return null;
				}
			);

			if (res) {
				toast.success($i18n.t('Chat moved successfully'));
			}
		} else {
			toast.error($i18n.t('Failed to move chat'));
		}
	};

	let itemElement;

	let dragged = false;
	let x = 0;
	let y = 0;

	const onDragStart = (event) => {
		event.stopPropagation();

		event.dataTransfer.setDragImage(invisibleDragImage, 0, 0);

		// Set the data to be transferred
		event.dataTransfer.setData(
			'text/plain',
			JSON.stringify({
				type: 'chat',
				id: id
			})
		);

		dragged = true;
		itemElement.style.opacity = '0.5'; // Optional: Visual cue to show it's being dragged
	};

	const onDrag = (event) => {
		event.stopPropagation();

		x = event.clientX;
		y = event.clientY;
	};

	const onDragEndHandler = (event) => {
		event.stopPropagation();

		itemElement.style.opacity = '1'; // Reset visual cue after drag
		dragged = false;

		onDragEnd(event);
	};

	const watchTitleEdit = () => {
		let frameFocusTimer: ReturnType<typeof setTimeout>;
		const requestClose = (event?: Event) => {
			if (!confirmEdit || showTitleSaveConfirm) return;
			if (savingTitle || chatTitle.trim() !== originalTitle.trim()) {
				event?.preventDefault();
				event?.stopImmediatePropagation();
				if (!savingTitle) showTitleSaveConfirm = true;
			} else {
				closeTitleEdit();
			}
		};
		const outsideClick = (event: MouseEvent) => {
			if (event.target instanceof Node && !itemElement.contains(event.target)) requestClose(event);
		};
		const frameFocus = () => {
			clearTimeout(frameFocusTimer);
			frameFocusTimer = setTimeout(() => {
				// Clicks in the embedded conversation never bubble into this document.
				if (document.activeElement instanceof HTMLIFrameElement) requestClose();
			}, 0);
		};
		document.addEventListener('click', outsideClick, true);
		window.addEventListener('blur', frameFocus);
		return {
			destroy() {
				clearTimeout(frameFocusTimer);
				document.removeEventListener('click', outsideClick, true);
				window.removeEventListener('blur', frameFocus);
			}
		};
	};

	onMount(() => {
		const el = itemElement;
		if (!el) return;

		el.addEventListener('dragstart', onDragStart);
		el.addEventListener('drag', onDrag);
		el.addEventListener('dragend', onDragEndHandler);

		return () => {
			el.removeEventListener('dragstart', onDragStart);
			el.removeEventListener('drag', onDrag);
			el.removeEventListener('dragend', onDragEndHandler);
		};
	});

	let showDeleteConfirm = false;

	const chatTitleInputKeydownHandler = (e: KeyboardEvent) => {
		if (e.isComposing || e.keyCode === 229) return;
		if (e.key === 'Enter') {
			e.preventDefault();
			void saveTitle();
		} else if (e.key === 'Escape') {
			e.preventDefault();
			closeTitleEdit();
		}
	};

	const renameHandler = async () => {
		originalTitle = displayTitle;
		chatTitle = displayTitle;
		confirmEdit = true;

		await tick();

		setTimeout(() => {
			const input = document.getElementById(`chat-title-input-${id}`);
			if (input) {
				input.focus();
				input.select();
			}
		}, 0);
	};
</script>

<!-- Dialogs mount on first use: a long list must not build three per row. -->
{#if showShareChatModal}
	<ShareChatModal bind:show={showShareChatModal} chatId={id} />
{/if}

{#if showTitleSaveConfirm}
<ConfirmDialog
	bind:show={showTitleSaveConfirm}
	title={$i18n.t('Save title changes?')}
	message={$i18n.t('Save the updated conversation title?')}
	confirmLabel={$i18n.t('Save')}
	cancelLabel={$i18n.t('Discard')}
	on:confirm={saveTitle}
	on:cancel={closeTitleEdit}
/>
{/if}

{#if showDeleteConfirm}
<ConfirmDialog
	bind:show={showDeleteConfirm}
	title={$i18n.t('Delete chat?')}
	on:confirm={() => {
		deleteChatHandler(id);
	}}
>
	<div class=" text-sm text-gray-500 flex-1 line-clamp-3">
		{$i18n.t('This will delete')} <span class="  font-semibold">{displayTitle}</span>.
	</div>
</ConfirmDialog>
{/if}

{#if dragged && x && y}
	<DragGhost {x} {y}>
		<div class=" bg-black/80 backdrop-blur-2xl px-2 py-1 rounded-lg w-fit max-w-40">
			<div class="flex items-center gap-1">
				<Document className=" size-[18px]" strokeWidth="2" />
				<div class=" text-xs text-white line-clamp-1">
					{displayTitle}
				</div>
			</div>
		</div>
	</DragGhost>
{/if}

<div
	id="sidebar-chat-group"
	data-chat-id={id}
	bind:this={itemElement}
	class="chat-row w-full {className} relative group"
	class:hidden={$pendingChatActions.has(id)}
	draggable={!confirmEdit}
>
	{#if confirmEdit}
		<div
			use:watchTitleEdit
			id="sidebar-chat-item"
			class=" w-full flex justify-between rounded-xl px-[11px] py-[6px] {id === $chatId ||
			confirmEdit
				? ($settings?.highContrastMode ?? false)
					? 'bg-gray-100 dark:bg-gray-800 selected'
					: 'bg-gray-100 dark:bg-gray-900 selected'
				: selected
					? ($settings?.highContrastMode ?? false)
						? 'bg-gray-100 dark:bg-gray-900 selected'
						: 'bg-gray-100 dark:bg-gray-950 selected'
					: 'group-hover:bg-gray-100 dark:group-hover:bg-gray-950'}  whitespace-nowrap text-ellipsis relative"
		>
			<input
				id="chat-title-input-{id}"
				bind:value={chatTitle}
				disabled={savingTitle}
				class=" bg-transparent w-full outline-hidden mr-10"
				on:keydown={chatTitleInputKeydownHandler}
			/>
		</div>
	{:else}
		<a
			id="sidebar-chat-item"
			class=" w-full flex justify-between rounded-xl px-[11px] py-[6px] {id === $chatId ||
			confirmEdit
				? ($settings?.highContrastMode ?? false)
					? 'bg-gray-100 dark:bg-gray-800 selected'
					: 'bg-gray-100 dark:bg-gray-900 selected'
				: selected
					? ($settings?.highContrastMode ?? false)
						? 'bg-gray-100 dark:bg-gray-900 selected'
						: 'bg-gray-100 dark:bg-gray-950 selected'
					: ' group-hover:bg-gray-100 dark:group-hover:bg-gray-950'}  whitespace-nowrap text-ellipsis"
			href="/c/{id}"
			aria-current={id === $chatId ? 'page' : undefined}
			on:click={(event) => {
				dispatch('select');

				if ($selectedFolder) {
					selectedFolder.set(null);
				}

				if ($mobile) {
					showSidebar.set(false);
				}

				if (event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey &&
					!window.dispatchEvent(new CustomEvent('wangh:open-chat', { detail: { id }, cancelable: true }))) {
					event.preventDefault();
				}
			}}
			on:dblclick={async (e) => {
				e.preventDefault();
				e.stopPropagation();

				renameHandler();
			}}
			draggable="false"
		>
			<!-- One status indicator (left side): running > failed > finished but not opened -->
			{#if indicator === 'running'}
				<div class="shrink-0 self-center pr-2">
					<Spinner className="size-3" />
				</div>
			{:else if indicator}
				<div class="shrink-0 self-center pr-2">
					<span class="flex size-3 items-center justify-center">
						<span
							class="inline-flex rounded-full size-2 {indicator === 'failed' ? 'bg-red-500' : 'bg-blue-500'}"
							role="img"
							aria-label={$i18n.t(indicator === 'failed' ? 'Response failed' : 'Response complete')}
							title={$i18n.t(indicator === 'failed' ? 'Response failed' : 'Response complete')}
						></span>
					</span>
				</div>
			{/if}

			<div class="flex self-center flex-1 w-full min-w-0">
				<div dir="auto" class="text-left self-center overflow-hidden w-full h-[20px] truncate">
					{displayTitle}
				</div>
			</div>

			<!-- Time ago indicator -->
			{#if updatedAt ?? createdAt}
				<div class="chat-age shrink-0 self-center text-[10px] text-gray-400 dark:text-gray-500 pl-2">
					{formatTimeAgo(updatedAt ?? createdAt, now)}
				</div>
			{/if}
		</a>
	{/if}

	<!-- svelte-ignore a11y-no-static-element-interactions -->
	<div
		id="sidebar-chat-item-menu"
		class="chat-actions
		{id === $chatId || confirmEdit
			? ($settings?.highContrastMode ?? false)
				? 'from-gray-100 dark:from-gray-800 selected'
				: 'from-gray-100 dark:from-gray-900 selected'
			: selected
				? ($settings?.highContrastMode ?? false)
					? 'from-gray-100 dark:from-gray-900 selected'
					: 'from-gray-100 dark:from-gray-950 selected'
				: 'from-gray-100 dark:from-gray-950'}
            absolute {className === 'pr-2'
			? 'right-[8px]'
			: 'right-1'} top-[4px] py-1 pr-0.5 mr-1.5 pl-5 bg-linear-to-l from-80%

              to-transparent"
	>
		{#if confirmEdit}
			<div
				class="flex self-center items-center space-x-1.5 z-10 translate-y-[0.5px] -translate-x-[0.5px]"
			>
				<Tooltip content={$i18n.t('Save')}>
					<button
						class="self-center transition dark:hover:text-white"
						type="button"
						aria-label={$i18n.t('Save')}
						disabled={savingTitle}
						on:mousedown|preventDefault
						on:click={saveTitle}
					>
						<Check className="size-4" strokeWidth="2" />
					</button>
				</Tooltip>
				<Tooltip content={$i18n.t('Cancel')}>
					<button
						class="self-center transition dark:hover:text-white"
						type="button"
						aria-label={$i18n.t('Cancel')}
						disabled={savingTitle}
						on:mousedown|preventDefault
						on:click={closeTitleEdit}
					>
						<XMark className="size-4" strokeWidth="2" />
					</button>
				</Tooltip>
			</div>
		{:else if shiftKey}
			<div class=" flex items-center self-center space-x-1.5">
				<Tooltip content={$i18n.t('Archive')} className="flex items-center">
					<button
						class=" self-center dark:hover:text-white transition disabled:cursor-not-allowed"
						aria-label={$i18n.t('Archive')}
						disabled={$pendingChatActions.has(id)}
						on:click={() => {
							archiveChatHandler(id);
						}}
						type="button"
					>
						<ArchiveBox className="size-4  translate-y-[0.5px]" strokeWidth="2" />
					</button>
				</Tooltip>

				<Tooltip content={$i18n.t('Delete')}>
					<button
						class=" self-center dark:hover:text-white transition disabled:cursor-not-allowed"
						aria-label={$i18n.t('Delete')}
						disabled={$pendingChatActions.has(id)}
						on:click={() => {
							deleteChatHandler(id);
						}}
						type="button"
					>
						<GarbageBin strokeWidth="2" />
					</button>
				</Tooltip>
			</div>
		{:else}
			<div class="flex self-center z-10 items-end">
				<ChatMenu
					chatId={id}
					cloneChatHandler={() => {
						cloneChatHandler(id);
					}}
					shareHandler={() => {
						showShareChatModal = true;
					}}
					{moveChatHandler}
					archiveChatHandler={() => {
						archiveChatHandler(id);
					}}
					{renameHandler}
					deleteHandler={() => {
						showDeleteConfirm = true;
					}}
					onClose={() => {
						dispatch('unselect');
					}}
					on:change={async () => {
						dispatch('change');
					}}
					on:tag={(e) => {
						dispatch('tag', e.detail);
					}}
				>
					<button
						aria-label="Chat Menu"
						class=" self-center dark:hover:text-white transition m-0"
						on:click={() => {
							dispatch('select');
						}}
					>
						<svg
							xmlns="http://www.w3.org/2000/svg"
							viewBox="0 0 16 16"
							fill="currentColor"
							class="w-4 h-4"
						>
							<path
								d="M2 8a1.5 1.5 0 1 1 3 0 1.5 1.5 0 0 1-3 0ZM6.5 8a1.5 1.5 0 1 1 3 0 1.5 1.5 0 0 1-3 0ZM12.5 6.5a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3Z"
							/>
						</svg>
					</button>
				</ChatMenu>
			</div>
		{/if}
	</div>

	{#if id === $chatId}
		<button
			id="delete-chat-button"
			class="hidden"
			type="button"
			aria-label={$i18n.t('Delete Chat')}
			on:click={() => {
				showDeleteConfirm = true;
			}}
		></button>
	{/if}
</div>

<style>
	.chat-actions {
		visibility: hidden;
	}

	.chat-row:hover > .chat-actions,
	.chat-row:focus-within > .chat-actions,
	.chat-actions.selected {
		visibility: visible;
	}

	.chat-row:hover .chat-age,
	.chat-row:focus-within .chat-age,
	.chat-row:has(> .chat-actions.selected) .chat-age {
		visibility: hidden;
	}
</style>
