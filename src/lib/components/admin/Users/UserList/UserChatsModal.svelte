<script lang="ts">
	import { getContext, onDestroy } from 'svelte';
	import { getChatListByUserId } from '$lib/apis/chats';
	import ChatsModal from '$lib/components/layout/ChatsModal.svelte';

	const i18n = getContext('i18n');

	export let show = false;
	export let user;

	let chatList = null;
	let page = 1;

	let query = '';
	let orderBy = 'updated_at';
	let direction = 'desc';

	let allChatsLoaded = false;
	let chatListLoading = false;
	let loadError = '';
	let request: AbortController | null = null;
	let searchTimeout: ReturnType<typeof setTimeout> | null = null;
	let filter = {};
	$: filter = { query, order_by: orderBy, direction };
	$: reset(show, user?.id, filter);

	function cancel() {
		request?.abort();
		request = null;
		if (searchTimeout !== null) clearTimeout(searchTimeout);
		searchTimeout = null;
	}

	function reset(open: boolean, userId: string | undefined, nextFilter: object) {
		cancel();
		chatList = null;
		page = 1;
		loadError = '';
		allChatsLoaded = false;
		chatListLoading = false;
		if (!open || !userId) return;
		if (query) searchTimeout = setTimeout(() => void load(1, userId, nextFilter), 250);
		else void load(1, userId, nextFilter);
	}

	async function load(nextPage: number, userId = user?.id, nextFilter = filter) {
		if (!show || !userId || chatListLoading) return;
		const controller = new AbortController();
		request = controller;
		chatListLoading = true;
		loadError = '';
		try {
			const rows = await getChatListByUserId(
				localStorage.token,
				userId,
				nextPage,
				nextFilter,
				controller.signal
			);
			if (controller.signal.aborted) return;
			const seen = new Set((chatList ?? []).map((chat) => chat.id));
			chatList =
				nextPage === 1 ? rows : [...chatList, ...rows.filter((chat) => !seen.has(chat.id))];
			page = nextPage;
			allChatsLoaded = rows.length < 60;
		} catch (error) {
			if (controller.signal.aborted) return;
			loadError = $i18n.t('Could not load conversations');
		} finally {
			if (request === controller) {
				request = null;
				chatListLoading = false;
			}
		}
	}
	onDestroy(cancel);
</script>

<ChatsModal
	bind:show
	bind:query
	bind:orderBy
	bind:direction
	title={$i18n.t("{{user}}'s Chats", {
		user: user?.name ?? ''
	})}
	emptyPlaceholder={$i18n.t('No chats found for this user.')}
	adminUrl={true}
	{chatList}
	{allChatsLoaded}
	{chatListLoading}
	{loadError}
	retryHandler={() => load(chatList ? page + 1 : 1)}
	onUpdate={() => reset(show, user?.id, filter)}
	loadHandler={() => load(page + 1)}
></ChatsModal>
