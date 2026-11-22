<script context="module" lang="ts">
	let surfaceModule: Promise<typeof import('$lib/components/chat/DshSurface.svelte')> | null = null;
	/** Fetch the shared conversation component on intent; this never opens a chat. */
	export function preloadConversationSurface() {
		surfaceModule ??= import('$lib/components/chat/DshSurface.svelte').catch(reason => { surfaceModule = null; throw reason; });
		return surfaceModule;
	}
</script>

<script lang="ts">
	import { getContext, onDestroy, tick } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import type DshSurface from '$lib/components/chat/DshSurface.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import { openPaperConversation } from '$lib/apis/library';
	import { getChatList } from '$lib/apis/chats';
	import { chats, currentChatPage, settings, config } from '$lib/stores';
	import type { LibraryPassage } from '$lib/utils/libraryConversation';

	export let paperId = '';
	type Conversation = Awaited<ReturnType<typeof openPaperConversation>>;
	export let open: (modelId?: string) => Promise<Conversation> =
		(modelId) => openPaperConversation(localStorage.token, paperId, modelId);
	export let title = '';
	const i18n = getContext<Writable<I18n>>('i18n');
	let Surface: typeof DshSurface | null = null;
	let surface: DshSurface;
	let conversation: { chat_id: string; model_id: string; folder_id?: string | null; paid_by_name?: string } | null = null;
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
	// A busy server (parse jobs, a writer holding the database) or a dropped connection
	// fails the first link now and then; it is retried quietly before an error is shown.
	const LINK_RETRY_DELAYS_MS = [800, 2_000, 4_000];
	async function linkConversation() {
		for (let attempt = 0; ; attempt += 1) {
			try {
				return await open($settings?.models?.[0] || $config?.default_models?.split(',')[0]);
			} catch (reason) {
				const status = (reason as { status?: number }).status;
				const transient = status === undefined || status >= 500 || status === 408 || status === 429;
				if (!transient || disposed || attempt >= LINK_RETRY_DELAYS_MS.length) throw reason;
				await new Promise((resolve) => setTimeout(resolve, LINK_RETRY_DELAYS_MS[attempt]));
			}
		}
	}
	async function ensureOpen() {
		if (conversation && Surface) return;
		if (opening) return opening;
		loading = true; error = '';
		opening = (async () => {
			const [linked, component] = await Promise.all([
				linkConversation(), preloadConversationSurface()
			]);
			if (disposed) return;
			conversation = linked; Surface = component.default;
		})().catch((reason) => { error = reason instanceof Error ? reason.message : String(reason); })
			.finally(() => { loading = false; opening = null; });
		return opening;
	}
	/**
	 * Show the paper's conversation and, with text, append it to the draft without sending.
	 * Resolves once the composer holds the text (waiting through startup), or false if it could not.
	 */
	export async function prepare() { await ensureOpen(); }
	export async function openDraft(text = ''): Promise<boolean> {
		await ensureOpen();
		await tick();
		if (disposed || !surface) return false;
		return text ? surface.insertPromptInDraft(text) : true;
	}
	export async function openWithPassage(passage: LibraryPassage, imageDataUrl?: string): Promise<boolean> {
		if (imageDataUrl && !/^data:image\/(?:png|jpeg);base64,/.test(imageDataUrl)) return false;
		await ensureOpen();
		await tick();
		if (disposed || !surface) return false;
		const image = imageDataUrl ? { name: `paper-region.${imageDataUrl.startsWith('data:image/png') ? 'png' : 'jpg'}`, dataUrl: imageDataUrl } : undefined;
		return surface.insertPassageInDraft(passage, image);
	}
	onDestroy(() => { disposed = true; });
</script>

<div class="relative flex h-full min-h-0 flex-1 flex-col">
	{#if conversation?.paid_by_name}
		<p class="flex h-6 shrink-0 items-center justify-center text-[11px] text-gray-400">{$i18n.t('Paid by PI {{name}} for the group', { name: conversation.paid_by_name })}</p>
	{/if}
	<div class="relative flex min-h-0 flex-1 flex-col overflow-hidden">
	{#if Surface && conversation}
		<svelte:component this={Surface} bind:this={surface} chatId={conversation.chat_id}
			modelId={conversation.model_id} folderId={conversation.folder_id ?? null} chatTitle={title} locale={$i18n.language}
			onModelSelected={(model_id) => conversation = { ...conversation!, model_id }}
			onPromptAccepted={refreshSidebar} onChatForked={(id) => { conversation = { ...conversation!, chat_id: id }; refreshSidebar(); }} />
	{:else if loading}
		<div class="m-auto flex items-center gap-2 text-sm text-gray-500"><Spinner className="size-4" />{$i18n.t('Loading conversation')}</div>
	{:else if error}
		<div class="m-auto space-y-3 p-4 text-center text-sm"><p role="alert">{$i18n.t(error)}</p><button class="rounded-lg bg-gray-100 px-3 py-1.5 dark:bg-gray-850" on:click={() => openDraft()}>{$i18n.t('Retry')}</button></div>
	{/if}
	</div>
</div>
