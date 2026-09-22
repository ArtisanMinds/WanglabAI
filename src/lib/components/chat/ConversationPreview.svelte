<script lang="ts">
	import { getContext, onMount, onDestroy } from 'svelte';
	import { getChatPreview } from '$lib/apis/chats';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import DshConversationInspection from './DshConversationInspection.svelte';

	const i18n = getContext('i18n');
	export let chatId: string;
	export let chatTitle = '';
	let preview: Awaited<ReturnType<typeof getChatPreview>> | null = null;
	let loading = true;
	let loadError = false;
	let request: AbortController | null = null;
	let delay: ReturnType<typeof setTimeout>;
	let mounted = false;
	let requestedId = '';
	// Cache binding metadata only. The native renderer reads current history on
	// every activation, and closing the modal releases this per-user cache.
	const bindings = new Map<string, { preview: typeof preview; expires: number }>();

	const selectChat = (id: string, immediate = false) => {
		requestedId = id;
		clearTimeout(delay);
		request?.abort();
		loading = true;
		loadError = false;
		const controller = new AbortController();
		request = controller;
		delay = setTimeout(async () => {
			try {
				const cached = bindings.get(id);
				const result = cached && cached.expires > Date.now()
					? cached.preview : await getChatPreview(localStorage.token, id, controller.signal);
				if (controller.signal.aborted) return;
				if (!result?.native_surface || !result.native_binding) throw new Error('Missing conversation binding');
				bindings.delete(id);
				bindings.set(id, { preview: result, expires: Date.now() + 30000 });
				if (bindings.size > 16) bindings.delete(bindings.keys().next().value!);
				preview = result;
			} catch {
				if (!controller.signal.aborted) loadError = true;
			} finally {
				if (request === controller) loading = false;
			}
		}, immediate ? 0 : 120);
	};

	$: if (mounted && chatId !== requestedId) selectChat(chatId);
	onMount(() => { mounted = true; });
	onDestroy(() => { clearTimeout(delay); request?.abort(); bindings.clear(); });
</script>

<div class="relative min-h-0 flex-1">
	{#if preview}
		<DshConversationInspection source={preview.native_surface} binding={preview.native_binding} {chatTitle} />
	{/if}
	{#if loadError}
		<div class="absolute inset-0 flex items-center justify-center gap-3 bg-white/95 p-4 text-sm text-gray-500 dark:bg-gray-900/95" role="alert">
			<p>{$i18n.t('Could not open conversation')}</p>
			<button type="button" class="rounded-lg px-3 py-1.5 hover:bg-gray-100 dark:hover:bg-gray-850" on:click={() => selectChat(chatId, true)}>
				{$i18n.t('Retry')}
			</button>
		</div>
	{:else if loading}
		<div class="absolute inset-0 flex items-center justify-center bg-white/95 dark:bg-gray-900/95" role="status" aria-label={$i18n.t('Loading conversation')}><Spinner className="size-5" /></div>
	{/if}
</div>
