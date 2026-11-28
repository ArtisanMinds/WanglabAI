<script lang="ts">
	import { getContext, onDestroy } from 'svelte';

	import { toast } from 'svelte-sonner';
	import { getChatById, shareChatById } from '$lib/apis/chats';
	import { copyToClipboard } from '$lib/utils';

	import Modal from '../common/Modal.svelte';
	import Link from '../icons/Link.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';

	export let chatId;
	export let show = false;

	let chat = null;
	let loading = false;
	let busy: 'copy' | 'update' | null = null;
	let loadError = '';
	let generation = 0;
	let observedChatId = '';
	let observedShow = false;
	let loadRequest: AbortController | null = null;
	const i18n = getContext('i18n');

	const isCurrent = (id: string, requestGeneration: number) =>
		show && chatId === id && generation === requestGeneration;

	const errorMessage = (error: unknown, fallback: string) => {
		const detail = (error as { detail?: unknown })?.detail;
		if (typeof detail === 'string') return detail;
		if (error instanceof Error) return error.message;
		return fallback;
	};

	const loadChat = async (id: string, requestGeneration: number) => {
		loadRequest?.abort();
		const request = new AbortController();
		loadRequest = request;
		loading = true;
		loadError = '';
		try {
			const loaded = await getChatById(localStorage.token, id, request.signal);
			if (isCurrent(id, requestGeneration) && !request.signal.aborted) chat = loaded;
		} catch (error) {
			if (isCurrent(id, requestGeneration) && !request.signal.aborted) {
				loadError = errorMessage(error, $i18n.t('Error'));
			}
		} finally {
			if (loadRequest === request) {
				loadRequest = null;
				if (isCurrent(id, requestGeneration)) loading = false;
			}
		}
	};

	const observeChat = (visible: boolean, id: string) => {
		if (visible === observedShow && id === observedChatId) return;
		observedShow = visible;
		observedChatId = id;
		generation += 1;
		loadRequest?.abort();
		chat = null;
		loading = false;
		busy = null;
		loadError = '';
		if (visible && id) void loadChat(id, generation);
	};

	const shareLocalChat = async (id: string, requestGeneration: number) => {
		const sharedChat = await shareChatById(localStorage.token, id);
		if (!isCurrent(id, requestGeneration)) {
			throw new DOMException('Share dialog changed', 'AbortError');
		}
		chat = { ...chat, share_id: sharedChat.id };
		return `${window.location.origin}/s/${sharedChat.id}`;
	};

	const copyShareLink = async () => {
		if (busy || !chat || loading) return;
		const id = chatId;
		const requestGeneration = generation;
		busy = 'copy';
		try {
			let copied = false;
			const urlPromise = chat.share_id
				? Promise.resolve(`${window.location.origin}/s/${chat.share_id}`)
				: shareLocalChat(id, requestGeneration);
			const isSafari = /^((?!chrome|android).)*safari/i.test(navigator.userAgent);
			if (isSafari && navigator.clipboard?.write && typeof ClipboardItem !== 'undefined') {
				const blobPromise = urlPromise.then((url) => {
					if (!isCurrent(id, requestGeneration)) {
						throw new DOMException('Share dialog changed', 'AbortError');
					}
					return new Blob([url], { type: 'text/plain' });
				});
				void blobPromise.catch(() => {});
				let clipboardPromise: Promise<boolean>;
				try {
					clipboardPromise = navigator.clipboard
						.write([
							new ClipboardItem({
								'text/plain': blobPromise
							})
						])
						.then(
							() => true,
							() => false
						);
				} catch {
					clipboardPromise = Promise.resolve(false);
				}
				await urlPromise;
				copied = await clipboardPromise;
			} else {
				const url = await urlPromise;
				if (!isCurrent(id, requestGeneration)) return;
				copied = await copyToClipboard(url);
			}
			if (!isCurrent(id, requestGeneration)) return;
			if (!copied) {
				toast.error($i18n.t('Failed to copy link'));
				return;
			}
			toast.success($i18n.t('Copied shared chat URL to clipboard!'));
			show = false;
		} catch (error) {
			if (isCurrent(id, requestGeneration)) toast.error(errorMessage(error, $i18n.t('Error')));
		} finally {
			if (isCurrent(id, requestGeneration)) busy = null;
		}
	};

	const updateShare = async () => {
		if (busy || !chat?.share_id || loading) return;
		const id = chatId;
		const requestGeneration = generation;
		busy = 'update';
		try {
			await shareLocalChat(id, requestGeneration);
			if (isCurrent(id, requestGeneration)) toast.success($i18n.t('Share updated'));
		} catch (error) {
			if (isCurrent(id, requestGeneration)) toast.error(errorMessage(error, $i18n.t('Error')));
		} finally {
			if (isCurrent(id, requestGeneration)) busy = null;
		}
	};

	$: observeChat(show, chatId);

	onDestroy(() => {
		generation += 1;
		loadRequest?.abort();
	});
</script>

<Modal bind:show size="sm">
	<div class="px-[1.75rem] py-6 text-gray-700 dark:text-gray-300">
		<div class="flex items-center justify-between gap-3 mb-2.5">
			<div class="text-lg font-medium dark:text-gray-200">{$i18n.t('Share Chat')}</div>
			<button
				class="self-center"
				aria-label={$i18n.t('Close')}
				on:click={() => {
					show = false;
				}}
			>
				<XMark className={'size-5'} />
			</button>
		</div>

		{#if loading}
			<div class="py-5 flex justify-center" role="status" aria-label={$i18n.t('Loading...')}>
				<Spinner className="size-5" />
			</div>
		{:else if loadError}
			<div class="py-5 text-sm text-gray-500 dark:text-gray-400">
				<div role="alert">{loadError}</div>
				<button class="underline mt-2" on:click={() => loadChat(chatId, generation)}
					>{$i18n.t('Retry')}</button
				>
			</div>
		{:else if chat}
			<div class="w-full flex flex-col">
				{#if chat.share_id}
					<a
						href="/s/{chat.share_id}"
						target="_blank"
						rel="noopener noreferrer"
						class="block truncate rounded-xl bg-gray-100 px-3 py-2 text-sm text-gray-600 hover:text-gray-900 dark:bg-gray-850 dark:text-gray-300 dark:hover:text-white select-text"
						title={`${window.location.origin}/s/${chat.share_id}`}
					>
						{window.location.origin}/s/{chat.share_id}
					</a>
				{:else}
					<div class="text-sm text-gray-500 dark:text-gray-400">
						{$i18n.t(
							'Signed-in users with the link can view the current messages, sent attachments, and delivered files. Update the share to include later messages.'
						)}
					</div>
				{/if}

				<div class="mt-6 flex flex-wrap justify-end gap-1.5">
					{#if chat.share_id}
						<button
							class="text-sm bg-gray-100 hover:bg-gray-200 text-gray-800 dark:bg-gray-850 dark:hover:bg-gray-800 dark:text-white font-medium px-4 py-2 rounded-3xl transition disabled:opacity-50 disabled:cursor-not-allowed flex items-center justify-center gap-1.5"
							type="button"
							id="update-share-chat-button"
							disabled={Boolean(busy)}
							aria-busy={busy === 'update'}
							on:click={updateShare}
						>
							{#if busy === 'update'}<Spinner className="size-4" />{/if}
							{$i18n.t('Update Share')}
						</button>
					{/if}
					<button
						class="text-sm bg-gray-900 hover:bg-gray-850 text-gray-100 dark:bg-gray-100 dark:hover:bg-white dark:text-gray-800 font-medium px-4 py-2 rounded-3xl transition disabled:opacity-50 disabled:cursor-not-allowed flex items-center justify-center gap-1.5"
						type="button"
						id="copy-and-share-chat-button"
						disabled={Boolean(busy)}
						aria-busy={busy === 'copy'}
						on:click={copyShareLink}
					>
						{#if busy === 'copy'}<Spinner className="size-4" />{:else}<Link />{/if}
						{$i18n.t(chat.share_id ? 'Copy Existing Link' : 'Create and Copy Link')}
					</button>
				</div>
			</div>
		{/if}
	</div>
</Modal>
