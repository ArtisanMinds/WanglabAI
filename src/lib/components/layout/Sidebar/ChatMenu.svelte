<script lang="ts">
	import { DropdownMenu } from 'bits-ui';
	import { createEventDispatcher, getContext, onDestroy } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { flyAndScale } from '$lib/utils/transitions';
	import { isDshBoundChat } from '$lib/utils/wangh';
	import { getChatById, getChatExport, toggleChatPinnedStatusById } from '$lib/apis/chats';
	import {
		conversationDownloadFilename,
		formatConversationAsMarkdown
	} from '$lib/utils/chatExport';
	import fileSaver from 'file-saver';
	import { folders, user } from '$lib/stores';
	import Dropdown from '$lib/components/common/Dropdown.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import GarbageBin from '$lib/components/icons/GarbageBin.svelte';
	import Pencil from '$lib/components/icons/Pencil.svelte';
	import Share from '$lib/components/icons/Share.svelte';
	import ArchiveBox from '$lib/components/icons/ArchiveBox.svelte';
	import DocumentDuplicate from '$lib/components/icons/DocumentDuplicate.svelte';
	import Bookmark from '$lib/components/icons/Bookmark.svelte';
	import BookmarkSlash from '$lib/components/icons/BookmarkSlash.svelte';
	import Download from '$lib/components/icons/Download.svelte';
	import Folder from '$lib/components/icons/Folder.svelte';

	const dispatch = createEventDispatcher();
	const i18n = getContext('i18n');

	export let shareHandler: Function;
	export let moveChatHandler: Function;
	export let cloneChatHandler: Function;
	export let archiveChatHandler: Function;
	export let renameHandler: Function;
	export let deleteHandler: Function;
	export let onClose: Function;
	export let chatId = '';

	let show = false;
	let pinned = false;
	let chat = null;
	let chatLoadGeneration = 0;
	let exporting = false;
	let exportRequest: AbortController | null = null;
	onDestroy(() => exportRequest?.abort());

	$: canShareSnapshot = chat !== null;
	$: canCloneLegacyChat = chat !== null && !isDshBoundChat(chat.chat);

	const pinHandler = async () => {
		try {
			await toggleChatPinnedStatusById(localStorage.token, chatId);
			dispatch('change');
		} catch (error) {
			toast.error(String(error));
		}
	};

	const loadChat = async () => {
		const generation = ++chatLoadGeneration;
		chat = null;
		const loaded = await getChatById(localStorage.token, chatId).catch(() => null);
		if (generation !== chatLoadGeneration || !show) return;
		chat = loaded;
		pinned = Boolean(loaded?.pinned);
	};

	const downloadConversation = async () => {
		if (exporting) return;
		exporting = true;
		const id = chatId;
		const request = new AbortController();
		exportRequest = request;
		try {
			const { title, messages } = await getChatExport(localStorage.token, id, request.signal);
			request.signal.throwIfAborted();
			const blob = new Blob([formatConversationAsMarkdown(title, messages, location.origin)], {
				type: 'text/markdown;charset=utf-8'
			});
			fileSaver.saveAs(blob, conversationDownloadFilename(title));
		} catch (error) {
			if (!request.signal.aborted)
				toast.error(
					typeof error?.detail === 'string' ? error.detail : $i18n.t('Failed to download file')
				);
		} finally {
			if (exportRequest === request) exportRequest = null;
			exporting = false;
		}
	};

	$: if (show) {
		void loadChat();
	}
</script>

<Dropdown
	bind:show
	on:change={(e) => {
		if (e.detail === false) {
			onClose();
		}
	}}
>
	<Tooltip content={$i18n.t('More')}>
		<slot />
	</Tooltip>

	<div slot="content">
		<DropdownMenu.Content
			class="select-none w-full max-w-[200px] rounded-2xl px-1 py-1  border border-gray-100  dark:border-gray-800 z-50 bg-white dark:bg-gray-850 dark:text-white shadow-lg transition"
			sideOffset={-2}
			side="bottom"
			align="start"
			transition={flyAndScale}
		>
			{#if canShareSnapshot && ($user?.role === 'admin' || ($user?.permissions?.chat?.share ?? true))}
				<DropdownMenu.Item
					draggable="false"
					class="flex gap-2 items-center px-3 py-1.5 text-sm  cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800  rounded-xl"
					on:click={() => {
						shareHandler();
					}}
				>
					<Share strokeWidth="1.5" />
					<div class="flex items-center">{$i18n.t('Share')}</div>
				</DropdownMenu.Item>
			{/if}

			{#if $user?.role === 'admin' || ($user?.permissions?.chat?.export ?? true)}
				<DropdownMenu.Item
					draggable="false"
					disabled={exporting}
					class="flex gap-2 items-center px-3 py-1.5 text-sm cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800 rounded-xl data-disabled:opacity-50"
					on:click={downloadConversation}
				>
					<Download strokeWidth="1.5" />
					<div class="flex items-center">{$i18n.t('Download')}</div>
				</DropdownMenu.Item>
			{/if}

			<DropdownMenu.Item
				draggable="false"
				class="flex gap-2 items-center px-3 py-1.5 text-sm  cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800 rounded-xl"
				on:click={() => {
					renameHandler();
				}}
			>
				<Pencil strokeWidth="1.5" />
				<div class="flex items-center">{$i18n.t('Rename')}</div>
			</DropdownMenu.Item>

			<hr class="border-gray-50/30 dark:border-gray-800/30 my-1" />

			<DropdownMenu.Item
				draggable="false"
				class="flex gap-2 items-center px-3 py-1.5 text-sm  cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800 rounded-xl"
				on:click={() => {
					pinHandler();
				}}
			>
				{#if pinned}
					<BookmarkSlash strokeWidth="1.5" />
					<div class="flex items-center">{$i18n.t('Unpin')}</div>
				{:else}
					<Bookmark strokeWidth="1.5" />
					<div class="flex items-center">{$i18n.t('Pin')}</div>
				{/if}
			</DropdownMenu.Item>

			{#if canCloneLegacyChat}
				<DropdownMenu.Item
					draggable="false"
					class="flex gap-2 items-center px-3 py-1.5 text-sm  cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800 rounded-xl"
					on:click={() => {
						cloneChatHandler();
					}}
				>
					<DocumentDuplicate strokeWidth="1.5" />
					<div class="flex items-center">{$i18n.t('Clone')}</div>
				</DropdownMenu.Item>
			{/if}

			{#if chatId && $folders.length > 0}
				<DropdownMenu.Sub>
					<DropdownMenu.SubTrigger
						draggable="false"
						class="flex gap-2 items-center px-3 py-1.5 text-sm cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800 rounded-xl select-none w-full"
					>
						<Folder />

						<div class="flex items-center">{$i18n.t('Move')}</div>
					</DropdownMenu.SubTrigger>
					<DropdownMenu.SubContent
						class="select-none w-full max-w-[200px] rounded-2xl p-1 z-50 bg-white dark:bg-gray-850 dark:text-white border border-gray-100  dark:border-gray-800 shadow-lg max-h-52 overflow-y-auto scrollbar-hidden"
						transition={flyAndScale}
						sideOffset={8}
					>
						{#if chat?.folder_id}
							<DropdownMenu.Item
								draggable="false"
								class="flex gap-2 items-center px-3 py-1.5 text-sm cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800 rounded-xl"
								on:click={() => {
									moveChatHandler(chatId, null);
								}}
							>
								<div class="truncate">{$i18n.t('Remove from folder')}</div>
							</DropdownMenu.Item>
							<hr class="border-gray-50/30 dark:border-gray-800/30 my-1" />
						{/if}
						{#each [...$folders]
							.filter((folder) => folder.id !== chat?.folder_id)
							.sort((a, b) => b.updated_at - a.updated_at) as folder (folder.id)}
							<DropdownMenu.Item
								draggable="false"
								class="flex gap-2 items-center px-3 py-1.5 text-sm cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800 rounded-xl overflow-hidden"
								on:click={() => {
									moveChatHandler(chatId, folder.id);
								}}
							>
								<div class="shrink-0">
									<Folder />
								</div>

								<div class="truncate">{folder?.name ?? 'Folder'}</div>
							</DropdownMenu.Item>
						{/each}
					</DropdownMenu.SubContent>
				</DropdownMenu.Sub>
			{/if}

			<DropdownMenu.Item
				draggable="false"
				class="flex gap-2 items-center px-3 py-1.5 text-sm  cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800 rounded-xl"
				on:click={() => {
					archiveChatHandler();
				}}
			>
				<ArchiveBox strokeWidth="1.5" />
				<div class="flex items-center">{$i18n.t('Archive')}</div>
			</DropdownMenu.Item>

			<DropdownMenu.Item
				draggable="false"
				class="flex  gap-2  items-center px-3 py-1.5 text-sm  cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800 rounded-xl"
				on:click={() => {
					deleteHandler();
				}}
			>
				<GarbageBin strokeWidth="1.5" />
				<div class="flex items-center">{$i18n.t('Delete')}</div>
			</DropdownMenu.Item>
		</DropdownMenu.Content>
	</div>
</Dropdown>
