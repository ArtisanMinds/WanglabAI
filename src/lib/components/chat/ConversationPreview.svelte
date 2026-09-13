<script lang="ts">
	import { getContext, onMount, onDestroy, tick } from 'svelte';
	import { getChatPreview } from '$lib/apis/chats';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import ConversationSnapshot from './ConversationSnapshot.svelte';

	const i18n = getContext('i18n');
	export let chatId: string;
	let messages = [];
	let nextCursor: number | null = null;
	let loading = true;
	let loadError = '';
	let retryOlder = false;
	let request: AbortController | null = null;
	let delay: ReturnType<typeof setTimeout>;
	let scrollContainer: HTMLDivElement;

	async function load(older = false) {
		request?.abort();
		const controller = new AbortController();
		request = controller;
		loading = true;
		loadError = '';
		retryOlder = older;
		try {
			const result = await getChatPreview(localStorage.token, chatId, controller.signal, older ? nextCursor : null);
			if (controller.signal.aborted) return;
			const previousHeight = scrollContainer?.scrollHeight ?? 0;
			const previousTop = scrollContainer?.scrollTop ?? 0;
			const seen = new Set(messages.map(message => message.id));
			messages = older ? [...result.messages.filter(message => !seen.has(message.id)), ...messages] : result.messages;
			nextCursor = result.next_cursor;
			await tick();
			if (controller.signal.aborted) return;
			if (older && scrollContainer) scrollContainer.scrollTop = previousTop + scrollContainer.scrollHeight - previousHeight;
		} catch {
			if (!controller.signal.aborted) loadError = $i18n.t('Could not open conversation');
		} finally {
			if (request === controller) loading = false;
		}
	}

	onMount(() => { delay = setTimeout(() => load(), 150); });
	onDestroy(() => { clearTimeout(delay); request?.abort(); });
</script>

<div bind:this={scrollContainer} class="min-h-0 flex-1 overflow-y-auto">
	{#if loadError}
		<div class="flex items-center justify-center gap-3 p-4 text-sm text-gray-500" role="alert">
			<p>{loadError}</p>
			<button type="button" class="rounded-lg px-3 py-1.5 hover:bg-gray-100 dark:hover:bg-gray-850" on:click={() => load(retryOlder)}>
				{$i18n.t('Retry')}
			</button>
		</div>
	{/if}
	{#if nextCursor !== null && !loadError}
		<div class="flex justify-center pt-3">
			<button type="button" disabled={loading} class="rounded-lg px-3 py-1.5 text-sm text-gray-500 hover:bg-gray-100 disabled:opacity-50 dark:hover:bg-gray-850" on:click={() => load(true)}>
				{$i18n.t('Load earlier messages')}
			</button>
		</div>
	{/if}
	{#if loading}
		<div class="flex justify-center p-5" role="status" aria-label={$i18n.t('Loading conversation')}><Spinner className="size-5" /></div>
	{/if}
	{#if messages.length}
		<ConversationSnapshot snapshotId={chatId} {messages} paginateLocally={false} allowInteractiveEmbeds={false} />
	{:else if !loading && !loadError}
		<p class="p-5 text-center text-sm text-gray-500">{$i18n.t('No messages found')}</p>
	{/if}
</div>
