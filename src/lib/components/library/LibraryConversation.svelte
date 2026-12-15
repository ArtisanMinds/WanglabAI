<script context="module" lang="ts">
	let surfaceModule: Promise<typeof import('$lib/components/chat/DshSurface.svelte')> | null = null;
	/** Fetch the shared conversation component on intent; this never opens a chat. */
	export function preloadConversationSurface() {
		surfaceModule ??= import('$lib/components/chat/DshSurface.svelte').catch(reason => { surfaceModule = null; throw reason; });
		return surfaceModule;
	}
</script>

<script lang="ts">
	import { getContext, onDestroy, onMount, tick } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { DropdownMenu } from 'bits-ui';
	import dayjs from 'dayjs';
	import type DshSurface from '$lib/components/chat/DshSurface.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import PencilSquare from '$lib/components/icons/PencilSquare.svelte';
	import ClockRotateRight from '$lib/components/icons/ClockRotateRight.svelte';
	import GarbageBin from '$lib/components/icons/GarbageBin.svelte';
	import { openPaperConversation, paperConversations, type LibraryConversationItem } from '$lib/apis/library';
	import { deleteChatById, getChatList } from '$lib/apis/chats';
	import { chats, currentChatPage, settings, config } from '$lib/stores';
	import { chatListRequest } from '$lib/utils/chatActions';
	import type { LibraryPassage } from '$lib/utils/libraryConversation';

	export let paperId = '';
	export let autoOpen = false;
	type Conversation = Awaited<ReturnType<typeof openPaperConversation>>;
	/** Open the current conversation, or with `fresh` start another one. */
	export let open: (modelId?: string, fresh?: boolean) => Promise<Conversation> =
		(modelId, fresh) => openPaperConversation(localStorage.token, paperId, modelId, fresh);
	export let history: () => Promise<{ items: LibraryConversationItem[] }> =
		() => paperConversations(localStorage.token, paperId);
	export let title = '';
	export let onOpenFile: ((path: string, line?: number, workspaceRoot?: string) => void | Promise<void>) | undefined = undefined;
	const i18n = getContext<Writable<I18n>>('i18n');
let Surface: typeof DshSurface | null = null;
	let surface: DshSurface;
	let conversation: Conversation | null = null;
	let items: LibraryConversationItem[] = [];
	let loading = false;
	let error = '';
	let disposed = false;
	let opening: Promise<void> | null = null;

	const preferredModel = () => $settings?.models?.[0] || $config?.default_models?.split(',')[0];
	const refreshSidebar = () => {
		const request = chatListRequest();
		getChatList(request.token, 1).then((list) => {
			if (!request.isCurrent()) return;
			currentChatPage.set(1);
			chats.set(request.filter(list));
		}).catch(error => console.error('Could not refresh conversations', error));
	};
	function show(fresh = false) {
		loading = true; error = '';
		opening = Promise.all([open(preferredModel(), fresh), preloadConversationSurface()])
			.then(([linked, component]) => {
				if (disposed) return;
				conversation = linked; Surface = component.default;
			})
			.catch((reason) => { error = reason instanceof Error ? reason.message : String(reason); })
			.finally(() => { loading = false; opening = null; });
		return opening;
	}
	async function ensureOpen() {
		if (conversation && Surface) return;
		await (opening ?? show());
	}
	async function loadHistory() {
		items = (await history()).items;
	}
	function pick(item: LibraryConversationItem) {
		if (!conversation || item.id === conversation.chat_id) return;
		conversation = { ...conversation, chat_id: item.id, model_id: item.model_id || conversation.model_id };
	}
	async function deleteItem(item: LibraryConversationItem) {
		await deleteChatById(localStorage.token, item.id);
		items = items.filter((i) => i.id !== item.id);
		if (conversation?.chat_id === item.id) {
			const next = items[0];
			if (next) {
				conversation = { ...conversation, chat_id: next.id, model_id: next.model_id || conversation.model_id };
			} else {
				conversation = null;
				void show();
			}
		}
	}
	/**
	 * Show the conversation and, with text, append it to the draft without sending.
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
	onMount(() => { if (autoOpen) void ensureOpen(); });
	onDestroy(() => { disposed = true; });
</script>
<div class="relative flex h-full min-h-0 flex-1 flex-col">
	<div class="flex h-9 shrink-0 items-center gap-1 px-2">
		<p class="min-w-0 flex-1 truncate text-[11px] text-gray-400">
			{#if conversation?.paid_by_name}{$i18n.t('Paid by PI {{name}} for the group', { name: conversation.paid_by_name })}{/if}
		</p>
		<DropdownMenu.Root closeFocus={false} onOpenChange={(state) => { if (state) void loadHistory(); }}>
			<DropdownMenu.Trigger disabled={!conversation} aria-label={$i18n.t('History')} title={$i18n.t('History')}
				class="inline-flex size-7 items-center justify-center rounded-md text-gray-500 hover:bg-gray-100 hover:text-gray-900 disabled:opacity-40 data-[state=open]:bg-gray-100 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-gray-100 dark:data-[state=open]:bg-gray-800">
				<ClockRotateRight className="size-4" />
			</DropdownMenu.Trigger>
			<DropdownMenu.Content align="end" sideOffset={4}
				class="z-[9999] max-h-80 w-64 overflow-y-auto rounded-lg border border-gray-100 bg-white p-1 shadow-lg dark:border-gray-800 dark:bg-gray-850 dark:text-white">
				{#each items as item (item.id)}
					<div class="group/hist flex items-center gap-1 rounded-md data-[highlighted]:bg-gray-100 dark:data-[highlighted]:bg-gray-800">
						<DropdownMenu.Item class="flex min-w-0 flex-1 cursor-pointer select-none items-center gap-2 rounded-md px-2.5 py-2 text-sm outline-none"
							on:click={() => pick(item)} aria-current={item.id === conversation?.chat_id ? 'true' : undefined}>
							<span class="min-w-0 flex-1 truncate" class:font-medium={item.id === conversation?.chat_id}>{item.title || $i18n.t('Untitled')}</span>
							<span class="shrink-0 text-xs text-gray-400">{dayjs(item.updated_at * 1000).format('MM-DD HH:mm')}</span>
						</DropdownMenu.Item>
						<button type="button" class="mr-1 shrink-0 rounded p-1 text-gray-400 opacity-0 hover:bg-gray-100 hover:text-red-500 focus-visible:opacity-100 group-hover/hist:opacity-100 dark:hover:bg-gray-700 dark:hover:text-red-400"
							aria-label={$i18n.t('Delete')} title={$i18n.t('Delete')} on:click|stopPropagation={() => deleteItem(item)}>
							<GarbageBin className="size-3.5" />
						</button>
					</div>
				{:else}
					<p class="px-2.5 py-2 text-sm text-gray-500">{$i18n.t('No conversations yet')}</p>
				{/each}
			</DropdownMenu.Content>
		</DropdownMenu.Root>
		<button type="button" disabled={!conversation || loading} aria-label={$i18n.t('New Chat')} title={$i18n.t('New Chat')} on:click={() => show(true)}
			class="inline-flex size-7 items-center justify-center rounded-md text-gray-500 hover:bg-gray-100 hover:text-gray-900 disabled:opacity-40 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-gray-100">
			<PencilSquare className="size-4" />
		</button>
	</div>
	<div class="relative flex min-h-0 flex-1 flex-col overflow-hidden">
		{#if Surface && conversation}
			<svelte:component this={Surface} bind:this={surface} chatId={conversation.chat_id}
				modelId={conversation.model_id} folderId={conversation.folder_id ?? null} chatTitle={title} locale={$i18n.language} {onOpenFile}
				onModelSelected={(model_id) => conversation = { ...conversation!, model_id }}
				onPromptAccepted={refreshSidebar} onChatForked={(id) => { conversation = { ...conversation!, chat_id: id }; refreshSidebar(); }} />
		{:else if loading}
			<div class="m-auto flex items-center gap-2 text-sm text-gray-500"><Spinner className="size-4" />{$i18n.t('Loading conversation')}</div>
		{:else if error}
			<div class="m-auto space-y-3 p-4 text-center text-sm"><p role="alert">{$i18n.t(error)}</p><button class="rounded-lg bg-gray-100 px-3 py-1.5 dark:bg-gray-850" on:click={() => show()}>{$i18n.t('Retry')}</button></div>
		{/if}
	</div>
</div>
