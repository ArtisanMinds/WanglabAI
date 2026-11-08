<script>
	import { getContext, createEventDispatcher, onMount, onDestroy, tick } from 'svelte';

	const i18n = getContext('i18n');
	const dispatch = createEventDispatcher();

	import DOMPurify from 'dompurify';
	import fileSaver from 'file-saver';
	const { saveAs } = fileSaver;

	import { goto } from '$app/navigation';
	import { page } from '$app/stores';
	import { toast } from 'svelte-sonner';

	import { chatId, chatUpdatedAtUpdates, mobile, selectedFolder, showSidebar } from '$lib/stores';
	import { withChatRecency, withLocatedChat } from '$lib/utils/chatState';
	import { pendingChatActions } from '$lib/utils/chatActions';

	import {
		deleteFolderById,
		updateFolderIsExpandedById,
		updateFolderById,
		getFolderById
	} from '$lib/apis/folders';
	import {
		getChatById,
		getChatsByFolderId,
		getChatListPageByFolderId,
		updateChatFolderIdById,
		importChats
	} from '$lib/apis/chats';

	import ChevronDown from '../../icons/ChevronDown.svelte';
	import ChevronRight from '../../icons/ChevronRight.svelte';
	import Collapsible from '../../common/Collapsible.svelte';

	import FolderOpen from '$lib/components/icons/FolderOpen.svelte';
	import Folder from '$lib/components/icons/Folder.svelte';
	import EllipsisHorizontal from '$lib/components/icons/EllipsisHorizontal.svelte';

	import ChatItem from './ChatItem.svelte';
	import FolderMenu from './Folders/FolderMenu.svelte';
	import DeleteConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import FolderModal from './Folders/FolderModal.svelte';
	import Emoji from '$lib/components/common/Emoji.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';

	export let folderRegistry = {};
	export let open = false;

	export let folders;
	export let folderId;
	export let shiftKey = false;
	export let locatedChat = null;

	export let className = '';

	export let deleteFolderContents = false;

	export let onDelete = (e) => {};

	let folderElement;

	let showFolderModal = false;
	let edit = false;

	let draggedOver = false;

	let name = '';
	$: childFolders = Object.values(folders).filter((folder) => folder.parent_id === folderId).sort((a, b) => a.name.localeCompare(b.name, $i18n.language, { numeric: true }));
	$: visibleChats = withChatRecency(withLocatedChat(chats ?? [], locatedChat?.folder_id === folderId && !locatedChat.pinned && !locatedChat.archived ? locatedChat : null).filter(chat => !$pendingChatActions.has(chat.id)), $chatUpdatedAtUpdates);

	const selectFolder = async ({ newChat = false } = {}) => {
		const folder = folders[folderId];
		if (!folder) return;

		selectedFolder.set(folder);
		const unhandled = window.dispatchEvent(
			new CustomEvent('wangh:folder-selected', { detail: { folderId: folder.id, folder, newChat }, cancelable: true })
		);
		if (unhandled && $page.url.pathname !== '/') await goto('/');

		if ($mobile) showSidebar.set(false);
	};

	const sortFolderChats = (items) =>
		[...items].sort(
			(a, b) =>
				Number(b.updated_at ?? 0) - Number(a.updated_at ?? 0) ||
				String(a.id).localeCompare(String(b.id))
		);

	const mergeFolderChats = (items, nextItems) => {
		const merged = [...items];
		const indexById = new Map(merged.map((chat, index) => [chat.id, index]));

		for (const chat of nextItems) {
			if (!chat?.id) {
				continue;
			}

			const index = indexById.get(chat.id);
			if (index === undefined) {
				indexById.set(chat.id, merged.length);
				merged.push(chat);
			} else {
				merged[index] = { ...merged[index], ...chat };
			}
		}

		return sortFolderChats(merged);
	};

	const onDragOver = (e) => {
		e.preventDefault();
		e.stopPropagation();
		draggedOver = true;
	};

	const onDrop = async (e) => {
		e.preventDefault();
		e.stopPropagation();
		let droppedChat = false;

		if (folderElement.contains(e.target)) {
			console.log('Dropped on the Button');

			if (e.dataTransfer.items && e.dataTransfer.items.length > 0) {
				// Iterate over all items in the DataTransferItemList use functional programming
				for (const item of Array.from(e.dataTransfer.items)) {
					// If dropped items aren't files, reject them
					if (item.kind === 'file') {
						const file = item.getAsFile();
						if (file && file.type === 'application/json') {
							console.log('Dropped file is a JSON file!');

							// Read the JSON file with FileReader
							const reader = new FileReader();
							reader.onload = async function (event) {
								try {
									const fileContent = JSON.parse(event.target.result);
									open = true;
									dispatch('import', {
										folderId: folderId,
										items: fileContent
									});
								} catch (error) {
									console.error('Error parsing JSON file:', error);
								}
							};

							// Start reading the file
							reader.readAsText(file);
						} else {
							console.error('Only JSON file types are supported.');
						}

						console.log(file);
					} else {
						// Handle the drag-and-drop data for folders or chats (same as before)
						const dataTransfer = e.dataTransfer.getData('text/plain');

						try {
							const data = JSON.parse(dataTransfer);
							console.log(data);

							const { type, id, item } = data;

							if (type === 'chat') {
								droppedChat = true;
								open = true;

								let chat = await getChatById(localStorage.token, id).catch((error) => {
									return null;
								});
								if (!chat && item) {
									chat = await importChats(localStorage.token, [
										{
											chat: item.chat,
											meta: item?.meta ?? {},
											pinned: false,
											folder_id: null,
											created_at: item?.created_at ?? null,
											updated_at: item?.updated_at ?? null
										}
									]).catch((error) => {
										toast.error(`${error}`);
										return null;
									});
								}

								if (chat) {
									// Move the chat
									await updateChatFolderIdById(
										localStorage.token,
										chat.id,
										folderId
									).catch((error) => {
										toast.error(`${error}`);
										return null;
									});
								}
							}
						} catch (error) {
							console.log('Error parsing dataTransfer:', error);
						}
					}
				}
			}

			if (!droppedChat) setFolderItems();
			draggedOver = false;
		}
	};

	const onDragLeave = (e) => {
		e.preventDefault();
		draggedOver = false;
	};

	onMount(async () => {
		open = folders[folderId].is_expanded;
		folderRegistry[folderId] = {
			setFolderItems,
			removeChat: (id) => {
				chats = chats?.filter(chat => chat.id !== id) ?? null;
				pendingUpsertChats = pendingUpsertChats.filter(chat => chat.id !== id);
				if (chatsLoading) removedDuringLoad.add(id);
			},
			reveal: async () => {
				open = true;
				await setFolderItems();
				await tick();
			},
			upsertChat: (chat) => {
				if (chat.folder_id && chat.folder_id !== folderId) {
					return;
				}
				removedDuringLoad.delete(chat.id);

				if (chatsLoading) {
					pendingUpsertChats = mergeFolderChats(pendingUpsertChats, [chat]);
				}
				if (open || chats) {
					chats = mergeFolderChats(chats ?? [], [chat]);
				}
			}
		};
		if (folderElement) {
			folderElement.addEventListener('dragover', onDragOver);
			folderElement.addEventListener('drop', onDrop);
			folderElement.addEventListener('dragleave', onDragLeave);
		}

		if (folders[folderId]?.new) {
			delete folders[folderId].new;
			await tick();
			renameHandler();
		}
	});

	onDestroy(() => {
		clearTimeout(isExpandedUpdateTimeout);
		delete folderRegistry[folderId];
		if (folderElement) {
			folderElement.removeEventListener('dragover', onDragOver);
			folderElement.removeEventListener('drop', onDrop);
			folderElement.removeEventListener('dragleave', onDragLeave);
		}
	});

	let showDeleteConfirm = false;

	const deleteHandler = async () => {
		const res = await deleteFolderById(localStorage.token, folderId, deleteFolderContents).catch(
			(error) => {
				toast.error(`${error}`);
				return null;
			}
		);

		if (res) {
			toast.success($i18n.t('Folder deleted successfully'));
			window.dispatchEvent(new CustomEvent('wangh:folder-deleted', { detail: { folderId } }));
			if ($selectedFolder?.id === folderId) selectedFolder.set(null);
			onDelete(folderId);
		}
	};

	const updateHandler = async ({ name, meta, data }) => {
		name = name.trim();
		if (name === '') {
			toast.error($i18n.t('Folder name cannot be empty.'));
			return false;
		}

		const currentName = folders[folderId].name;

		folders[folderId].name = name;

		const res = await updateFolderById(localStorage.token, folderId, {
			name,
			...(meta ? { meta } : {}),
			...(data ? { data } : {})
		}).catch((error) => {
			toast.error(`${error}`);

			folders[folderId].name = currentName;
			return null;
		});

		if (res) {
			folders[folderId].name = name;
			if (data) {
				folders[folderId].data = data;
			}

			// toast.success($i18n.t('Folder name updated successfully'));
			toast.success($i18n.t('Folder updated successfully'));

			if ($selectedFolder?.id === folderId) {
				const folder = await getFolderById(localStorage.token, folderId).catch((error) => {
					toast.error(`${error}`);
					return null;
				});

				if (folder) {
					await selectedFolder.set(folder);
				}
			}
			dispatch('update');
		}
		return Boolean(res);
	};

	const isExpandedUpdateHandler = async () => {
		const res = await updateFolderIsExpandedById(localStorage.token, folderId, open).catch(
			(error) => {
				toast.error(`${error}`);
				return null;
			}
		);
	};

	let isExpandedUpdateTimeout;

	const isExpandedUpdateDebounceHandler = () => {
		clearTimeout(isExpandedUpdateTimeout);
		isExpandedUpdateTimeout = setTimeout(() => {
			isExpandedUpdateHandler();
		}, 500);
	};

	const SIDEBAR_CHATS_PAGE_SIZE = 10;
	let chats = null;
	let hasMoreChats = false;
	let chatsLoading = false;
	let queuedReload = false;
	let pendingUpsertChats = [];
	let removedDuringLoad = new Set();

	export const setFolderItems = async (append = false) => {
		if (!open) {
			chats = null;
			hasMoreChats = false;
			queuedReload = false;
			pendingUpsertChats = [];
			return;
		}

		if (chatsLoading) {
			if (!append) {
				queuedReload = true;
			}
			return;
		}

		const nextPage = append ? Math.floor((chats?.length ?? 0) / SIDEBAR_CHATS_PAGE_SIZE) + 1 : 1;
		chatsLoading = true;
		pendingUpsertChats = [];
		removedDuringLoad = new Set();
		await tick();

		if (!open) {
			chatsLoading = false;
			pendingUpsertChats = [];
			return;
		}

		try {
			const res = await getChatListPageByFolderId(localStorage.token, folderId, nextPage);
			const nextChats = res?.chats ?? [];
			const merged = append ? mergeFolderChats(chats ?? [], nextChats) : nextChats;
			const pendingChats = pendingUpsertChats;
			pendingUpsertChats = [];
			chats = mergeFolderChats(merged, pendingChats).filter(chat => !removedDuringLoad.has(chat.id));
			hasMoreChats = res?.has_more ?? nextChats.length === SIDEBAR_CHATS_PAGE_SIZE;
		} catch (error) {
			pendingUpsertChats = [];
			toast.error(`${error}`);
			if (!append && chats === null) {
				chats = [];
			}
		} finally {
			chatsLoading = false;
			if (queuedReload) {
				queuedReload = false;
				void setFolderItems();
			}
		}
	};

	$: if (open && chats === null && !chatsLoading) {
		void setFolderItems();
	}

	const renameHandler = async () => {
		console.log('Edit');
		await tick();
		name = folders[folderId].name;
		edit = true;

		await tick();
		await tick();

		const input = document.getElementById(`folder-${folderId}-input`);
		if (input) {
			input.focus();
			input.select();
		}
	};

	const exportHandler = async () => {
		const chats = await getChatsByFolderId(localStorage.token, folderId).catch((error) => {
			toast.error(`${error}`);
			return null;
		});
		if (!chats) {
			return;
		}

		const blob = new Blob([JSON.stringify(chats)], {
			type: 'application/json'
		});

		saveAs(blob, `folder-${folders[folderId].name}-export-${Date.now()}.json`);
	};
</script>

<DeleteConfirmDialog
	bind:show={showDeleteConfirm}
	title={$i18n.t('Delete folder?')}
	on:confirm={() => {
		deleteHandler();
	}}
>
	<div class=" text-sm text-gray-700 dark:text-gray-300 flex-1 line-clamp-3 mb-2">
		<!-- {$i18n.t('This will delete <strong>{{NAME}}</strong> and <strong>all its contents</strong>.', {
				NAME: folders[folderId].name
			})} -->

		{$i18n.t(`Are you sure you want to delete "{{NAME}}"?`, {
			NAME: folders[folderId].name
		})}
	</div>

	<div class="flex items-center gap-1.5">
		<input type="checkbox" bind:checked={deleteFolderContents} />

		<div class="text-xs text-gray-500">
			{$i18n.t('Delete conversations in this group')}
		</div>
	</div>
</DeleteConfirmDialog>

<FolderModal bind:show={showFolderModal} edit={true} {folderId} onSubmit={updateHandler} />

<div bind:this={folderElement} class="relative {className}" data-sidebar-directory={folderId}>
	{#if draggedOver}
		<div
			class="absolute top-0 left-0 w-full h-full rounded-xs bg-gray-100/50 dark:bg-gray-700/20 bg-opacity-50 dark:bg-opacity-10 z-50 pointer-events-none touch-none"
		></div>
	{/if}

	<Collapsible
		bind:open
		className="w-full"
		buttonClassName="w-full"
		onChange={(state) => {
			dispatch('open', state);
		}}
	>
		<!-- svelte-ignore a11y-no-static-element-interactions -->
		<div class="w-full group">
			<div
				id="folder-{folderId}-button"
				class="relative w-full py-1 px-1.5 rounded-xl flex items-center gap-1.5 hover:bg-gray-100 dark:hover:bg-gray-900 transition {$selectedFolder?.id ===
				folderId
					? 'bg-gray-100 dark:bg-gray-900 selected'
					: ''}"
				role="button"
				tabindex="0"
				on:dblclick={(e) => {
					e.stopPropagation();
					renameHandler();
				}}
				aria-expanded={open}
				on:click={(e) => {
					e.stopPropagation();
					open = !open;
					isExpandedUpdateDebounceHandler();
				}}
				on:keydown={(e) => {
					if (e.target !== e.currentTarget) return;
					if (e.key === 'Enter' || e.key === ' ') {
						e.preventDefault();
						open = !open;
						isExpandedUpdateDebounceHandler();
					}
				}}
				on:pointerup={(e) => {
					e.stopPropagation();
				}}
			>
				<button
					type="button"
					class="shrink-0 text-gray-500 p-1 hover:bg-gray-200 dark:hover:bg-gray-850 rounded-lg"
					aria-label={`${$i18n.t(open ? 'Collapse' : 'Expand')}: ${folders[folderId].name}`}
					aria-expanded={open}
					on:click={(e) => {
						e.stopPropagation();
						e.stopImmediatePropagation();
						open = !open;
						isExpandedUpdateDebounceHandler();
					}}
				>
					{#if open}
						<ChevronDown className="size-3" strokeWidth="2" />
					{:else}
						<ChevronRight className="size-3" strokeWidth="2" />
					{/if}
				</button>

				<span class="shrink-0 text-gray-600 dark:text-gray-400" data-sidebar-folder-icon>
					{#if folders[folderId]?.meta?.icon}
						<Emoji className="size-4" shortCode={folders[folderId].meta.icon} />
					{:else if open}
						<FolderOpen className="size-4" />
					{:else}
						<Folder className="size-4" />
					{/if}
				</span>

				<div
					class="min-w-0 flex-1 text-start truncate"
					title={folders[folderId].meta?.workspace_label ?? folders[folderId].name}
				>
					{#if edit}
						<input
							id="folder-{folderId}-input"
							type="text"
							bind:value={name}
							on:blur={() => {
								console.log('Blur');
								updateHandler({ name });
								edit = false;
							}}
							on:click={(e) => {
								// Prevent accidental collapse toggling when clicking inside input
								e.stopPropagation();
							}}
							on:mousedown={(e) => {
								// Prevent accidental collapse toggling when clicking inside input
								e.stopPropagation();
							}}
							on:keydown={(e) => {
								if (e.key === 'Enter') {
									updateHandler({ name });
									edit = false;
								}
							}}
							class="w-full h-full bg-transparent outline-hidden"
						/>
					{:else}
						{folders[folderId].meta?.workspace_label ?? folders[folderId].name}
					{/if}
				</div>

				<div class="shrink-0 self-center flex items-center text-gray-500 dark:text-gray-400">
					<FolderMenu
						onEdit={() => {
							showFolderModal = true;
						}}
						onDelete={() => {
							showDeleteConfirm = true;
						}}
						onExport={() => {
							exportHandler();
						}}
						onNewChat={() => selectFolder({ newChat: true })}
					>
						<div class="p-1 hover:bg-gray-200 dark:hover:bg-gray-850 rounded-lg touch-auto">
							<EllipsisHorizontal className="size-4" strokeWidth="2.5" />
						</div>
					</FolderMenu>
				</div>
			</div>
		</div>

		<div slot="content" class="w-full">
			{#if open}
				{#each childFolders as child (child.id)}
					<svelte:self className="ml-3 min-w-0" bind:folderRegistry {folders} folderId={child.id} {shiftKey} {locatedChat} {onDelete}
						on:import={(event) => dispatch('import', event.detail)}
						on:update={(event) => dispatch('update', event.detail)}
						on:change={(event) => dispatch('change', event.detail)} />
				{/each}
			{/if}
			{#if visibleChats.length > 0 || hasMoreChats}
				<div
					class="ml-6 pl-1 mt-[1px] min-w-0 flex flex-col border-s border-gray-200 dark:border-gray-850"
				>
					{#each visibleChats as chat (chat.id)}
						<ChatItem
							id={chat.id}
							title={chat.title}
							createdAt={chat.created_at}
							updatedAt={chat.updated_at}
							{shiftKey}
							on:change={(e) => {
								dispatch('change', e.detail);
							}}
						/>
					{/each}

					{#if hasMoreChats}
						<button
							type="button"
							class="mx-1 my-1 flex h-7 items-center justify-center rounded-lg text-xs text-gray-500 transition hover:bg-gray-100 hover:text-gray-700 disabled:cursor-wait disabled:opacity-60 dark:text-gray-400 dark:hover:bg-gray-900 dark:hover:text-gray-200"
							disabled={chatsLoading}
							on:click|stopPropagation={() => setFolderItems(true)}
						>
							{#if chatsLoading}
								<Spinner className="size-3.5" />
							{:else}
								{$i18n.t('Load More')}
							{/if}
						</button>
					{/if}
				</div>
			{/if}

			{#if chats === null}
				<div class="flex justify-center items-center p-2">
					<Spinner className="size-4 text-gray-500" />
				</div>
			{/if}
		</div>
	</Collapsible>
</div>
