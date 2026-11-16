<script lang="ts">
	import { getContext, onDestroy, tick } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import type DshSurface from '$lib/components/chat/DshSurface.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import { openPaperConversation } from '$lib/apis/library';
	import { getChatList } from '$lib/apis/chats';
	import { chats, currentChatPage } from '$lib/stores';

	export let paperId: string;
	export let title = '';
	const i18n = getContext<Writable<I18n>>('i18n');
	let Surface: typeof DshSurface | null = null;
	let surface: DshSurface;
	let conversation: { chat_id: string; model_id: string; folder_id?: string | null } | null = null;
	let loading = false;
	let error = '';
	let disposed = false;
	let opening: Promise<void> | null = null;
	let refreshing: Promise<void> | null = null;

	const refreshSidebar = () => {
		if (refreshing) return;
		refreshing = getChatList(localStorage.token, 1).then((list) => {
			if (!disposed) { currentChatPage.set(1); chats.set(list); }
		}).catch(() => {}).finally(() => { refreshing = null; });
	};
	async function ensureOpen() {
		if (conversation && Surface) return;
		if (opening) return opening;
		loading = true; error = '';
		opening = (async () => {
			const [linked, component] = await Promise.all([
				openPaperConversation(localStorage.token, paperId), import('$lib/components/chat/DshSurface.svelte')
			]);
			if (disposed) return;
			conversation = linked; Surface = component.default;
			refreshSidebar();
		})().catch((reason) => { error = reason instanceof Error ? reason.message : String(reason); })
			.finally(() => { loading = false; opening = null; });
		return opening;
	}
	export async function open(text = ''): Promise<boolean> {
		await ensureOpen();
		await tick();
		if (disposed || !surface) return false;
		return text ? surface.insertPromptInDraft(text) : true;
	}
	onDestroy(() => { disposed = true; });
</script>

<div class="relative flex h-full min-h-0 flex-1 flex-col">
	{#if Surface && conversation}
		<svelte:component this={Surface} bind:this={surface} chatId={conversation.chat_id}
			modelId={conversation.model_id} folderId={conversation.folder_id ?? null} chatTitle={title} locale={$i18n.language}
			onPromptAccepted={refreshSidebar} onChatForked={(id) => { conversation = { ...conversation!, chat_id: id }; refreshSidebar(); }} />
	{:else if loading}
		<div class="m-auto flex items-center gap-2 text-sm text-gray-500"><Spinner className="size-4" />{$i18n.t('Loading conversation')}</div>
	{:else if error}
		<div class="m-auto space-y-3 p-4 text-center text-sm"><p role="alert">{$i18n.t(error)}</p><button class="rounded-lg bg-gray-100 px-3 py-1.5 dark:bg-gray-850" on:click={() => open()}>{$i18n.t('Retry')}</button></div>
	{/if}
</div>
