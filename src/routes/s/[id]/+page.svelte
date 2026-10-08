<script lang="ts">
	import { getContext, onDestroy } from 'svelte';
	import { goto } from '$app/navigation';
	import { page } from '$app/stores';
	import dayjs from '$lib/dayjs';
	import localizedFormat from 'dayjs/plugin/localizedFormat';
	import { toast } from 'svelte-sonner';
	import { WEBUI_NAME } from '$lib/stores';
	import { convertMessagesToHistory, createMessagesList } from '$lib/utils';
	import { getChatByShareId, cloneSharedChatById } from '$lib/apis/chats';
	import ConversationSnapshot from '$lib/components/chat/ConversationSnapshot.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';

	const i18n = getContext('i18n');
	dayjs.extend(localizedFormat);

	let chat = null;
	let title = '';
	let messages = [];
	let loaded = false;
	let cloning = false;
	let loadGeneration = 0;

	const loadSharedChat = async (id: string) => {
		const generation = ++loadGeneration;
		loaded = false;
		try {
			const result = await getChatByShareId(localStorage.token, id);
			if (generation !== loadGeneration) return;
			chat = result;
			title = result.title;
			const history = result.chat.history ?? convertMessagesToHistory(result.chat.messages ?? []);
			messages = createMessagesList(history, history.currentId);
			loaded = true;
		} catch (error) {
			if (generation !== loadGeneration) return;
			toast.error(String(error));
			await goto('/');
		}
	};

	const cloneSharedChat = async () => {
		if (!chat || cloning) return;
		cloning = true;
		try {
			const result = await cloneSharedChatById(localStorage.token, chat.id);
			await goto(`/c/${result.id}`);
		} catch (error) {
			toast.error(String(error));
		} finally {
			cloning = false;
		}
	};

	$: if ($page.params.id) void loadSharedChat($page.params.id);

	onDestroy(() => {
		loadGeneration += 1;
	});
</script>

<svelte:head>
	<title
		>{title
			? `${title.slice(0, 30)}${title.length > 30 ? '...' : ''} • ${$WEBUI_NAME}`
			: $WEBUI_NAME}</title
	>
</svelte:head>

<div
	class="flex h-screen max-h-[100dvh] w-full flex-col bg-white text-gray-700 dark:bg-gray-900 dark:text-gray-100"
>
	{#if loaded}
		<main class="min-h-0 flex-1 overflow-y-auto pb-8">
			<header class="mx-auto w-full max-w-5xl px-5 pt-6">
				<h1 class="m-0 break-words text-2xl font-medium">{title}</h1>
				<time
					class="mt-1 block text-sm text-gray-400"
					datetime={new Date(chat.created_at * 1000).toISOString()}
				>
					{dayjs(chat.created_at * 1000).format('LLL')}
				</time>
			</header>
			<ConversationSnapshot snapshotId={chat.id} {messages} allowInteractiveEmbeds={false} />
		</main>
		<footer
			class="flex shrink-0 justify-center border-t border-gray-100 px-4 py-3 dark:border-gray-800"
		>
			<button
				type="button"
				class="rounded-lg bg-black px-3.5 py-2 text-sm font-medium text-white transition hover:bg-gray-800 disabled:opacity-50 dark:bg-white dark:text-black dark:hover:bg-gray-200"
				disabled={cloning}
				on:click={cloneSharedChat}
			>
				{$i18n.t('Clone Chat')}
			</button>
		</footer>
	{:else}
		<div
			class="flex flex-1 items-center justify-center"
			role="status"
			aria-label={$i18n.t('Loading conversation')}
		>
			<Spinner className="size-5" />
		</div>
	{/if}
</div>
