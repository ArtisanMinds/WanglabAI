<script lang="ts">
	import { toast } from 'svelte-sonner';
	import { getContext, onDestroy, onMount, tick } from 'svelte';
	const i18n = getContext('i18n');

	import Modal from '$lib/components/common/Modal.svelte';
	import SearchInput from './Sidebar/SearchInput.svelte';
	import { getChatListBySearchText, type ChatSearchMetadata } from '$lib/apis/chats';
	import { getSearchSnippet, highlightSearchText, mergeSearchResults } from '$lib/utils/chatSearch';
	import Spinner from '../common/Spinner.svelte';
	import { chatId as currentChatId, chatTitleUpdates, mobile } from '$lib/stores';

	import dayjs from '$lib/dayjs';
	import localizedFormat from 'dayjs/plugin/localizedFormat';
	import calendar from 'dayjs/plugin/calendar';
	import Loader from '../common/Loader.svelte';
	dayjs.extend(calendar);
	dayjs.extend(localizedFormat);

	export let show = false;
	export let onClose = () => {};

	let query = '';
	let page = 1;

	let chatList = null;

	let chatListLoading = false;
	let allChatsLoaded = false;

	let searchDebounceTimeout: ReturnType<typeof setTimeout>;
	let searchGeneration = 0;
	let searchRequest: AbortController | null = null;
	let searchId: string | undefined;
	let listQuery = '';
	let partialResults = false;
	let searchFailed = false;
	let composing = false;
	let loadingMore = false;

	let selectedIdx = null;
	$: selectedChat = selectedIdx === null ? null : chatList?.[selectedIdx];
	let resultsContainer: HTMLDivElement;

	const cancelSearch = () => {
		searchGeneration += 1;
		clearTimeout(searchDebounceTimeout);
		searchRequest?.abort();
		searchRequest = null;
	};

	const replaceResults = (rows) => {
		// A fast local page and the complete native page may arrive in either order.
		const selectedId = chatList?.[selectedIdx ?? -1]?.id;
		chatList = rows.map(chat => ({
			...chat,
			snippetParts: chat.snippet ? highlightSearchText(getSearchSnippet(chat.snippet, listQuery), listQuery) : []
		}));
		const index = selectedId ? rows.findIndex(chat => chat.id === selectedId) : -1;
		selectedIdx = index >= 0 ? index : null;
	};

	const loadChats = async (searchText: string, nextPage: number, generation: number) => {
		const request = new AbortController();
		searchRequest = request;
		let completed = false;
		// Show inexpensive title/legacy hits while native indexes finish searching.
		if (searchText && nextPage === 1) {
			void getChatListBySearchText(localStorage.token, searchText, 1, {
				signal: request.signal, localOnly: true
			}).then(result => {
				if (completed || request.signal.aborted || generation !== searchGeneration || !show) return;
				replaceResults(mergeSearchResults([], result));
				listQuery = searchText;
			}).catch(() => { /* The full search below owns error reporting. */ });
		}
		try {
			let metadata: ChatSearchMetadata = { partial: false };
			const result = await getChatListBySearchText(localStorage.token, searchText, nextPage, {
				signal: request.signal, searchId: nextPage > 1 ? searchId : undefined,
				onMetadata: value => metadata = value
			});
			if (request.signal.aborted || generation !== searchGeneration || !show) return;
			if (metadata.reset) nextPage = 1;
			replaceResults(mergeSearchResults(nextPage === 1 ? [] : chatList, result));
			listQuery = searchText;
			searchId = metadata.searchId;
			partialResults = metadata.partial;
			searchFailed = false;
			page = nextPage;
			allChatsLoaded = metadata.hasMore === undefined ? result.length < 60 : !metadata.hasMore;
		} catch {
			if (request.signal.aborted || generation !== searchGeneration || !show) return;
			searchFailed = true;
			toast.error($i18n.t('Failed to search conversations'));
		} finally {
			completed = true;
			request.abort();
			if (generation === searchGeneration) {
				chatListLoading = false;
				loadingMore = false;
				searchRequest = null;
			}
		}
	};

	const searchHandler = () => {
		if (!show) return;
		cancelSearch();
		const generation = searchGeneration;
		page = 1;
		selectedIdx = null;
		chatList = [];
		listQuery = query.trim();
		if (resultsContainer) resultsContainer.scrollTop = 0;
		searchId = undefined;
		partialResults = false;
		searchFailed = false;
		chatListLoading = !composing;
		loadingMore = false;
		allChatsLoaded = false;
		if (composing) return;
		if (listQuery) {
			const searchText = listQuery;
			searchDebounceTimeout = setTimeout(() => loadChats(searchText, 1, generation), 180);
		} else {
			void loadChats('', 1, generation);
		}
	};

	const loadMoreChats = async () => {
		if (chatListLoading || allChatsLoaded || searchFailed) return;
		chatListLoading = true;
		loadingMore = true;
		await loadChats(listQuery, page + 1, searchGeneration);
	};

	$: if (show) {
		searchHandler();
	} else {
		cancelSearch();
		chatList = null;
		selectedIdx = null;
		chatListLoading = false;
		loadingMore = false;
	}

	const onKeyDown = async (e: KeyboardEvent) => {
		// Ignore keydown fired while confirming an IME composition (e.g. Japanese/Chinese/Korean)
		// so confirming the composition with Enter doesn't trigger search actions (#26172).
		if (e.isComposing || e.keyCode === 229) {
			return;
		}

		const searchOptions = document.getElementById('search-options-container');
		if (searchOptions || !show) {
			return;
		}

		if (e.code === 'Escape') {
			show = false;
			onClose();
		} else if (e.code === 'Enter') {
			const item = resultsContainer?.querySelector<HTMLAnchorElement>(`[data-arrow-selected="true"]`);
			if (item) {
				e.preventDefault();
				item.click();
			}

			return;
		} else if (e.code === 'ArrowDown') {
			e.preventDefault();
			if (!chatList?.length) return;
			const searchInput = document.getElementById('search-input');

			if (searchInput) {
				// check if focused on the search input
				if (document.activeElement === searchInput) {
					searchInput.blur();
					selectedIdx = 0;
					return;
				}
			}

			selectedIdx = Math.min((selectedIdx ?? -1) + 1, (chatList ?? []).length - 1);
		} else if (e.code === 'ArrowUp') {
			e.preventDefault();
			if (!chatList?.length) return;
			if (selectedIdx === 0) {
				const searchInput = document.getElementById('search-input');

				if (searchInput) {
					// check if focused on the search input
					if (document.activeElement !== searchInput) {
						searchInput.focus();
						selectedIdx = 0;
						return;
					}
				}
			}

			selectedIdx = Math.max(selectedIdx - 1, 0);
		} else {
			return;
		}

		await tick();
		const item = resultsContainer?.querySelector(`[data-arrow-selected="true"]`);
		item?.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'instant' });
	};

	onMount(() => {
		document.addEventListener('keydown', onKeyDown);
	});

	onDestroy(() => {
		cancelSearch();
		document.removeEventListener('keydown', onKeyDown);
	});
</script>

<Modal size="xl" bind:show>
	<div class="py-3 dark:text-gray-300 text-gray-700">
		<div class="px-4 pb-1.5">
			<SearchInput
				bind:value={query}
				searching={chatListLoading && !loadingMore}
				on:input={searchHandler}
				on:compositionstart={() => { composing = true; searchHandler(); }}
				on:compositionend={() => { composing = false; searchHandler(); }}
				placeholder={$i18n.t('Search')}
				showClearButton={true}
				onFocus={() => {
					selectedIdx = null;
				}}
			/>
		</div>
		{#if partialResults || searchFailed}
			<div class="px-5 pb-2 flex items-center gap-2 text-xs text-gray-500" role="status" aria-live="polite">
				<span>{partialResults ? $i18n.t('Search results are incomplete') : $i18n.t('Failed to search conversations')}</span>
				<button type="button" class="shrink-0 underline" on:click={searchHandler}>{$i18n.t('Retry')}</button>
			</div>
		{/if}

		<div class="flex h-[min(32rem,65dvh)] min-h-0 px-4 pb-1 md:h-[min(40rem,70dvh)]">
			<div
				bind:this={resultsContainer}
				class="flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto overscroll-contain scrollbar-hidden md:pr-3"
				aria-busy={chatListLoading}
			>
				{#if chatList}
					{#if chatList.length === 0 && !chatListLoading && !partialResults && !searchFailed}
						<div class="text-xs text-gray-500 dark:text-gray-400 text-center px-5 py-4">
							{$i18n.t('No results found')}
						</div>
					{/if}

					{#each chatList as chat, idx (chat.id)}
						{@const displayTitle = $chatTitleUpdates[chat.id] ?? chat.title ?? $i18n.t('New Chat')}
						{@const updatedAt = chat.updated_at ?? chat.created_at}
						{#if idx === 0 || (idx > 0 && chat.time_range !== chatList[idx - 1].time_range)}
							<div
								class="w-full text-xs text-gray-500 dark:text-gray-500 font-medium {idx === 0
									? ''
									: 'pt-4'} pb-1.5 px-[11px]"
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

						<a
							class="w-full flex flex-col items-stretch rounded-xl px-[11px] py-2 text-sm font-primary hover:bg-gray-100/80 dark:hover:bg-gray-950/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gray-400/50 {selectedIdx === idx || $currentChatId === chat.id
								? 'bg-gray-100/80 dark:bg-gray-950/60'
								: ''}"
							href="/c/{chat.id}"
							draggable="false"
							data-arrow-selected={selectedIdx === idx ? 'true' : undefined}
							aria-current={$currentChatId === chat.id ? 'page' : undefined}
							on:focus={() => { selectedIdx = idx; }}
							on:mousemove={() => {
								if (selectedIdx !== idx) selectedIdx = idx;
							}}
							on:click={() => {
								show = false;
								onClose();
							}}
						>
							<div class="flex min-w-0 items-center gap-3">
								<div dir="auto" class="min-w-0 flex-1 truncate text-start leading-5 text-gray-800 dark:text-gray-100" title={displayTitle}>
									{#each highlightSearchText(displayTitle, listQuery) as part}
										{#if part.highlight}<mark class="rounded bg-yellow-200/70 text-inherit dark:bg-yellow-500/30">{part.text}</mark>{:else}{part.text}{/if}
									{/each}
								</div>
								{#if updatedAt}
									<time
										class="shrink-0 text-[10px] font-normal leading-5 tabular-nums text-gray-400 dark:text-gray-500"
										datetime={dayjs(updatedAt * 1000).toISOString()}
										title={dayjs(updatedAt * 1000).format('LLL')}
									>
										{$i18n.t(
											dayjs(updatedAt * 1000).calendar(null, {
												sameDay: '[Today]',
												nextDay: '[Tomorrow]',
												nextWeek: 'dddd',
												lastDay: '[Yesterday]',
												lastWeek: 'L',
												sameElse: 'L'
											})
										)}
									</time>
								{/if}
							</div>
							{#if chat?.snippet}
								<div dir="auto" class="mt-0.5 line-clamp-2 break-words text-start text-xs font-normal leading-5 text-gray-500 dark:text-gray-400">
									{#each chat.snippetParts as part}
										{#if part.highlight}<mark class="rounded bg-yellow-200/70 text-inherit dark:bg-yellow-500/30">{part.text}</mark>{:else}{part.text}{/if}
									{/each}
								</div>
							{/if}
						</a>
					{/each}

					{#if !allChatsLoaded && !searchFailed && chatList.length > 0 && (!chatListLoading || loadingMore)}
						<Loader
							on:visible={(e) => {
								if (!chatListLoading) {
									loadMoreChats();
								}
							}}
						>
							<div class="w-full flex h-10 justify-center items-center" role="status" aria-label={loadingMore ? $i18n.t('Loading...') : undefined}>
								{#if loadingMore}<Spinner className="size-4" />{/if}
							</div>
						</Loader>
					{/if}
				{:else}
					<div class="w-full h-full flex justify-center items-center">
						<Spinner className="size-5" />
					</div>
				{/if}
			</div>
			<div
				id="chat-preview"
				class="hidden min-h-0 min-w-0 flex-1 flex-col overflow-hidden border-l border-gray-100/70 dark:border-gray-800/60 md:flex"
			>
				{#if selectedChat}
					<div class="w-full shrink-0 px-6 pt-5 pb-2">
						<a
							class="font-medium hover:underline"
							href={`/c/${selectedChat.id}`}
							on:click={() => {
								show = false;
								onClose();
							}}
						>
							{$chatTitleUpdates[selectedChat.id] ?? selectedChat.title ?? $i18n.t('New Chat')}
						</a>
					</div>
					{#if show && !$mobile}
						{#await import('$lib/components/chat/ConversationPreview.svelte')}
							<div class="flex justify-center p-5" role="status" aria-label={$i18n.t('Loading conversation')}><Spinner className="size-5" /></div>
						{:then preview}
							<svelte:component this={preview.default} chatId={selectedChat.id} chatTitle={$chatTitleUpdates[selectedChat.id] ?? selectedChat.title} />
						{:catch}
							<p class="p-5 text-sm text-gray-500" role="alert">{$i18n.t('Could not open conversation')}</p>
						{/await}
					{/if}
				{:else}
					<div
						class="w-full h-full flex justify-center items-center text-gray-500 dark:text-gray-400 text-sm"
					>
						{$i18n.t('Select a conversation to preview')}
					</div>
				{/if}
			</div>
		</div>
	</div>
</Modal>
