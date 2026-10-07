<script lang="ts">
	import { getContext, onMount, onDestroy } from 'svelte';
	import { getChatPreview } from '$lib/apis/chats';
	import { user } from '$lib/stores';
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
	let deadline: ReturnType<typeof setTimeout>;
	let mounted = false;
	let requestedId = '';
	// Cache binding metadata only. The native renderer reads current history on
	// every activation, and closing the modal releases this per-user cache.
	const bindings = new Map<string, { preview: typeof preview; expires: number }>();
	let LegacyMessages: typeof import('./Messages.svelte').default;
	let legacyHistory = { messages: {}, currentId: null };
	let legacyModels: string[] = [];

	const acceptPreview = async (id: string, result: typeof preview, controller: AbortController) => {
		if (controller.signal.aborted || request !== controller || requestedId !== id) return;
		if (result?.id !== id || !['native', 'legacy'].includes(result.preview_kind)) throw new Error('Invalid conversation preview');
		if (result.preview_kind === 'native') {
			if (!result.native_surface || !result.native_binding) throw new Error('Missing conversation binding');
			bindings.delete(id);
			bindings.set(id, { preview: result, expires: Date.now() + 30000 });
			if (bindings.size > 16) bindings.delete(bindings.keys().next().value!);
		} else {
			const [messages, utils] = await Promise.all([import('./Messages.svelte'), import('$lib/utils')]);
			if (controller.signal.aborted || request !== controller || requestedId !== id) return;
			LegacyMessages = messages.default;
			legacyHistory = utils.convertMessagesToHistory(result.messages);
			legacyModels = [...new Set(result.messages.map(message => message.model)
				.filter((model): model is string => typeof model === 'string' && model.length > 0))];
		}
		preview = result;
	};

	const selectChat = (id: string, immediate = false) => {
		requestedId = id;
		clearTimeout(delay);
		clearTimeout(deadline);
		request?.abort();
		loading = true;
		loadError = false;
		const controller = new AbortController();
		request = controller;
		const cached = bindings.get(id);
		const load = async () => {
			deadline = setTimeout(() => {
				if (request !== controller) return;
				controller.abort();
				loadError = true;
				loading = false;
			}, 15000);
			try {
				const result = cached && cached.expires > Date.now()
					? cached.preview : await getChatPreview(localStorage.token, id, controller.signal);
				await acceptPreview(id, result, controller);
			} catch {
				if (!controller.signal.aborted && request === controller) loadError = true;
			} finally {
				if (request === controller) { clearTimeout(deadline); loading = false; }
			}
		};
		if (immediate || !preview || (cached && cached.expires > Date.now())) void load();
		else delay = setTimeout(load, 120);
	};

	$: if (mounted && chatId !== requestedId) selectChat(chatId);
	onMount(() => { mounted = true; });
	onDestroy(() => { clearTimeout(delay); clearTimeout(deadline); request?.abort(); bindings.clear(); });
</script>

<div class="relative min-h-0 flex-1">
	{#if preview?.preview_kind === 'native'}
		<DshConversationInspection source={preview.native_surface} binding={preview.native_binding}
			chatTitle={preview.id === chatId ? chatTitle : preview.title} />
	{:else if preview?.preview_kind === 'legacy' && LegacyMessages}
		<div id="chat-preview" class="h-full overflow-y-auto">
			<svelte:component this={LegacyMessages} className="h-full flex pt-4 pb-8 w-full"
				chatId={`chat-preview-${preview.id}`} user={$user} history={legacyHistory}
				selectedModels={legacyModels} readOnly={true} autoScroll={true} messagesCount={30} messagesContainerId="chat-preview" />
		</div>
	{/if}
	{#if loadError}
		<div class="absolute inset-0 flex items-center justify-center gap-3 bg-white/95 p-4 text-sm text-gray-500 dark:bg-gray-900/95" role="alert">
			<p>{$i18n.t('Could not open conversation')}</p>
			<button type="button" class="rounded-lg px-3 py-1.5 hover:bg-gray-100 dark:hover:bg-gray-850"
				on:click={() => { bindings.delete(chatId); selectChat(chatId, true); }}>
				{$i18n.t('Retry')}
			</button>
		</div>
	{:else if loading}
		<div class="absolute inset-0 flex items-center justify-center bg-white/95 dark:bg-gray-900/95" role="status" aria-label={$i18n.t('Loading conversation')}><Spinner className="size-5" /></div>
	{/if}
</div>
