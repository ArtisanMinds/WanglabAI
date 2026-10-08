<script lang="ts">
	import { getContext, onDestroy } from 'svelte';

	import { toast } from 'svelte-sonner';
	import { deleteSharedChatById, getChatById, shareChatById } from '$lib/apis/chats';
	import { copyToClipboard } from '$lib/utils';

	import Modal from '../common/Modal.svelte';
	import Link from '../icons/Link.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';

	export let chatId;
	export let show = false;

	let chat = null;
	let loading = false;
	let busy = false;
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
		busy = false;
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
		busy = true;
		try {
			let copied = false;
			const isSafari = /^((?!chrome|android).)*safari/i.test(navigator.userAgent);
			if (isSafari && navigator.clipboard?.write && typeof ClipboardItem !== 'undefined') {
				const urlPromise = shareLocalChat(id, requestGeneration);
				const blobPromise = urlPromise.then((url) => new Blob([url], { type: 'text/plain' }));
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
				const url = await shareLocalChat(id, requestGeneration);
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
			if (isCurrent(id, requestGeneration)) busy = false;
		}
	};

	const deleteShareLink = async () => {
		if (busy || !chat) return;
		const id = chatId;
		const requestGeneration = generation;
		busy = true;
		try {
			const deleted = await deleteSharedChatById(localStorage.token, id);
			if (!deleted) throw new Error($i18n.t('Error'));
			if (isCurrent(id, requestGeneration)) chat = { ...chat, share_id: null };
		} catch (error) {
			if (isCurrent(id, requestGeneration)) toast.error(errorMessage(error, $i18n.t('Error')));
		} finally {
			if (isCurrent(id, requestGeneration)) busy = false;
		}
	};

	$: observeChat(show, chatId);

	onDestroy(() => {
		generation += 1;
		loadRequest?.abort();
	});
</script>

<Modal bind:show size="md">
	<div>
		<div class=" flex justify-between dark:text-gray-300 px-5 pt-4 pb-0.5">
			<div class=" text-lg font-medium self-center">{$i18n.t('Share Chat')}</div>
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
			<div class="px-5 py-5 flex justify-center" role="status" aria-label={$i18n.t('Loading...')}>
				<Spinner className="size-5" />
			</div>
		{:else if loadError}
			<div class="px-5 py-5 text-sm dark:text-gray-300">
				<div role="alert">{loadError}</div>
				<button class="underline mt-2" on:click={() => loadChat(chatId, generation)}
					>{$i18n.t('Retry')}</button
				>
			</div>
		{:else if chat}
			<div class="px-5 pt-4 pb-5 w-full flex flex-col justify-center">
				<div class=" text-sm dark:text-gray-300 mb-1">
					{#if chat.share_id}
						<a href="/s/{chat.share_id}" target="_blank" rel="noopener noreferrer"
							>{$i18n.t('You have shared this chat')}
							<span class=" underline">{$i18n.t('before')}</span>.</a
						>
						{$i18n.t('Click here to')}
						<button class="underline disabled:opacity-50" disabled={busy} on:click={deleteShareLink}
							>{$i18n.t('delete this link')}
						</button>
						{$i18n.t('and create a new shared link.')}
					{:else}
						{$i18n.t(
							"Messages you send after creating your link won't be shared. Users with the URL will be able to view the shared chat."
						)}
					{/if}
				</div>

				<div class="flex justify-end">
					<div class="flex flex-col items-end space-x-1 mt-3">
						<div class="flex gap-1">
							<button
								class="self-center flex items-center gap-1 px-3.5 py-2 text-sm font-medium bg-black hover:bg-gray-900 text-white dark:bg-white dark:text-black dark:hover:bg-gray-100 transition rounded-full disabled:opacity-50"
								type="button"
								id="copy-and-share-chat-button"
								disabled={busy}
								aria-busy={busy}
								on:click={copyShareLink}
							>
								{#if busy}<Spinner className="size-4" />{:else}<Link />{/if}

								{#if chat.share_id}
									{$i18n.t('Update and Copy Link')}
								{:else}
									{$i18n.t('Copy Link')}
								{/if}
							</button>
						</div>
					</div>
				</div>
			</div>
		{/if}
	</div>
</Modal>
