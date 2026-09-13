<script lang="ts">
	import { getContext, onDestroy, onMount, tick } from 'svelte';
	import { page } from '$app/stores';
	import { getAdminChat } from '$lib/apis/chats';
	import { WEBUI_NAME } from '$lib/stores';
	import ConversationSnapshot from '$lib/components/chat/ConversationSnapshot.svelte';
	import DshConversationInspection from '$lib/components/chat/DshConversationInspection.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import ArrowLeft from '$lib/components/icons/ArrowLeft.svelte';
	import ArrowPath from '$lib/components/icons/ArrowPath.svelte';

	const i18n = getContext('i18n');
	let mounted = false;
	let loadedId = '';
	let chat = null;
	let messages = [];
	let nextCursor: number | null = null;
	let loading = false;
	let loadError = '';
	let retryOlder = false;
	let request: AbortController | null = null;
	let scrollContainer: HTMLDivElement;
	let nativeRevision = 0;

	async function load(id: string, older = false) {
		request?.abort();
		const controller = new AbortController();
		request = controller;
		loading = true;
		loadError = '';
		retryOlder = older;
		if (loadedId !== id) {
			loadedId = id;
			chat = null;
			messages = [];
			nextCursor = null;
		}
		try {
			const result = await getAdminChat(
				localStorage.token,
				id,
				controller.signal,
				older ? nextCursor : null
			);
			if (controller.signal.aborted) return;
			const previousHeight = scrollContainer?.scrollHeight ?? 0;
			const previousTop = scrollContainer?.scrollTop ?? 0;
			const seen = new Set(messages.map((message) => message.id));
			messages = older
				? [...result.messages.filter((message) => !seen.has(message.id)), ...messages]
				: result.messages;
			chat = result;
			if (result.native_surface && !older) nativeRevision += 1;
			nextCursor = result.next_cursor;
			await tick();
			if (controller.signal.aborted) return;
			if (older && scrollContainer)
				scrollContainer.scrollTop = previousTop + scrollContainer.scrollHeight - previousHeight;
		} catch (error) {
			if (!controller.signal.aborted) loadError = $i18n.t('Could not open conversation');
		} finally {
			if (request === controller) {
				loading = false;
				request = null;
			}
		}
	}

	$: if (mounted && $page.params.id !== loadedId) void load($page.params.id);
	onMount(() => {
		mounted = true;
	});
	onDestroy(() => request?.abort());
</script>

<svelte:head>
	<title>{chat?.title ?? $i18n.t('Chats')} • {$WEBUI_NAME}</title>
</svelte:head>

<div class="flex h-full min-h-0 flex-col">
	<header
		class="flex shrink-0 items-center gap-3 border-b border-gray-100 px-5 py-3 dark:border-gray-800"
	>
		<Tooltip content={$i18n.t('Back')}>
			<a
				href="/admin/users"
				class="flex size-8 items-center justify-center rounded-lg hover:bg-gray-100 dark:hover:bg-gray-850"
				aria-label={$i18n.t('Back')}><ArrowLeft className="size-4" /></a
			>
		</Tooltip>
		<div class="min-w-0 flex-1">
			<h1 class="break-words text-lg font-medium">{chat?.title ?? $i18n.t('Chats')}</h1>
			{#if chat}<time
					class="text-xs text-gray-500"
					datetime={new Date(chat.updated_at * 1000).toISOString()}
					>{new Date(chat.updated_at * 1000).toLocaleString($i18n.language)}</time
				>{/if}
		</div>
		<span class="shrink-0 text-xs text-gray-500">{$i18n.t('Read-only')}</span>
		<Tooltip content={$i18n.t('Refresh')}>
			<button
				type="button"
				class="flex size-8 shrink-0 items-center justify-center rounded-lg hover:bg-gray-100 disabled:opacity-50 dark:hover:bg-gray-850"
				aria-label={$i18n.t('Refresh')}
				disabled={loading}
				on:click={() => load(loadedId)}><ArrowPath className="size-4" /></button
			>
		</Tooltip>
	</header>
	<div bind:this={scrollContainer} class="min-h-0 flex-1" class:overflow-y-auto={!chat?.native_surface}>
		{#if loadError}
			<div class="flex items-center justify-center gap-3 p-5 text-sm text-gray-500" role="alert">
				<p>{loadError}</p>
				<button
					type="button"
					class="rounded-lg px-3 py-1.5 hover:bg-gray-100 dark:hover:bg-gray-850"
					on:click={() => load(loadedId, retryOlder)}
					>{$i18n.t('Retry')}</button
				>
			</div>
		{/if}
		{#if nextCursor !== null}
			<div class="flex justify-center pt-4">
				<button
					type="button"
					disabled={loading}
					class="rounded-lg px-3 py-1.5 text-sm text-gray-500 hover:bg-gray-100 disabled:opacity-50 dark:hover:bg-gray-850"
					on:click={() => load(loadedId, true)}>{$i18n.t('Load earlier messages')}</button
				>
			</div>
		{/if}
		{#if loading && !chat?.native_surface}<div
				class="flex justify-center p-5"
				role="status"
				aria-label={$i18n.t('Loading conversation')}
			>
				<Spinner className="size-5" />
			</div>{/if}
		{#if chat?.native_surface}
			<DshConversationInspection source={chat.native_surface} revision={nativeRevision} />
		{:else if chat}
			<ConversationSnapshot
				snapshotId={chat.id}
				{messages}
				paginateLocally={false}
				allowInteractiveEmbeds={false}
			/>
			{#if !messages.length && !loading}<p class="p-5 text-center text-sm text-gray-500">
					{$i18n.t('No messages found')}
				</p>{/if}
		{/if}
	</div>
</div>
