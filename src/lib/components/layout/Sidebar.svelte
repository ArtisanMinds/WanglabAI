<script lang="ts">
	import { toast } from 'svelte-sonner';

	import { goto } from '$app/navigation';
	import {
		user,
		chats,
		chatId,
		chatUpdatedAtUpdates,
		tags,
		folders as _folders,
		showSidebar,
		showSearch,
		showSkillMarket,
		mobile,
		showArchivedChats,
		pinnedChats,
		scrollPaginationEnabled,
		currentChatPage,
		config,
		isApp,
		selectedFolder,
		WEBUI_NAME,
		sidebarWidth,
		registerFolderRefreshHandler
	} from '$lib/stores';
	import { isLocatedPastLoaded, reconcileChatStates, withChatRecency, withLocatedChat } from '$lib/utils/chatState';
	import { chatListRequest, confirmedChatDeletions, listenForChatDeletions, pendingChatActions, type ChatRemoval } from '$lib/utils/chatActions';
	import type { FolderNode } from '$lib/utils/folderTree';
	import { preloadSkillMarket } from '$lib/utils/load-skill-market';
	import { onMount, getContext, tick } from 'svelte';

	const i18n = getContext('i18n');

	import {
		getChatList,
		getAllTags,
		getPinnedChatList,
		toggleChatPinnedStatusById,
		getChatById,
		getChatLocation,
		type ChatLocation,
		CHAT_FOLDER_MOVED_EVENT,
		type ChatFolderMoveResponse,
		updateChatFolderIdById,
		importChats
	} from '$lib/apis/chats';
	import { createNewFolder, getFolders } from '$lib/apis/folders';
	import { WEBUI_API_BASE_URL, WEBUI_BASE_URL } from '$lib/constants';

	import ArchivedChatsModal from './ArchivedChatsModal.svelte';
	import Grid from '$lib/components/icons/Grid.svelte';
	import FolderOpen from '$lib/components/icons/FolderOpen.svelte';
	import BookOpen from '$lib/components/icons/BookOpen.svelte';
	import UserMenu from './Sidebar/UserMenu.svelte';
	import ChatItem from './Sidebar/ChatItem.svelte';
	import Spinner from '../common/Spinner.svelte';
	import Loader from '../common/Loader.svelte';
	import Folder from '../common/Folder.svelte';
	import Tooltip from '../common/Tooltip.svelte';
	import Folders from './Sidebar/Folders.svelte';
	import PencilSquare from '../icons/PencilSquare.svelte';
	import Search from '../icons/Search.svelte';
	import SearchModal from './SearchModal.svelte';
	import FolderModal from './Sidebar/Folders/FolderModal.svelte';
	import Sidebar from '../icons/Sidebar.svelte';
	import { slide } from 'svelte/transition';
	import HotkeyHint from '../common/HotkeyHint.svelte';
	import { ArrowUp, LocateFixed } from 'lucide-svelte';

	export let chatRoute = false;

	let mounted = false;
	let desktopPreference: string | null;
	const syncSidebarVisibility = (inChat: boolean, compact: boolean) => {
		const preference = compact ? null : inChat ? 'chatSidebarOpen' : 'sidebar';
		if (preference === desktopPreference) return;
		desktopPreference = preference;
		showSidebar.set(preference !== null && localStorage.getItem(preference) !== 'false');
	};
	$: if (mounted) syncSidebarVisibility(chatRoute, $mobile);

	let scrollTop = 0;

	let navElement;
	let shiftKey = false;

	let selectedChatId = null;
	let activityNow = Date.now();
	let locatedChat: ChatLocation | null = null;
	let locatingChat = false;
	let locationRequest: AbortController | null = null;
	let historyElement: HTMLDivElement;
	let chatListElement: HTMLDivElement;
	let pinnedListElement: HTMLDivElement;
	let showChats = true;
	let showPinned = true;
	let pausePagination = false;
	let historyHeight = 0;
	let historyTouchY = 0;
	$: selectedChatId = $chatId || null;
	$: if (locatedChat && (locatedChat.id !== $chatId || $pendingChatActions.has(locatedChat.id) || $confirmedChatDeletions.has(locatedChat.id))) locatedChat = null;
	$: hiddenChatIds = new Set([...$pendingChatActions, ...$confirmedChatDeletions]);
	$: visibleChats = withChatRecency(withLocatedChat($chats ?? [], locatedChat && inChatList(locatedChat) ? locatedChat : null).filter(chat => !hiddenChatIds.has(chat.id)), $chatUpdatedAtUpdates, activityNow);
	$: visiblePinnedChats = withChatRecency(withLocatedChat($pinnedChats, locatedChat?.pinned && !locatedChat.archived ? locatedChat : null).filter(chat => !hiddenChatIds.has(chat.id)), $chatUpdatedAtUpdates, activityNow);

	// Pagination variables
	let chatListLoading = false;
	let allChatsLoaded = false;
	let removedChatIds = new Set<string>();
	$: locatedBeyond = isLocatedPastLoaded($chats ?? [], visibleChats, locatedChat?.id, allChatsLoaded);

	let showCreateFolderModal = false;
	const openCreateFolderModal = () => {
		if ($config?.features?.enable_folders &&
			($user?.role === 'admin' || ($user?.permissions?.features?.folders ?? true))) {
			showCreateFolderModal = true;
		}
	};

	let showFolders = false;

	let folders: Record<string, FolderNode & { chat_count?: number; new?: boolean }> = {};
	let folderRegistry: Record<
		string,
		{
			setFolderItems?: () => unknown;
			upsertChat?: (chat: unknown) => unknown;
			removeChat?: (id: string) => void;
			removeChats?: (ids: ReadonlySet<string>) => number;
			hasChat?: (id: string) => boolean;
			reveal?: () => unknown;
		}
	> = {};
	let wanghSidebarRefresh: Promise<void> = Promise.resolve();

	let newFolderId = null;
	const CHAT_LIST_FRESH_MS = 60_000;
	let chatListLoadedAt = 0;
	let folderLoadGeneration = 0;
	let folderMoveRevision = 0;
	const confirmedFolderMoves = new Map<string, { revision: number; chat: ChatLocation }>();
	const inChatList = (chat: ChatLocation) => !chat.pinned && !chat.archived;
	const inPinnedList = (chat: ChatLocation) => chat.pinned && !chat.archived;
	const withConfirmedFolderMoves = (items: ChatLocation[], revision: number, includes: (chat: ChatLocation) => boolean) => {
		for (const move of confirmedFolderMoves.values()) {
			if (move.revision <= revision) continue;
			items = withLocatedChat(items.filter(chat => chat.id !== move.chat.id), includes(move.chat) ? move.chat : null);
		}
		return items;
	};

	const initFolders = async () => {
		if ($config?.features?.enable_folders === false) {
			return;
		}

		const generation = ++folderLoadGeneration;
		const request = chatListRequest();
		const folderList = await getFolders(request.token).catch(() => null);
		if (!folderList || generation !== folderLoadGeneration || !request.isCurrent()) return;
		_folders.set(folderList.sort((a, b) => b.updated_at - a.updated_at));

		folders = {};

		// First pass: Initialize all folder entries
		for (const folder of folderList) {
			// Ensure folder is added to folders with its data
			folders[folder.id] = { ...(folders[folder.id] || {}), ...folder };

			if (newFolderId && folder.id === newFolderId) {
				folders[folder.id].new = true;
				newFolderId = null;
			}
		}
	};

	const createFolder = async ({ name, meta, data, parent_id }) => {
		name = name?.trim();
		if (!name) {
			toast.error($i18n.t('Folder name cannot be empty.'));
			return false;
		}

		// Check for duplicate names in the same parent
		const siblings = Object.values(folders).filter((folder) => folder.parent_id === parent_id);
		if (siblings.find((folder) => folder.name.toLowerCase() === name.toLowerCase())) {
			// If a folder with the same name already exists, append a number to the name
			let i = 1;
			while (
				siblings.find((folder) => folder.name.toLowerCase() === `${name} ${i}`.toLowerCase())
			) {
				i++;
			}

			name = `${name} ${i}`;
		}

		const res = await createNewFolder(localStorage.token, {
			name,
			meta,
			data,
			parent_id
		}).catch((error) => {
			toast.error(`${error}`);
			return null;
		});

		if (res) {
			await initFolders();
			showFolders = true;
			const folder = folders[res.id] ?? res;
			selectedFolder.set(folder);
			const unhandled = window.dispatchEvent(new CustomEvent('wangh:folder-selected', {
				detail: { folderId: folder.id, folder }, cancelable: true
			}));
			if (unhandled && window.location.pathname !== '/') await goto('/');
			if ($mobile) showSidebar.set(false);
			return true;
		}
		return false;
	};

	const initChatList = async () => {
		chatListLoadedAt = Date.now();
		locatedChat = null;
		pausePagination = false;
		removedChatIds = new Set();
		// Reset pagination variables
		console.log('initChatList');
		currentChatPage.set(1);
		allChatsLoaded = false;
		scrollPaginationEnabled.set(false);

		const request = chatListRequest();
		initFolders();
		await Promise.all([
			(async () => {
				console.log('Init tags');
				const _tags = await getAllTags(request.token);
				if (request.areTagsCurrent()) tags.set(_tags);
			})(),
			(async () => {
				console.log('Init pinned chats');
				const revision = folderMoveRevision;
				const _pinnedChats = await getPinnedChatList(request.token);
				if (request.isCurrent()) pinnedChats.set(request.filter(withConfirmedFolderMoves(_pinnedChats.filter(chat => !removedChatIds.has(chat.id)), revision, inPinnedList)));
			})(),
			(async () => {
				console.log('Init chat list');
				const revision = folderMoveRevision;
				const _chats = await getChatList(request.token, $currentChatPage);
				if (request.isCurrent()) chats.set(request.filter(withConfirmedFolderMoves(_chats.filter(chat => !removedChatIds.has(chat.id)), revision, inChatList)));
			})()
		]);

		// Enable pagination
		if (request.isCurrent()) scrollPaginationEnabled.set(true);
	};

	const loadMoreChats = async () => {
		chatListLoading = true;
		const request = chatListRequest();
		// Deletions shift page offsets; overlap the last partial page before appending.
		const nextPage = Math.floor(($chats?.length ?? 0) / 60) + 1;
		try {
			const newChatList = await getChatList(request.token, nextPage);
			if (!request.isCurrent()) return;
			const existingIds = new Set(($chats ?? []).map(chat => chat.id));
			chats.update(list => [...(list ?? []), ...request.filter(newChatList).filter(chat =>
				!existingIds.has(chat.id) && !removedChatIds.has(chat.id))]);
			currentChatPage.set(nextPage);
			allChatsLoaded = newChatList.length < 60;
		} catch (error) {
			toast.error(`${error}`);
		} finally {
			chatListLoading = false;
		}
	};

	const locateCurrentChat = async () => {
		const id = $chatId;
		const owner = $user?.id;
		if (!id || locatingChat || hiddenChatIds.has(id)) return;
		const controller = new AbortController();
		locationRequest = controller;
		locatingChat = true;
		const stillCurrent = () => !controller.signal.aborted && $chatId === id && $user?.id === owner;
		try {
			const location = await getChatLocation(localStorage.token, id, controller.signal);
			if (!stillCurrent()) return;
			showSearch.set(false);
			showSidebar.set(true);
			locatedChat = location;
			pausePagination = inChatList(location) && !($chats ?? []).some(chat => chat.id === id);
			const pinned = inPinnedList(location);
			if (pinned) showPinned = true;
			else showChats = true;
			await tick();
			const opening = historyElement.getAnimations({ subtree: true }).filter(animation =>
				animation.effect?.getTiming().iterations !== Infinity);
			await Promise.allSettled(opening.map(animation => animation.finished));
			if (!stillCurrent()) return;
			const listElement = pinned ? pinnedListElement : chatListElement;
			const row = listElement.querySelector<HTMLElement>(`[data-chat-id="${CSS.escape(id)}"]`);
			if (!row) throw new Error('Sidebar entry unavailable');
			const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
			row.scrollIntoView({ block: 'center', behavior: reduceMotion ? 'instant' : 'smooth' });
			row.querySelector<HTMLElement>('a')?.focus({ preventScroll: true });
			if (!reduceMotion) row.animate([
				{ outline: '2px solid rgba(59, 130, 246, 0.65)', borderRadius: '8px' },
				{ outline: '2px solid transparent', borderRadius: '8px' }
			], { duration: 1000, easing: 'ease-out' });
		} catch {
			if (stillCurrent()) toast.error($i18n.t('Could not locate the current conversation'));
		} finally {
			if (locationRequest === controller) {
				locationRequest = null;
				locatingChat = false;
			}
		}
	};

	const scrollToLatest = () => {
		if (locatedBeyond) locatedChat = null;
		const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
		historyElement?.scrollTo({ top: 0, behavior: reduceMotion ? 'instant' : 'smooth' });
	};

	const newChatStartedHandler = (event: Event) => {
		if (!(event as CustomEvent<{ deletedChatId?: string } | null>).detail?.deletedChatId) scrollToLatest();
	};

	const chatRemovedHandler = (event: Event) => {
		const { chatIds, all } = (event as CustomEvent<ChatRemoval>).detail;
		const ids = new Set(chatIds);
		for (const id of ids) {
			confirmedFolderMoves.delete(id);
			removedChatIds.add(id);
		}
		if (locatedChat && ids.has(locatedChat.id)) {
			locatedChat = null;
			locationRequest?.abort();
			pausePagination = false;
		}
		if (all) {
			allChatsLoaded = false;
			void initFolders();
		}
		for (const [folderId, folder] of Object.entries(folderRegistry)) {
			const removed = folder.removeChats?.(ids) ?? 0;
			if (removed && folders[folderId]?.chat_count > 0) {
				folders[folderId].chat_count = Math.max(0, folders[folderId].chat_count - removed);
			}
		}
		folders = { ...folders };
		if (ids.has(selectedChatId)) selectedChatId = null;
	};

	const chatFolderMovedHandler = async (event: Event) => {
		const moved = (event as CustomEvent<{ chat?: ChatFolderMoveResponse }>).detail?.chat;
		if (!moved?.id || $confirmedChatDeletions.has(moved.id)) return;
		const chat: ChatLocation = {
			id: moved.id, title: moved.title, created_at: moved.created_at, updated_at: moved.updated_at,
			folder_id: moved.folder_id, pinned: moved.pinned, archived: moved.archived
		};
		const revision = ++folderMoveRevision;
		confirmedFolderMoves.set(chat.id, { revision, chat });
		// Keep the sidebar's "folders with conversations" view current without a reload.
		const previousFolderId = locatedChat?.id === chat.id ? locatedChat.folder_id
			: Object.keys(folderRegistry).find(id => folderRegistry[id]?.hasChat?.(chat.id));
		if (previousFolderId && folders[previousFolderId]) folders[previousFolderId].chat_count = Math.max(0, (folders[previousFolderId].chat_count ?? 1) - 1);
		if (chat.folder_id && folders[chat.folder_id] && !chat.pinned && !chat.archived) folders[chat.folder_id].chat_count = (folders[chat.folder_id].chat_count ?? 0) + 1;
		const inChats = inChatList(chat);
		if (inChats) removedChatIds.delete(chat.id);
		else removedChatIds.add(chat.id);
		chats.update(list => withLocatedChat((list ?? []).filter(item => item.id !== chat.id), inChats ? chat : null));
		pinnedChats.update(list => withLocatedChat(list.filter(item => item.id !== chat.id), inPinnedList(chat) ? chat : null));
		if (locatedChat?.id === chat.id) locatedChat = { ...locatedChat, ...chat };
		for (const [id, folder] of Object.entries(folderRegistry)) {
			if (id !== chat.folder_id) folder.removeChat?.(chat.id);
		}
		if (chat.folder_id && !chat.pinned && !chat.archived) {
			showFolders = true;
			await tick();
			if (confirmedFolderMoves.get(chat.id)?.revision === revision) {
				folderRegistry[chat.folder_id]?.upsertChat?.(chat);
			}
		}
	};

	const wanghSidebarRefreshHandler = (event: Event) => {
		const detail = (event as CustomEvent<{ folderId?: unknown }>).detail;
		const folderId = typeof detail?.folderId === 'string' ? detail.folderId : null;
		if (!folderId) return;
		wanghSidebarRefresh = wanghSidebarRefresh.then(async () => {
			if (!folders[folderId]) await initFolders();
			// A new conversation saved in this folder makes it a folder with conversations.
			if (folders[folderId] && !(folders[folderId].chat_count > 0)) folders[folderId].chat_count = 1;
			showFolders = true;
			await tick();
			await folderRegistry[folderId]?.reveal?.();
		}).catch(error => console.error('Could not refresh folder', error));
	};

	const importChatHandler = async (items, pinned = false, folderId = null) => {
		console.log('importChatHandler', items, pinned, folderId);
		for (const item of items) {
			console.log(item);
			if (item.chat) {
				await importChats(localStorage.token, [
					{
						chat: item.chat,
						meta: item?.meta ?? {},
						pinned: pinned,
						folder_id: folderId,
						created_at: item?.created_at ?? null,
						updated_at: item?.updated_at ?? null
					}
				]);
			}
		}

		initChatList();
	};

	const inputFilesHandler = async (files) => {
		console.log(files);

		for (const file of files) {
			const reader = new FileReader();
			reader.onload = async () => {
				const content = reader.result;
				if (typeof content !== 'string') {
					toast.error($i18n.t(`Invalid file format.`));
					return;
				}

				try {
					const chatItems = JSON.parse(content);
					importChatHandler(chatItems);
				} catch {
					toast.error($i18n.t(`Invalid file format.`));
				}
			};

			reader.readAsText(file);
		}
	};

	const tagEventHandler = async (type, tagName, chatId) => {
		console.log(type, tagName, chatId);
		if (type === 'delete') {
			initChatList();
		} else if (type === 'add') {
			initChatList();
		}
	};

	const onDragOver = (e) => {
		e.preventDefault();
	};

	const onDrop = (e) => {
		e.preventDefault();

		if (e.dataTransfer?.files) {
			const inputFiles = Array.from(e.dataTransfer?.files);

			if (inputFiles && inputFiles.length > 0) {
				inputFilesHandler(inputFiles);
			}
		}
	};

	let touchstart;
	let touchend;

	function checkDirection() {
		const screenWidth = window.innerWidth;
		const swipeDistance = Math.abs(touchend.screenX - touchstart.screenX);
		if (touchstart.clientX < 40 && swipeDistance >= screenWidth / 8) {
			if (touchend.screenX < touchstart.screenX) {
				showSidebar.set(false);
			}
			if (touchend.screenX > touchstart.screenX) {
				showSidebar.set(true);
			}
		}
	}

	const onTouchStart = (e) => {
		touchstart = e.changedTouches[0];
		console.log(touchstart.clientX);
	};

	const onTouchEnd = (e) => {
		touchend = e.changedTouches[0];
		checkDirection();
	};

	const onKeyDown = (e) => {
		if (e.key === 'Escape') resizeEndHandler();
		if (e.key === 'Shift') {
			shiftKey = true;
		}
	};

	const onKeyUp = (e) => {
		if (e.key === 'Shift') {
			shiftKey = false;
		}
	};

	const onBlur = () => {
		resizeEndHandler();
		shiftKey = false;
		selectedChatId = null;
	};

	const MIN_WIDTH = 220;
	let resizePointerId: number | null = null;
	let resizeHandle: HTMLButtonElement | null = null;
	let resizeFrame = 0;
	let startWidth = 0;
	let startClientX = 0;
	let latestClientX = 0;
	let resizedWidth = 0;
	let maxSidebarWidth = 0;

	const resizeStartHandler = (e: PointerEvent) => {
		if ($mobile || e.button !== 0 || !e.isPrimary || resizePointerId !== null) return;
		e.preventDefault();
		resizeHandle = e.currentTarget as HTMLButtonElement;
		resizePointerId = e.pointerId;
		resizeHandle.setPointerCapture(e.pointerId);
		startClientX = e.clientX;
		latestClientX = e.clientX;
		startWidth = navElement.getBoundingClientRect().width;
		resizedWidth = startWidth;
		maxSidebarWidth = Math.max(MIN_WIDTH, document.documentElement.clientWidth / 2);
		document.documentElement.setAttribute('data-sidebar-resizing', '');
	};

	const applySidebarResize = () => {
		resizeFrame = 0;
		const width = Math.round(Math.min(maxSidebarWidth, Math.max(MIN_WIDTH, startWidth + latestClientX - startClientX)));
		if (width === resizedWidth) return;
		resizedWidth = width;
		document.documentElement.style.setProperty('--sidebar-width', `${width}px`);
	};

	const resizeEndHandler = () => {
		if (resizePointerId === null) return;
		cancelAnimationFrame(resizeFrame);
		applySidebarResize();
		const pointerId = resizePointerId;
		resizePointerId = null;
		if (resizeHandle?.hasPointerCapture(pointerId)) resizeHandle.releasePointerCapture(pointerId);
		resizeHandle = null;
		document.documentElement.removeAttribute('data-sidebar-resizing');
		sidebarWidth.set(resizedWidth);
		localStorage.setItem('sidebarWidth', String(resizedWidth));
	};

	const resizeMoveHandler = (e: PointerEvent) => {
		if (resizePointerId !== e.pointerId) return;
		if ((e.buttons & 1) === 0) {
			resizeEndHandler();
			return;
		}
		latestClientX = e.clientX;
		if (resizeFrame === 0) resizeFrame = requestAnimationFrame(applySidebarResize);
	};

	onMount(() => {
		const activityClock = setInterval(() => { if (!document.hidden) activityNow = Date.now(); }, 60_000);
		const width = Number(localStorage.getItem('sidebarWidth'));
		if (Number.isFinite(width) && width >= MIN_WIDTH) {
			sidebarWidth.set(Math.min(width, Math.max(MIN_WIDTH, document.documentElement.clientWidth / 2)));
		}

		const unsubscribeWidth = sidebarWidth.subscribe((w) => {
			document.documentElement.style.setProperty('--sidebar-width', `${w}px`);
		});

		mounted = true;
		syncSidebarVisibility(chatRoute, $mobile);
		const unsubscribers = [
			showSidebar.subscribe(async (value) => {
				if (desktopPreference !== null) localStorage.setItem(desktopPreference, String(value));

				// nav element is not available on the first render
				const navElement = document.getElementsByTagName('nav')[0];

				if (navElement) {
					if ($mobile) {
						if (!value) {
							navElement.style['-webkit-app-region'] = 'drag';
						} else {
							navElement.style['-webkit-app-region'] = 'no-drag';
						}
					} else {
						navElement.style['-webkit-app-region'] = 'drag';
					}
				}

				if (value) {
					// Reopening keeps the loaded pages and scroll position; socket
					// events keep the list current. Reload only when it is stale.
					if ($chats === null || Date.now() - chatListLoadedAt > CHAT_LIST_FRESH_MS) {
						await initChatList();
					}

					const allChatIds = [...($chats ?? []).map((c) => c.id), ...$pinnedChats.map((c) => c.id)];
					reconcileChatStates(allChatIds);
				}
			})
		];

		window.addEventListener('keydown', onKeyDown);
		window.addEventListener('keyup', onKeyUp);

		window.addEventListener('touchstart', onTouchStart);
		window.addEventListener('touchend', onTouchEnd);

		window.addEventListener('blur', onBlur);
		window.addEventListener('wangh:sidebar-refresh', wanghSidebarRefreshHandler);
		window.addEventListener('wangh:folders-changed', initFolders);
		window.addEventListener('wangh:create-folder', openCreateFolderModal);
		window.addEventListener('wangh:chat-removed', chatRemovedHandler);
		window.addEventListener('wangh:new-chat', newChatStartedHandler);
		const stopChatDeletionSync = listenForChatDeletions($i18n.t.bind($i18n));
		window.addEventListener(CHAT_FOLDER_MOVED_EVENT, chatFolderMovedHandler);

		const dropZone = document.getElementById('sidebar');
		if (dropZone) {
			dropZone.addEventListener('dragover', onDragOver);
			dropZone.addEventListener('drop', onDrop);
		}

		const unregisterFolderRefreshHandler = registerFolderRefreshHandler((folderId, chat) => {
			if (folderId) {
				if (chat) {
					return folderRegistry[folderId]?.upsertChat?.(chat);
				}

				return folderRegistry[folderId]?.setFolderItems?.();
			}

			return Promise.all(Object.values(folderRegistry).map((folder) => folder?.setFolderItems?.()));
		});

		return () => {
			locationRequest?.abort();
			clearInterval(activityClock);
			resizeEndHandler();
			unsubscribeWidth();
			unsubscribers.forEach((unsubscriber) => unsubscriber());

			window.removeEventListener('keydown', onKeyDown);
			window.removeEventListener('keyup', onKeyUp);

			window.removeEventListener('touchstart', onTouchStart);
			window.removeEventListener('touchend', onTouchEnd);

			window.removeEventListener('blur', onBlur);
			window.removeEventListener('wangh:sidebar-refresh', wanghSidebarRefreshHandler);
			window.removeEventListener('wangh:folders-changed', initFolders);
			window.removeEventListener('wangh:create-folder', openCreateFolderModal);
			window.removeEventListener('wangh:chat-removed', chatRemovedHandler);
			window.removeEventListener('wangh:new-chat', newChatStartedHandler);
			stopChatDeletionSync();
			window.removeEventListener(CHAT_FOLDER_MOVED_EVENT, chatFolderMovedHandler);

			if (dropZone) {
				dropZone.removeEventListener('dragover', onDragOver);
				dropZone.removeEventListener('drop', onDrop);
			}

			unregisterFolderRefreshHandler();
		};
	});

	const newChatHandler = (event?: MouseEvent) => {
		event?.preventDefault();
		const handledByResidentChat = !window.dispatchEvent(
			new Event('wangh:new-chat', { cancelable: true })
		);
		selectedChatId = null;
		if (!handledByResidentChat) {
			selectedFolder.set(null);
			if (window.location.pathname !== '/') void goto('/');
		}

		setTimeout(() => {
			if ($mobile) {
				showSidebar.set(false);
			}
		}, 0);
	};

</script>

<ArchivedChatsModal
	bind:show={$showArchivedChats}
	onUpdate={async () => {
		await initChatList();
	}}
/>
<FolderModal
	bind:show={showCreateFolderModal}
	onSubmit={createFolder}
/>

<!-- svelte-ignore a11y-no-static-element-interactions -->

{#if $showSidebar}
	<div
		class=" {$isApp
			? ' ml-[4.5rem] md:ml-0'
			: ''} fixed md:hidden z-40 top-0 right-0 left-0 bottom-0 bg-black/60 w-full min-h-screen h-screen flex justify-center overflow-hidden overscroll-contain"
		on:mousedown={() => {
			showSidebar.set(!$showSidebar);
		}}
	></div>
{/if}

<SearchModal
	bind:show={$showSearch}
	onClose={() => {
		if ($mobile) {
			showSidebar.set(false);
		}
	}}
/>

<button
	id="sidebar-new-chat-button"
	class="hidden"
	type="button"
	aria-label="New Chat"
	on:click={() => {
		newChatHandler();
	}}
></button>

<svelte:window
	on:pointermove={(e) => {
		shiftKey = e.shiftKey;
	}}
/>

{#if !$mobile && !$showSidebar}
	<div
		class=" pt-[7px] pb-2 px-2 flex flex-col justify-between text-black dark:text-white hover:bg-gray-50/30 dark:hover:bg-gray-950/30 h-full z-10 transition-all border-e-[0.5px] border-gray-50 dark:border-gray-850/30"
		id="sidebar"
	>
		<button
			class="flex flex-col flex-1 cursor-pointer"
			on:click={async () => {
				showSidebar.set(!$showSidebar);
			}}
		>
			<div class="pb-1.5">
				<Tooltip
					content={$showSidebar ? $i18n.t('Close Sidebar') : $i18n.t('Open Sidebar')}
					placement="right"
				>
					<button
						class="flex rounded-xl hover:bg-gray-100 dark:hover:bg-gray-850 transition group cursor-pointer"
						aria-label={$showSidebar ? $i18n.t('Close Sidebar') : $i18n.t('Open Sidebar')}
					>
						<div class=" self-center flex items-center justify-center size-9">
							<img
								src="{WEBUI_BASE_URL}/static/favicon.png"
								class="sidebar-new-chat-icon size-6 rounded-full group-hover:hidden"
								alt=""
							/>

							<Sidebar className="size-5 hidden group-hover:flex" />
						</div>
					</button>
				</Tooltip>
			</div>

			<div class="-mt-[0.5px]">
				<div class="">
					<Tooltip content={$i18n.t('New Chat')} placement="right">
						<button
							type="button"
							class=" cursor-pointer flex rounded-xl hover:bg-gray-100 dark:hover:bg-gray-850 transition group"
							draggable="false"
							on:click={newChatHandler}
							aria-label={$i18n.t('New Chat')}
						>
							<div class=" self-center flex items-center justify-center size-9">
								<PencilSquare className="size-4.5" />
							</div>
						</button>
					</Tooltip>
				</div>

				<div>
					<Tooltip content={$i18n.t('Search')} placement="right">
						<button
							class=" cursor-pointer flex rounded-xl hover:bg-gray-100 dark:hover:bg-gray-850 transition group"
							on:click={(e) => {
								e.stopImmediatePropagation();
								e.preventDefault();

								showSearch.set(true);
							}}
							draggable="false"
							aria-label={$i18n.t('Search')}
						>
							<div class=" self-center flex items-center justify-center size-9">
								<Search className="size-4.5" />
							</div>
						</button>
					</Tooltip>
				</div>
				<div>
					<Tooltip content={$i18n.t('Skill Market')} placement="right">
						<button type="button" class="flex rounded-lg hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Skill Market')} on:pointerenter={preloadSkillMarket} on:focus={preloadSkillMarket} on:click|stopPropagation={() => showSkillMarket.set(true)}>
							<span class="flex size-9 items-center justify-center"><Grid className="size-4.5" /></span>
						</button>
					</Tooltip>
					<Tooltip content={$i18n.t('Workspace')} placement="right">
						<a href="/workspace" class="flex rounded-lg hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Workspace')}><span class="flex size-9 items-center justify-center"><FolderOpen className="size-4.5" /></span></a>
					</Tooltip>
					{#if $config?.features?.enable_library && $config?.features?.library_visible !== false}
						<Tooltip content={$i18n.t('Library')} placement="right"><a href="/library" class="flex rounded-lg hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Library')}><span class="flex size-9 items-center justify-center"><BookOpen className="size-4.5" strokeWidth="1.5" /></span></a></Tooltip>
					{/if}
				</div>
			</div>
		</button>

		<div>
			<div>
				<div class=" py-2 flex justify-center items-center">
					{#if $user !== undefined && $user !== null}
						<UserMenu
							role={$user?.role}
							profile={$config?.features?.enable_user_status ?? true}
							showActiveUsers={false}
							on:show={(e) => {
								if (e.detail === 'archived-chat') {
									showArchivedChats.set(true);
								}
							}}
						>
							<div
								class=" cursor-pointer flex rounded-xl hover:bg-gray-100 dark:hover:bg-gray-850 transition group"
							>
								<div class="self-center relative">
									<img
										src={`${WEBUI_API_BASE_URL}/users/${$user?.id}/profile/image`}
										class=" size-7 object-cover rounded-full"
										alt={$i18n.t('Open User Profile Menu')}
										aria-label={$i18n.t('Open User Profile Menu')}
									/>
								</div>
							</div>
						</UserMenu>
					{/if}
				</div>
			</div>
		</div>
	</div>
{/if}

<!-- {$i18n.t('New Folder')} -->
<!-- {$i18n.t('Pinned')} -->

{#if $showSidebar}
	<div
		bind:this={navElement}
		id="sidebar"
		class="h-screen max-h-[100dvh] min-h-screen select-none {$showSidebar
			? `${$mobile ? 'bg-gray-50 dark:bg-gray-950 z-50' : 'bg-gray-50/70 dark:bg-gray-950/70 z-40'}`
			: ' bg-transparent z-0 '} {$isApp
			? `ml-[4.5rem] md:ml-0 `
			: ' transition-all duration-300 '} shrink-0 text-gray-900 dark:text-gray-200 text-sm fixed top-0 left-0 overflow-x-hidden
        "
		transition:slide={{ duration: 250, axis: 'x' }}
		data-state={$showSidebar}
	>
		<div
			class=" my-auto flex flex-col justify-between h-screen max-h-[100dvh] w-[var(--sidebar-width)] overflow-x-hidden scrollbar-hidden z-50 {$showSidebar
				? ''
				: 'invisible'}"
		>
			<div
				class="sidebar-header shrink-0 px-[0.5625rem] pt-2 pb-1.5 flex justify-between space-x-1 text-gray-600 dark:text-gray-400 sticky top-0 z-10 -mb-3"
			>
				<a
					class="flex items-center rounded-xl size-8.5 h-full justify-center hover:bg-gray-100/50 dark:hover:bg-gray-850/50 transition no-drag-region"
					href="/"
					draggable="false"
					on:click={newChatHandler}
				>
					<img
						crossorigin="anonymous"
						src="{WEBUI_BASE_URL}/static/favicon.png"
						class="sidebar-new-chat-icon size-6 rounded-full dark:hidden"
						alt=""
					/>
					<img
						crossorigin="anonymous"
						src="{WEBUI_BASE_URL}/static/favicon-dark.png"
						class="sidebar-new-chat-icon size-6 rounded-full hidden dark:block"
						alt=""
					/>
				</a>

				<a href="/" class="flex min-w-0 flex-1 px-1.5" on:click={newChatHandler}>
					<div
						id="sidebar-webui-name"
						class="truncate self-center font-medium text-gray-850 dark:text-white font-primary"
					>
						{$WEBUI_NAME}
					</div>
				</a>
				<Tooltip
					content={$showSidebar ? $i18n.t('Close Sidebar') : $i18n.t('Open Sidebar')}
					placement="bottom"
				>
					<button
						class="flex rounded-xl size-8.5 justify-center items-center hover:bg-gray-100/50 dark:hover:bg-gray-850/50 transition cursor-pointer"
						on:click={() => {
							showSidebar.set(!$showSidebar);
						}}
						aria-label={$showSidebar ? $i18n.t('Close Sidebar') : $i18n.t('Open Sidebar')}
					>
						<div class=" self-center p-1.5">
							<Sidebar />
						</div>
					</button>
				</Tooltip>

				<div
					class="{scrollTop > 0
						? 'visible'
						: 'invisible'} sidebar-bg-gradient-to-b bg-linear-to-b from-gray-50 dark:from-gray-950 to-transparent from-50% pointer-events-none absolute inset-0 -z-10 -mb-6"
				></div>
			</div>

			<div class="sidebar-actions shrink-0 pt-3 pb-1.5">
				<div class="px-[0.4375rem] flex justify-center text-gray-800 dark:text-gray-200">
					<button
						type="button"
						class="group min-w-0 grow flex items-center gap-3 rounded-2xl px-2.5 py-2 hover:bg-gray-100 dark:hover:bg-gray-900 transition outline-none"
						draggable="false"
						on:click={newChatHandler}
						aria-label={$i18n.t('New Chat')}
					>
						<div class="self-center shrink-0">
							<PencilSquare className=" size-4.5" strokeWidth="2" />
						</div>

						<div class="min-w-0 flex-1 text-start self-center translate-y-[0.5px]">
							<div class="truncate self-center text-sm font-primary">{$i18n.t('New Chat')}</div>
						</div>

						<HotkeyHint name="newChat" className="sidebar-action-shortcut shrink-0 whitespace-nowrap group-hover:visible group-focus-visible:visible invisible" />
					</button>
				</div>

				<div class="mx-[0.4375rem] relative flex items-center rounded-xl text-gray-800 hover:bg-gray-100 dark:text-gray-200 dark:hover:bg-gray-900 transition">
					<button
						id="sidebar-search-button"
						type="button"
						class="group min-w-0 w-full flex items-center gap-3 rounded-xl pl-2.5 pr-10 py-2 outline-none focus-visible:ring-2 focus-visible:ring-gray-400"
						on:click={() => {
							showSearch.set(true);
						}}
						draggable="false"
						aria-label={$i18n.t('Search')}
					>
						<div class="self-center shrink-0">
							<Search strokeWidth="2" className="size-4.5" />
						</div>

						<div class="min-w-0 flex-1 text-start self-center translate-y-[0.5px]">
							<div class="truncate self-center text-sm font-primary">{$i18n.t('Search')}</div>
						</div>
						<HotkeyHint name="search" className="sidebar-action-shortcut shrink-0 whitespace-nowrap group-hover:visible group-focus-visible:visible invisible" />
					</button>
					<div class="absolute z-10 right-1 self-center">
						<Tooltip content={$i18n.t('Locate current conversation')}>
							<button
								type="button"
								aria-label={$i18n.t('Locate current conversation')}
								aria-busy={locatingChat}
								class="flex size-7 items-center justify-center rounded-lg text-gray-500 hover:bg-gray-200/70 hover:text-gray-900 focus-visible:outline focus-visible:outline-2 disabled:pointer-events-none disabled:opacity-40 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-gray-100"
								disabled={!$chatId || locatingChat || $pendingChatActions.has($chatId)}
								on:click={locateCurrentChat}
							>
								{#if locatingChat}<Spinner className="size-4" />{:else}<LocateFixed size={16} strokeWidth={2} />{/if}
							</button>
						</Tooltip>
					</div>
				</div>
				<div class="px-[0.4375rem] flex justify-center text-gray-800 dark:text-gray-200">
					<button type="button" class="group grow flex items-center gap-3 rounded-2xl px-2.5 py-2 hover:bg-gray-100 dark:hover:bg-gray-900" aria-label={$i18n.t('Skill Market')} on:pointerenter={preloadSkillMarket} on:focus={preloadSkillMarket} on:click={() => showSkillMarket.set(true)}>
						<Grid className="size-4.5 shrink-0" />
						<span class="text-sm font-primary">{$i18n.t('Skill Market')}</span>
					</button>
				</div>
				<div class="px-[0.4375rem] flex justify-center text-gray-800 dark:text-gray-200">
					<a href="/workspace" class="grow flex items-center gap-3 rounded-2xl px-2.5 py-2 hover:bg-gray-100 dark:hover:bg-gray-900" aria-label={$i18n.t('Workspace')}><FolderOpen className="size-4.5 shrink-0" /><span class="text-sm font-primary">{$i18n.t('Workspace')}</span></a>
				</div>
				{#if $config?.features?.enable_library && $config?.features?.library_visible !== false}
					<div class="px-[0.4375rem] flex justify-center text-gray-800 dark:text-gray-200"><a href="/library" class="grow flex items-center gap-3 rounded-2xl px-2.5 py-2 hover:bg-gray-100 dark:hover:bg-gray-900" aria-label={$i18n.t('Library')}><BookOpen className="size-4.5 shrink-0" strokeWidth="1.5" /><span class="text-sm font-primary">{$i18n.t('Library')}</span></a></div>
				{/if}
			</div>

			<div class="flex min-h-0 flex-1 flex-col">
			<div
				data-sidebar-history
				bind:this={historyElement}
				bind:clientHeight={historyHeight}
				class="relative min-h-0 flex-1 overflow-y-auto scrollbar-hidden pb-3 [overflow-anchor:none]"
				on:wheel={(event) => {
					if (event.deltaY > 0) pausePagination = false;
				}}
				on:touchstart={(event) => (historyTouchY = event.touches[0].clientY)}
				on:touchmove={(event) => {
					if (event.touches[0].clientY < historyTouchY) pausePagination = false;
				}}
				on:keydown={(event) => {
					if (['ArrowDown', 'PageDown', 'End'].includes(event.key)) pausePagination = false;
				}}
				on:scroll={(e) => {
					scrollTop = e.currentTarget.scrollTop;
				}}
			>
				{#if visiblePinnedChats.length > 0}
					<Folder
						id="sidebar-pinned-chats"
						bind:open={showPinned}
						className="px-2 mt-2"
						chevron={true}
						on:import={(e) => {
							importChatHandler(e.detail, true);
						}}
						on:drop={async (e) => {
							const { type, id, item } = e.detail;

							if (type === 'chat') {
								let chat = await getChatById(localStorage.token, id).catch(() => null);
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
									]);
								}

								if (chat) {
									if (!chat.pinned) {
										await toggleChatPinnedStatusById(localStorage.token, chat.id);
									}

									initChatList();
								}
							}
						}}
						name={$i18n.t('Pinned')}
					>
						<div bind:this={pinnedListElement} class="flex flex-col text-gray-900 dark:text-gray-200">
							{#each visiblePinnedChats as chat, idx (`pinned-chat-${chat?.id ?? idx}`)}
								<ChatItem
									className=""
									id={chat.id}
									title={chat.title}
									createdAt={chat.created_at}
									updatedAt={chat.updated_at}
									now={activityNow}
									{shiftKey}
									selected={selectedChatId === chat.id}
									on:select={() => {
										selectedChatId = chat.id;
									}}
									on:unselect={() => {
										selectedChatId = null;
									}}
									on:change={async () => {
										initChatList();
									}}
									on:tag={(e) => {
										const { type, name } = e.detail;
										tagEventHandler(type, name, chat.id);
									}}
								/>
							{/each}
						</div>
					</Folder>
				{/if}

				{#if $config?.features?.enable_folders && ($user?.role === 'admin' || ($user?.permissions?.features?.folders ?? true))}
					<Folder
						id="sidebar-folders"
						bind:open={showFolders}
						className="px-2 mt-0.5"
						name={$i18n.t('Folders')}
						chevron={true}
						onAdd={() => {
							showCreateFolderModal = true;
						}}
						onAddLabel={$i18n.t('New Folder')}
					>
						<Folders
							bind:folderRegistry
							{folders}
							{locatedChat}
							{shiftKey}
							onDelete={() => {
								initChatList();
							}}
							on:update={() => {
								initChatList();
							}}
							on:import={(e) => {
								const { folderId, items } = e.detail;
								importChatHandler(items, false, folderId);
							}}
							on:change={async () => {
								initChatList();
							}}
						/>
					</Folder>
				{/if}

				<Folder
					id="sidebar-chats"
					bind:open={showChats}
					className="px-2 mt-0.5"
					name={$i18n.t('Chats')}
					chevron={true}
					on:import={(e) => {
						importChatHandler(e.detail);
					}}
					on:drop={async (e) => {
						const { type, id, item } = e.detail;

						if (type === 'chat') {
							let chat = await getChatById(localStorage.token, id).catch(() => null);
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
								]);
							}

							if (chat) {
								let moved = false;
								if (chat.folder_id) {
									const res = await updateChatFolderIdById(localStorage.token, chat.id, null).catch(
										(error) => {
											toast.error(`${error}`);
											return null;
										}
									);

									if (!res) return;
									moved = true;
								}

								if (!moved && chat.pinned) {
									await toggleChatPinnedStatusById(localStorage.token, chat.id);
								}

								if (!moved) initChatList();
							}
						}
					}}
				>
					<div bind:this={chatListElement} class="flex flex-col">
						{#if locatedChat?.archived}
							<div class="px-2.5 pb-1.5 pt-2 text-xs text-gray-500">{$i18n.t('Archived Chats')}</div>
							<ChatItem id={locatedChat.id} title={locatedChat.title} createdAt={locatedChat.created_at} updatedAt={locatedChat.updated_at} now={activityNow} {shiftKey} selected={true} on:change={initChatList} />
						{/if}
						<div class="pt-1.5">
							{#if $chats}
								{#each visibleChats as chat, idx (`chat-${chat?.id ?? idx}`)}
									{#if locatedBeyond && chat.id === locatedChat?.id}
										<hr class="mx-2.5 mt-3 border-dashed border-gray-200 dark:border-gray-800" />
									{/if}
									{#if idx === 0 || (idx > 0 && chat.time_range !== visibleChats[idx - 1].time_range)}
										<div
											class="w-full pl-2.5 text-xs text-gray-500 dark:text-gray-500 font-medium {idx ===
											0
												? ''
												: 'pt-5'} pb-1.5"
										>
											{$i18n.t(chat.time_range)}
											<!-- localisation keys for time_range to be recognized from the i18next parser (so they don't get automatically removed):
							{$i18n.t('Today')}
							{$i18n.t('Yesterday')}
							{$i18n.t('Previous 7 days')}
							{$i18n.t('Previous 30 days')}
							{$i18n.t('January')}
							{$i18n.t('February')}
							{$i18n.t('March')}
							{$i18n.t('April')}
							{$i18n.t('May')}
							{$i18n.t('June')}
							{$i18n.t('July')}
							{$i18n.t('August')}
							{$i18n.t('September')}
							{$i18n.t('October')}
							{$i18n.t('November')}
							{$i18n.t('December')}
							-->
										</div>
									{/if}

									<ChatItem
										className=""
										id={chat.id}
										title={chat.title}
										createdAt={chat.created_at}
										updatedAt={chat.updated_at}
										now={activityNow}
										{shiftKey}
										selected={selectedChatId === chat.id}
										on:select={() => {
											selectedChatId = chat.id;
										}}
										on:unselect={() => {
											selectedChatId = null;
										}}
										on:change={async () => {
											initChatList();
										}}
										on:tag={(e) => {
											const { type, name } = e.detail;
											tagEventHandler(type, name, chat.id);
										}}
									/>
								{/each}

								{#if $scrollPaginationEnabled && !allChatsLoaded && !pausePagination}
									<!-- A fresh observer after each page: the loader moves with the list and must be reached again. -->
									{#key $chats.length}
										<Loader
											on:visible={() => {
												if (!chatListLoading) {
													loadMoreChats();
												}
											}}
										>
											<div
												class="w-full flex justify-center py-1 text-xs animate-pulse items-center gap-2"
											>
												<Spinner className=" size-4" />
												<div class=" ">{$i18n.t('Loading...')}</div>
											</div>
										</Loader>
									{/key}
								{/if}
							{:else}
								<div
									class="w-full flex justify-center py-1 text-xs animate-pulse items-center gap-2"
								>
									<Spinner className=" size-4" />
									<div class=" ">{$i18n.t('Loading...')}</div>
								</div>
							{/if}
						</div>
					</div>
				</Folder>
			</div>
			</div>

			<div class="shrink-0 px-1.5 pt-1.5 pb-2 sticky bottom-0 z-10">
				<div
					class=" sidebar-bg-gradient-to-t bg-linear-to-t from-gray-50 dark:from-gray-950 to-transparent from-50% pointer-events-none absolute inset-0 -z-10 -mt-6"
				></div>
				<div class="flex min-w-0 items-center gap-1 font-primary">
					{#if $user !== undefined && $user !== null}
						<UserMenu
							role={$user?.role}
							profile={$config?.features?.enable_user_status ?? true}
							showActiveUsers={false}
							triggerClassName="min-w-0 flex-1 text-left"
							className="max-w-[calc(var(--sidebar-width)-1rem)]"
							on:show={(e) => {
								if (e.detail === 'archived-chat') {
									showArchivedChats.set(true);
								}
							}}
						>
							<div
								class=" flex items-center rounded-2xl py-2 px-1.5 w-full hover:bg-gray-100/50 dark:hover:bg-gray-900/50 transition"
							>
								<div class=" self-center mr-3 relative shrink-0">
									<img
										src={`${WEBUI_API_BASE_URL}/users/${$user?.id}/profile/image`}
										class=" size-7 object-cover rounded-full"
										alt={$i18n.t('Open User Profile Menu')}
										aria-label={$i18n.t('Open User Profile Menu')}
									/>
								</div>
								<div class=" min-w-0 truncate self-center font-medium" title={$user?.name}>{$user?.name}</div>
							</div>
						</UserMenu>
					{/if}
					{#if scrollTop > historyHeight || locatedBeyond}
						<Tooltip content={$i18n.t('Back to latest')} placement="top">
							<button
								type="button"
								aria-label={$i18n.t('Back to latest')}
								class="flex size-7 shrink-0 items-center justify-center rounded-full border border-gray-200 bg-white text-gray-600 hover:bg-gray-100 focus-visible:outline focus-visible:outline-2 dark:border-gray-800 dark:bg-gray-900 dark:text-gray-300 dark:hover:bg-gray-800"
								on:click={scrollToLatest}
							>
								<ArrowUp size={16} aria-hidden="true" />
							</button>
						</Tooltip>
					{/if}
				</div>
			</div>
		</div>
	</div>

	{#if !$mobile}
		<button
			class="sidebar-resizer"
			id="sidebar-resizer"
			on:pointerdown={resizeStartHandler}
			on:pointermove={resizeMoveHandler}
			on:pointerup={resizeEndHandler}
			on:pointercancel={resizeEndHandler}
			on:lostpointercapture={resizeEndHandler}
			type="button"
			aria-label={$i18n.t('Resize sidebar')}
		></button>
	{/if}
{/if}

<style>
	.sidebar-actions {
		container-type: inline-size;
	}

	@container (max-width: 14rem) {
		.sidebar-actions :global(.sidebar-action-shortcut) {
			display: none;
		}
	}

	.sidebar-resizer {
		position: fixed;
		inset-block: 0;
		left: calc(var(--sidebar-width) - 8px);
		z-index: 41;
		width: 16px;
		padding: 0;
		border: 0;
		outline: none;
		background: transparent;
		cursor: col-resize;
		touch-action: none;
		-webkit-app-region: no-drag;
	}
	.sidebar-resizer::after {
		content: '';
		position: absolute;
		inset-block: 0;
		left: 8px;
		width: 1px;
		background: transparent;
	}
	.sidebar-resizer:hover::after,
	.sidebar-resizer:focus-visible::after {
		background: #9ca3af;
	}
	:global(html[data-sidebar-resizing] body) {
		user-select: none;
		cursor: col-resize;
	}
	:global(html[data-sidebar-resizing] iframe) {
		pointer-events: none;
	}
	:global(html[data-sidebar-resizing] #sidebar),
	:global(html[data-sidebar-resizing] #chat-container) {
		transition: none;
	}
</style>
