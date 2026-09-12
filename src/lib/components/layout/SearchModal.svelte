<script lang="ts">
	import { toast } from 'svelte-sonner';
	import { getContext, onDestroy, onMount, tick } from 'svelte';
	const i18n = getContext('i18n');

	import Modal from '$lib/components/common/Modal.svelte';
	import SearchInput from './Sidebar/SearchInput.svelte';
	import { getChatList, getChatListBySearchText } from '$lib/apis/chats';
	import Spinner from '../common/Spinner.svelte';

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

	let selectedIdx = null;
	$: selectedChat = selectedIdx === null ? null : chatList?.[selectedIdx];

	const cancelSearch = () => {
		searchGeneration += 1;
		clearTimeout(searchDebounceTimeout);
	};

	const loadChats = async (searchText: string, nextPage: number, generation: number) => {
		try {
			const result = searchText
				? await getChatListBySearchText(localStorage.token, searchText, nextPage)
				: await getChatList(localStorage.token, nextPage);
			if (generation !== searchGeneration || !show) return;
			chatList = nextPage === 1 ? result : [...chatList, ...result];
			page = nextPage;
			allChatsLoaded = result.length === 0;
		} catch {
			if (generation !== searchGeneration || !show) return;
			if (nextPage === 1) chatList = [];
			allChatsLoaded = true;
			toast.error($i18n.t('Failed to search conversations'));
		} finally {
			if (generation === searchGeneration) chatListLoading = false;
		}
	};

	const searchHandler = () => {
		if (!show) return;
		cancelSearch();
		const generation = searchGeneration;
		page = 1;
		selectedIdx = null;
		chatList = null;
		chatListLoading = true;
		allChatsLoaded = false;
		if (query) {
			const searchText = query;
			searchDebounceTimeout = setTimeout(() => loadChats(searchText, 1, generation), 250);
		} else {
			void loadChats('', 1, generation);
		}
	};

	const loadMoreChats = async () => {
		if (chatListLoading || allChatsLoaded) return;
		chatListLoading = true;
		await loadChats(query, page + 1, searchGeneration);
	};

	$: if (show) {
		searchHandler();
	} else {
		cancelSearch();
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
			const item = document.querySelector<HTMLAnchorElement>(`[data-arrow-selected="true"]`);
			if (item) {
				e.preventDefault();
				item.click();
			}

			return;
		} else if (e.code === 'ArrowDown') {
			e.preventDefault();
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
		const item = document.querySelector(`[data-arrow-selected="true"]`);
		item?.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' });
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
				on:input={searchHandler}
				placeholder={$i18n.t('Search')}
				showClearButton={true}
				onFocus={() => {
					selectedIdx = null;
				}}
			/>
		</div>

		<div class="flex px-4 pb-1">
			<div
				class="flex flex-col overflow-y-auto h-96 md:h-[40rem] max-h-full scrollbar-hidden w-full flex-1 pr-2"
			>
				{#if chatList}
					{#if chatList.length === 0}
						<div class="text-xs text-gray-500 dark:text-gray-400 text-center px-5 py-4">
							{$i18n.t('No results found')}
						</div>
					{/if}

					{#each chatList as chat, idx (chat.id)}
						{#if idx === 0 || (idx > 0 && chat.time_range !== chatList[idx - 1].time_range)}
							<div
								class="w-full text-xs text-gray-500 dark:text-gray-500 font-medium {idx === 0
									? ''
									: 'pt-5'} pb-2 px-2"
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
							class=" w-full flex justify-between items-center rounded-xl text-sm py-2 px-3 hover:bg-gray-50 dark:hover:bg-gray-850 {selectedIdx ===
							idx
								? 'bg-gray-50 dark:bg-gray-850'
								: ''}"
							href="/c/{chat.id}"
							draggable="false"
							data-arrow-selected={selectedIdx === idx ? 'true' : undefined}
							on:mouseenter={() => {
								selectedIdx = idx;
							}}
							on:click={() => {
								show = false;
								onClose();
							}}
						>
							<div class="min-w-0 flex-1">
								<div class="text-ellipsis line-clamp-1 w-full">
									{chat?.title}
								</div>
								{#if chat?.snippet}
									<div
										class="mt-1 line-clamp-2 text-xs font-normal text-gray-500 dark:text-gray-400"
									>
										{chat.snippet}
									</div>
								{/if}
							</div>

							<div class=" pl-3 shrink-0 text-gray-500 dark:text-gray-400 text-xs">
								{$i18n.t(
									dayjs(chat?.updated_at * 1000).calendar(null, {
										sameDay: '[Today]',
										nextDay: '[Tomorrow]',
										nextWeek: 'dddd',
										lastDay: '[Yesterday]',
										lastWeek: '[Last] dddd',
										sameElse: 'L' // use localized format, otherwise dayjs.calendar() defaults to DD/MM/YYYY
									})
								)}
							</div>
						</a>
					{/each}

					{#if !allChatsLoaded}
						<Loader
							on:visible={(e) => {
								if (!chatListLoading) {
									loadMoreChats();
								}
							}}
						>
							<div class="w-full flex justify-center py-4 text-xs animate-pulse items-center gap-2">
								<Spinner className=" size-4" />
								<div class=" ">{$i18n.t('Loading...')}</div>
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
				class="hidden md:flex md:flex-1 w-full overflow-y-auto h-96 md:h-[40rem] scrollbar-hidden"
			>
				{#if selectedChat}
					<div class="w-full px-6 py-5">
						<a
							class="font-medium hover:underline"
							href={`/c/${selectedChat.id}`}
							on:click={() => {
								show = false;
								onClose();
							}}
						>
							{selectedChat.title}
						</a>
						<p
							class="mt-4 whitespace-pre-wrap break-words text-sm leading-6 text-gray-600 dark:text-gray-300"
						>
							{selectedChat.snippet ?? ''}
						</p>
					</div>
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
